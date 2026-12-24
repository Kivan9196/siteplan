"""Isolated tree and building LOD checks. Coordinates in metres."""
from contextlib import chdir
from copy import deepcopy
from importlib.util import find_spec
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PIL import Image

from jijeokdo.site3d import forest, cost_plan


def model():
    ring = [[1000,0,0],[1010,0,0],[1010,10,0],[1000,10,0],[1000,0,0]]
    trees = [[1040,5,0],[1230,5,0],[1390,5,0],[1045,5,0]]
    labels = ['양버즘나무','메타세쿼이아','은행나무','양버즘나무']
    registry = [dict(species=labels[i], sheet=1,row=i+1,xyz=p) for i,p in enumerate(trees)]
    registry[0].update(heightM=10.3,crownM=6.2,sizeSource='test',sizeId='sample',sizeDate='2026-01-01')
    buildings = []
    for i,x in enumerate([1040,1210,1400,1050,1060,1070]):
        buildings.append(dict(id=str(i), name='모델'+str(i), base=.1, height=9.,target=i==5,
                              loops=[[[x,10],[x+6,10],[x+6,20],[x,20]]]))
    return dict(origin=[200000.,500000.,12.], site=[ring], siteArea=100.,realSources={'test':{}},
                grading=dict(area=100, inside=[ring[:3],[ring[0],ring[2],ring[3]]],outside=[]),
                nodes=[[1000,0,0,0,1],[1010,0,0,1,1],[1010,10,0,1,0],[1000,10,0,0,0]],
                triangles=[[0,1,2],[0,2,3]],detail=dict(trees=[[1012,8,0]]),
                buildings=buildings, streets=dict(furniture=dict(trees=trees),registered_trees=registry),
                cityDetail={'enabled':True,'specialIds':['3']})


class TestForest(TestCase):
    def test_disabled_writes_nothing(self):
        d=model()
        d['cityDetail']['enabled']=False
        with TemporaryDirectory() as name:
            self.assertIsNone(forest.write_plan(d,Path(name)))
            self.assertFalse(list(Path(name).iterdir()))
        self.assertEqual(cost_plan.plan(d)['repetitions']['street_trees'],[1,2])

    def test_metric_bands_provenance_and_no_mutation(self):
        d=model()
        before=deepcopy(d)
        with TemporaryDirectory() as name:
            plan=forest.write_plan(d,Path(name))
            self.assertEqual(json.loads((Path(name)/forest.PLAN).read_bytes()),plan)
        self.assertEqual(d,before)
        street=plan['trees']['street_trees']
        self.assertEqual([r['tier'] for r in street],['near','middle','far','near'])
        self.assertEqual([r['form'] for r in street],['spread','spire','fan','spread'])
        self.assertEqual([r['distanceM'] for r in street],[30,220,380,35])
        self.assertEqual(street[0]['key'],street[3]['key'])
        self.assertEqual(street[0]['provenance'],'measured')
        self.assertEqual(street[3]['provenance'],'registered')
        self.assertEqual(plan['trees']['park_trees'][0]['provenance'],'proposal')
        self.assertNotIn('species',plan['trees']['park_trees'][0])
        self.assertEqual(cost_plan.plan(d)['repetitions']['street_trees'],[2])
        n=cost_plan.plan(d)['placements']
        self.assertEqual([p['beforeFaces'] for p in n if p['kind']=='street_trees'],[130,56,22,130])

    def test_existing_envelopes_only(self):
        d=model()
        d['glbBuildings']=dict(status='applied',items=[dict(index=4)])
        d['buildings'][0]['loops'].append([[1041,11],[1041,13],[1043,13],[1043,11]])
        plan=forest.plan(d)
        b=plan['buildings']
        self.assertEqual(b[0]['levels'],['top','base'])
        self.assertEqual(b[1]['levels'],['top'])
        self.assertEqual(b[2]['levels'],[])
        self.assertEqual(b[3:],[None]*3)
        self.assertEqual(plan['counts']['outlines'],5)
        # If the review layer is disabled, original shape and distances remain.
        d['elements']=['street_trees']
        plan=forest.plan(d)
        self.assertEqual(plan['counts']['outlines'],0)
        self.assertFalse(plan['trees']['park_trees'])
        self.assertEqual(plan['buildings'][1]['distanceM'],200.)

    def test_remote_protected_crown_and_unknown_species(self):
        d=model()
        d['streets']['registered_trees'][2]['species']='미확인 은행나무'
        d['detail']['decks']=[[[1387,2,7],[1398,2,7],[1390,8,7]]]
        entry=forest.plan(d)['trees']['street_trees'][2]
        self.assertEqual(entry['tier'],'near')
        self.assertIn('교량',entry['protected'])
        self.assertEqual(entry['form'],'round')
        self.assertEqual(cost_plan.plan(d)['repetitions']['street_trees'],[])
        d['siteArea']+=3.
        plan=forest.plan(d)
        self.assertTrue(all(b is None for b in plan['buildings']))
        self.assertTrue(all(t['tier']=='near' for t in plan['trees']['street_trees']))

    @skipUnless(find_spec('rhino3dm'),'rhino3dm required')
    def test_closed_crowns_bounded_per_size(self):
        from jijeokdo.site3d.rhino_geometry import forest_fixture
        for park in (True,False):
            for form in forest.PROFILES:
                for tier in forest.SAMPLES:
                    spec=forest._crown(form,tier,park)
                    (trunk,_),(crown,_)=forest_fixture(spec,'639764')
                    self.assertTrue(trunk.IsSolid and crown.IsSolid)
                    box=crown.GetBoundingBox(True)
                    width,top=(4600,7000) if park else (3400,6900)
                    self.assertAlmostEqual(box.Max.X-box.Min.X,width)
                    self.assertAlmostEqual(box.Max.Y-box.Min.Y,width)
                    self.assertAlmostEqual(box.Max.Z,top)
                    self.assertEqual(len(crown.Faces),{'near':120,'middle':48,'far':16}[tier])

    @skipUnless(find_spec('rhino3dm'),'rhino3dm required')
    def test_3dm_readback_stored_height_diameter_and_rings(self):
        import rhino3dm as rh
        from jijeokdo.site3d import rhino_direct,forest_rhino
        d=model()
        d['scene_mode']='geometry'
        d['viewPlan']={'repetitions':{'street_trees':[0,2]}}
        with TemporaryDirectory() as name, chdir(name), patch('jijeokdo.rhino_versions.target',return_value=8):
            source=Path(name)/'model.json'
            source.write_text(json.dumps(d),'utf8')
            Image.new('RGB',(1,1)).save(source.with_name('ground.png'))
            dest=Path(name)/'model.3dm'
            stats=rhino_direct.Site().write(source,dest)
            self.assertEqual(stats['cityLod']['trees_near'],3)
            doc=rh.File3dm.Read(str(dest))
            instances={obj.Attributes.GetUserString('siteplan.forest.slot'):obj for obj in doc.Objects
                       if isinstance(obj.Geometry,rh.InstanceReferenceGeometry)}
            self.assertEqual(len(instances),5)
            self.assertFalse(next(layer.IsVisible for layer in doc.Layers if layer.Name.startswith('18_')))
            a=instances['street_trees:0']
            self.assertEqual(a.Attributes.GetUserString('siteplan.forest.reduced'),'False')
            self.assertEqual(instances['street_trees:2'].Attributes.GetUserString('siteplan.forest.reduced'),'True')
            m=a.Geometry.Xform
            self.assertAlmostEqual(m.M22*6.9,10.3)
            self.assertAlmostEqual(math.hypot(m.M00,m.M10)*3.4,6.2)
            self.assertEqual(a.Geometry.ParentIdefId,instances['street_trees:3'].Geometry.ParentIdefId)
            d['detail']['trees'][0][0]+=.25
            with self.assertRaises(ValueError):
                forest_rhino.verify(doc,d,forest.plan(d))

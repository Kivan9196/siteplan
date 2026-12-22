"""Street geometry invariants independent of any online service."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image, ImageDraw
import shapely as sh
from shapely.geometry import box, LineString

from jijeokdo.site3d import sidewalks, junctions, crossings, corrections, photo_check


class JunctionTests(unittest.TestCase):
    def test_basement_needs_explicit_evidence(self):
        g=box(0,0,10,10)
        p=dict(height='0',grnd_flr=0,ugrnd_flr=1)
        surface,below=sidewalks.split_buildings([('station',p,g),('unknown',{},g),
                                                ('shop',dict(p,height='3'),g),
                                                ('empty',dict(p,ugrnd_flr=0),g)])
        self.assertEqual(below,[('station',g)])
        self.assertEqual(len(surface),3)

    def test_edge_follows_traffic_and_preserves_access(self):
        road=box(-5,-3,32,5)
        lane=LineString([(0,2),(30,2)])
        edges=[LineString([(10,0),(0,0)]),LineString([(10,0),(14,0)]),LineString([(20,0),(30,0)])]
        walks,_,lines,_=sidewalks.candidates(edges,[lane],[],road,road)
        self.assertEqual(len(lines),2)
        covered=sh.union_all(walks)
        self.assertAlmostEqual(covered.area,24*3)
        self.assertFalse(covered.intersects(lane))
        self.assertFalse(covered.intersects(box(15,-2,19,-1)))

    def test_island_requires_crossing_and_clear_interior(self):
        road=box(-10,-10,30,20)
        ring=LineString(box(0,0,4,5).exterior.coords)
        outside=LineString([(-2,-5),(9,-5)])
        inside=LineString([(-2,2),(9,2)])
        relevant=[box(5,0,14,4)]
        for lanes,tracks,expected in [([outside],relevant,1),([inside],relevant,0),([outside],[],0)]:
            _,islands,_,_=sidewalks.candidates([ring],lanes,tracks,road,road)
            self.assertEqual(len(islands),expected)

    def test_no_internal_curb_or_building_overlap(self):
        area=box(-10,-10,30,20)
        layers,_,_,_=sidewalks.solve([list(box(0,0,6,2).exterior.coords)],
            [box(4,0,10,2)],sh.Polygon(),area,box(1,0,2,2),[box(9,0,10,2)],
            [],[],[],area,area,[])
        rule,hd,_=layers
        self.assertAlmostEqual(sh.union_all(rule+hd).area,16)
        self.assertAlmostEqual(sh.union_all(hd).intersection(sh.union_all(rule)).area,0)
        for sides in sidewalks.exposed(layers,1):
            self.assertFalse(any(a[0]==b[0]==4 for a,b in sides))

    def test_landings_direction_and_depth(self):
        bars=crossings.stripes(box(0,0,10,3))[0][1]
        paths,log=junctions.landings([('z',bars)],[box(-4,0,-1,3),box(10,0,10.3,3),box(14,0,18,3)])
        self.assertEqual(len(paths),1)
        self.assertAlmostEqual(paths[0].centroid.x,-1)
        self.assertEqual({r[-1] for r in log},{'접속 후보','이격 과다'})

    def test_ramp_wall_tracks_top_and_leaves_ground_fixed(self):
        ramps=junctions.Ramps([LineString([(0,-1),(0,1)])])
        parts,sides=ramps.split([box(0,0,4,4)],[((0,0),(4,0))])
        self.assertAlmostEqual(sum(p.area for p in parts),16)
        self.assertEqual(len(sides),4)
        top=[[0,0,.2],[1.42,0,.2],[4,0,.2]]
        side=[[0,0,0],[4,0,0],[4,0,.2],[0,0,.2]]
        ramps.lower([top,side],[0,0])
        self.assertEqual([q[2] for q in top],[.02,.11,.2])
        self.assertEqual([q[2] for q in side],[0,0,.2,.02])
        self.assertEqual(junctions.Ramps([]).lower([top],[0,0]),[top])

    def test_stop_bar_clips_only_its_own_approach(self):
        line=LineString([(0,0),(7,0)])
        masks=junctions.stop_limits(sh.STRtree([line]),[box(0,3,12,6)])
        self.assertEqual(len(masks),2)
        quads=[sh.get_coordinates(box(x,-6,x+.2,2.5))[:4] for x in (1,8)]
        parts=junctions.clip(quads,sh.STRtree(masks),box(-10,-10,20,10))
        self.assertEqual(len(parts),2)
        self.assertAlmostEqual(parts[0].bounds[3],-.25)
        self.assertAlmostEqual(parts[1].bounds[3],2.5)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.p=dict(id='crossing',updatedate='20260101')
        self.g=box(10,20,22,23)
        self.edit=dict(hash=corrections.signature(self.p,self.g),hide=False,dx=.30,dy=-.10,angle=0.)

    def test_edit_applied_once_and_stale_edit_held(self):
        warnings=[]
        for p,g,expected in [(self.p,self.g,.3),(dict(self.p,updatedate='later'),self.g,0),
                             (self.p,box(10,20,23,23),0)]:
            items,ref=corrections.apply([(p,g)],{'crossing':self.edit},[5,5],warnings)
            self.assertAlmostEqual(items[0][1].centroid.x-g.centroid.x,expected)
            self.assertEqual('edit' in ref['crossing'],bool(expected))
        self.assertEqual(len(warnings),2)

    def test_endpoint_direction_overrides_long_axis(self):
        edit=dict(self.edit,ends=[16,20,16,23],width=5,dx=0,dy=0)
        items,_=corrections.apply([(self.p,self.g)],{'crossing':edit},[5,5],[])
        bars=crossings.stripes(items[0][1],frame=corrections.endpoint_frame(edit))[0][1]
        self.assertEqual(len(bars),3)
        self.assertAlmostEqual(bars[-1].centroid.x,bars[0].centroid.x)
        self.assertGreater(bars[-1].centroid.y,bars[0].centroid.y)

    def test_invalid_source_can_be_logged(self):
        invalid=sh.Polygon([(0,0),(4,4),(4,0),(0,4),(0,0)])
        _,ref=corrections.apply([(self.p,invalid)],{},[0,0],[])
        self.assertEqual(len(ref['crossing']['hash']),64)
        self.assertEqual(crossings.place(invalid,None,None,None,None,[])[-1],'외곽 오류')

    def test_correction_bounds(self):
        for kw in [dict(dx=float('nan')),dict(angle=31),dict(hide='yes'),dict(dx=13),
                   dict(ends=[0,0,1,0],width=4)]:
            with self.assertRaises(ValueError):
                corrections.checked({'z':dict(self.edit,**kw)})

    def test_project_history_and_hidden_areas(self):
        with TemporaryDirectory() as d:
            project=Path(d)
            run=project/'대지모델링'/'run'
            run.mkdir(parents=True)
            (run/'도로보정기준.json').write_text(json.dumps({'crossing':self.edit['hash']}),encoding='utf8')
            (project/corrections.FILE).write_text(json.dumps({'other':self.edit}),encoding='utf8')
            path=project/'download.json'
            def save(name,item):
                path.write_text(json.dumps(dict(run=name,edits={'crossing':item})),encoding='utf8')
                return corrections.install(run,path)
            with self.assertRaises(ValueError):
                save('old',self.edit)
            with self.assertRaises(ValueError):
                save('run',dict(self.edit,hash='X'*64))
            self.assertEqual(save('run',self.edit),1)
            self.assertEqual(set(corrections.read(project)),{'crossing','other'})
            self.assertEqual(len(list((project/'도로보정이력').glob('*.json'))),1)

    def test_featureless_photo_is_not_a_zero_offset(self):
        blank=np.full((100,100),50.)
        bars=[[(x,30),(x+3,30),(x+3,70),(x,70)] for x in range(30,70,8)]
        result=photo_check.match(blank,np.ones_like(blank,bool),bars,.12,22)
        self.assertEqual(result[1:],[None,None,None])

    def test_known_shift_in_synthetic_geotiff(self):
        import rasterio
        from rasterio.transform import from_origin
        origin=[203198.,542644.,0.]
        bars=np.array([sh.get_coordinates(box(i*.9,-1.5,i*.9+.45,1.5))[:4] for i in range(8)])
        world=bars+origin[:2]
        left=world[:,:,0].min()-32*.12
        top=world[:,:,1].max()+32*.12
        image=Image.new('RGB',(160,120),'#414141')
        pen=ImageDraw.Draw(image)
        for poly in (world-[left,top])/[.12,-.12]:
            pen.polygon([(int(x)+5,int(y)+3) for x,y in poly],fill='#eeeeee')
        with TemporaryDirectory() as d:
            folder=Path(d)/'대지모델링'/'r'
            folder.mkdir(parents=True)
            tile=Path(d)/'정사영상'/'test.tif'
            tile.parent.mkdir()
            with rasterio.open(tile,'w',driver='GTiff',width=image.width,height=image.height,
                count=3,crs='EPSG:5186',dtype='uint8',transform=from_origin(left,top,.12,.12)) as dataset:
                dataset.write(np.asarray(image).transpose(2,0,1))
            data={'origin':origin,'streets':{'bars_xy':{'test':bars.tolist()}}}
            photo_check.compare(folder,data)
            with (folder/'항공사진위치검토.csv').open(encoding='utf-8-sig') as fp:
                row=list(csv.reader(fp))[1]
            self.assertEqual(row[1:4],['영상 대조 후보','0.6','-0.36'])

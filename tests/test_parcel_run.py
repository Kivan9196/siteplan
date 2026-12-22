import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf
import numpy as np
from shapely import STRtree
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from jijeokdo import parcel_run as run, draw
from jijeokdo.__main__ import load_cfg
from jijeokdo.site3d import crossings, streets


class Parcels(unittest.TestCase):
    def setUp(self):
        self.a = box(390120,289000,390140,289030)
        self.b = box(390140,289000,390150,289030)
        self.lots = {'1':({'JIBUN':'100대'},self.a),'2':({'JIBUN':'101대'},self.b)}

    def test_shared_edge_needs_explicit_choice(self):
        with patch.object(run.vworld,'geocode',return_value=(390140,289015,'대지')), \
             patch.object(run,'nearby',return_value=self.lots):
            self.assertEqual(run.address_map('대지',180)[2],[])

    def test_selected_geometry_survives_real_cad_roundtrip(self):
        cfg = load_cfg()
        keys = set(self.lots)
        site,c,b = run.selection(self.lots,keys,130)
        rows = [(k,{'jibun':p['JIBUN']},g) for k,(p,g) in self.lots.items()]
        with tempfile.TemporaryDirectory() as tmp,patch.object(run,'parcels_in',return_value=rows):
            dest = Path(tmp)/'도면'
            pieces,meta,_ = run.workbook(cfg,dest,site,c,b,130,keys)
            self.assertAlmostEqual(unary_union(pieces).area,900)
            doc = ezdxf.readfile(dest/'작업본.dxf')
            self.assertEqual(doc.units,4)
            circle = doc.modelspace().query('CIRCLE[layer=="MODEL_RADIUS"]').first
            self.assertEqual(circle.dxf.radius,130000)
            for value,offset,expected in zip(circle.dxf.center,meta['org'],c):
                self.assertAlmostEqual(value/1000+offset,expected)
            self.assertEqual(len(draw.read_sites(doc)),1)
            with self.assertRaises(FileExistsError):
                run.workbook(cfg,dest,site,c,b,130,keys)

    def test_omitted_or_changed_parcel_cannot_silently_shrink_site(self):
        with self.assertRaises(ValueError):
            run.selection(self.lots,['1','3'],500)
        with self.assertRaises(ValueError):
            run.selection(self.lots,['1','2'],20)
        with self.assertRaises(ValueError):
            run.selection({'x':({},self.a.difference(self.a.buffer(-2)))},['x'],300)

    def test_three_km_tiles_cover_circle_without_double_counting(self):
        _,center,bounds = run.selection(self.lots,['1','2'],3000)
        area = run.footprint(center,bounds,3000)
        tiles = [box(*bounds) for bounds in run.windows(area)]
        self.assertTrue(unary_union(tiles).covers(area))
        self.assertTrue(all(t.area<=2_000_000 for t in tiles))
        record = dict(PNU='123',addr='A',JIBUN='1대')
        with patch.object(run.vworld,'fetch',return_value=[(record,self.a),(record,self.b)]):
            rows = list(run.parcels_in(area))
        self.assertEqual(len(rows),2)


class CrossingReview(unittest.TestCase):
    def test_no_map_for_empty_sources_and_safe_local_map_for_reviews(self):
        from jijeokdo.site3d.export_cad import review_map
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            page = d/'횡단보도검토.html'
            review_map(d,{'streets':{'crossing_audit':[]}})
            self.assertFalse(page.exists())
            st = dict(crossing_audit=[['</script>',120,310,'20261216','',0,'차도 범위 이탈']],
                      walk_hd=[],walk_rule=[],mark_hd={},mark_rule={})
            review_map(d,dict(streets=st,parcels=[],site=[[[0,0],[1,0],[1,2]]],
                              buildings=[],detail={'lines':{}},origin=[100,300,0]))
            html = page.read_text(encoding='utf8')
            self.assertIn('차도 범위 이탈',html)
            self.assertIn('1.00,-2.00',html)
            self.assertNotIn('/*DATA*/null',html)
            self.assertEqual(html.count('</script>'),1)


class RoadPaint(unittest.TestCase):
    def test_unpainted_gap_requires_divider_and_matching_opposite_axis(self):
        walks = [box(-2,-5,0,5),box(25,-5,27,5)]
        road = box(-1,-6,26,6)
        parts = [(p,crossings.stripes(p)[0][1]) for p in (box(0,0,9,3),box(16,0,25,3))]
        self.assertEqual(crossings.disconnected(parts,walks,road),{0,1})
        line = LineString([(12,-10),(12,10)])
        self.assertEqual(crossings.disconnected(parts,walks,road,[line]),set())
        self.assertTrue(all(bar.distance(line)>2 for _,bars in parts for bar in bars))

    def test_short_fragments_need_two_landings_or_a_continuation(self):
        a,b = box(0,0,9,3),box(9.5,0,19,3)
        walks = [box(-2,-5,0,5),box(19,-5,22,5)]
        road = box(-1,-6,20,6)
        parts = [(p,crossings.stripes(p)[0][1]) for p in (a,b)]
        self.assertEqual(crossings.disconnected(parts[:1],walks,road),{0})
        self.assertEqual(crossings.disconnected(parts,walks,road),set())

    def test_parallel_strips_share_phase_without_bridging_gap(self):
        tracks = [box(0,0,12,3),box(1,3.35,11.8,6.3),box(20,0,33,3)]
        frames = crossings.paired_axes(tracks)
        self.assertEqual(set(frames),{0,1})
        positions = []
        for i in (0,1):
            bars = crossings.stripes(tracks[i],frame=frames[i])[0][1]
            self.assertTrue(all(tracks[i].covers(bar) for bar in bars))
            positions.append({round(b.centroid.x,3) for b in bars})
        self.assertGreaterEqual(len(set.intersection(*positions)),10)

    def test_crossing_conflict_is_reported_and_not_split_in_two(self):
        track = box(0,0,14,3)
        area = box(-2,-2,16,6)
        bars,_,why = crossings.place(track,area,STRtree([box(6,0,8,3)]),None,area,[])
        self.assertFalse(bars)
        self.assertIn('단절',why)
        self.assertFalse(crossings.place(track,area,STRtree([]),None,area,[track])[0])

    def test_height_above_sea_level_is_not_a_bridge_in_flat_or_regional_mode(self):
        track = Polygon([(0,0,54),(12,0,54),(12,3,54),(0,3,54)])
        for flat,regional,bridge in [(True,False,False),(False,True,False),(True,False,True)]:
            data = dict(flat=flat,regional=regional,origin=[0,0,0],mapWarnings=[])
            def fake_wfs(layer,*args):
                return [({'kind':5321},track)] if 'b3' in layer else []
            rows = [('차도','bridge',track.buffer(1),'3')] if bridge else []
            with patch.object(streets,'wfs',fake_wfs):
                streets.generate(data,box(-100,-100,100,100),box(-15,20,-5,30),
                    [('1',{'jibun':'1도'},box(-10,-1,20,4))],rows,[],lambda xy:np.zeros(len(xy)),
                    None,'','',on=['crosswalk'])
            self.assertEqual(bool(data['streets']['mark_hd']['white']),not bridge)

    def test_paint_tracks_ground_breaks_instead_of_floating_across_them(self):
        surface = streets.WalkSurface(dict(origin=[0,0,0],nodes=[[0,0,0],[4,0,0],[4,4,0],[0,4,4]],
                                          triangles=[[0,1,2],[0,2,3]]))
        faces = surface.mesh([box(1,1,3,3)],[],streets.MARK_LIFT)
        self.assertGreaterEqual(len(faces),2)
        for tri in faces:
            x,y,z = np.mean(tri,axis=0)
            self.assertAlmostEqual(z-max(y-x,0),streets.MARK_LIFT,places=6)

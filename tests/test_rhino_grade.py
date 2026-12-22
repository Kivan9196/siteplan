"""Analytical checks and Rhino 8 round trips for the graded terrain."""
from contextlib import chdir
import copy
import importlib.util
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shapely.geometry import box

from jijeokdo.site3d import grading, rhino_grade as grade


def model(width=20):
    # Ground z=0.1*x in local metres. Origin is at EL 25, away from the CAD origin.
    origin = [200000.,550000.,25.]
    site = box(origin[0],origin[1],origin[0]+width,origin[1]+10)
    nodes = [[x,y,.1*x,(x+50)/100,(50-y)/100] for x,y in
             [(-50,-50),(50,-50),(50,50),(-50,50)]]
    data = dict(origin=origin,nodes=nodes,siteArea=site.area,triangles=[[0,1,2],[0,2,3]])
    def local(x,y):
        return [x-origin[0],y-origin[1],.1*(x-origin[0])]
    grading.clip_terrain(data,site)
    grading.transition(data,site)
    grading.wall(data,site,local)
    for tri in data['grading']['outside']:
        for p in tri:
            p.extend(((p[0]+50)/100,(50-p[1])/100))
    return data


class EarthworkTest(unittest.TestCase):
    def test_crossing_faces_and_vertical_balance(self):
        data = model()
        original = copy.deepcopy(data)
        at = grade.plan(data)
        self.assertAlmostEqual(at['level'],26.)
        self.assertAlmostEqual(at['cut'],50.)
        self.assertAlmostEqual(at['fill'],50.)
        self.assertAlmostEqual(at['thickness'],.3)
        self.assertAlmostEqual(at['area'],200.)
        self.assertEqual(data,original)
        for offset in (-1.,-.5,.1,1.):
            p = grade.plan(data,26.+offset)
            self.assertAlmostEqual(p['fill']-p['cut'],offset*200.)
            self.assertTrue(all(point[2]==p['level']-25 for tri in p['geometry']['pad'] for point in tri))
        self.assertEqual(json.loads(json.dumps(at,allow_nan=False)),at)

    def test_nonzero_mixed_depths(self):
        # One metre rise at one vertex, one metre fall at each of the others.
        data = dict(origin=[0,0,30],grading=dict(inside=[[[0,0,-1],[2,0,1],[0,1,1]]],area=1.))
        p = grade.plan(data,30)
        self.assertAlmostEqual(p['fill'],1/12)
        self.assertAlmostEqual(p['cut'],5/12)
        self.assertEqual(len(p['geometry']['step']),6)

    def test_slope_retains_boundary_and_moves_inside(self):
        data = model()
        p = grade.plan(data,27.5,mode='slope')
        self.assertTrue(p['slope_available'])
        self.assertEqual(p['width'],3)
        self.assertAlmostEqual(p['area'],200.)
        self.assertEqual(p['cut'],0)
        self.assertTrue(0 < p['fill'] < grade.plan(data,27.5)['fill'])
        self.assertTrue(p['geometry']['slope'])
        self.assertFalse(p['geometry']['wall'])
        for tri in p['geometry']['slope'] + p['geometry']['pad']:
            for x,y,z in tri:
                if x in (0,20) or y in (0,10):
                    self.assertAlmostEqual(z,.1*x)
                elif 3<=x<=17 and 3<=y<=7:
                    self.assertAlmostEqual(z,2.5)

    def test_thin_site_uses_step_and_refuses_slope(self):
        data = model(.5)
        p = grade.plan(data)
        self.assertFalse(p['slope_available'])
        self.assertEqual(p['thickness'],0)
        self.assertTrue(p['geometry']['step'])
        self.assertAlmostEqual(p['area'],5.)
        with self.assertRaisesRegex(ValueError,'사면'):
            grade.plan(data,mode='slope')

    def test_road_height_keeps_sign_and_counts_only_road_edges(self):
        data = model()
        data['grading']['edges'] = [[0,0,0,1,1.,.8,'보도','a'],[0,0,0,1,5.,2.25,'차도','b'],
                                    [0,0,0,1,3.,-8.,'대지','c'],[0,0,0,1,2.,0.,'자전거도로','d']]
        p = grade.plan(data,26.)
        self.assertEqual(p['road_max'],-1.25)
        self.assertEqual(p['road_length'],8.)
        self.assertEqual([row[1] for row in p['bands']],[1.,2.,5.,3.])

    def test_bad_inputs_do_not_produce_plan(self):
        data = model()
        for flag in ('flat','regional'):
            with self.assertRaises(ValueError):
                grade.plan(dict(data,**{flag:True}))
        for invalid in [math.nan,math.inf,'-',True]:
            with self.assertRaises(ValueError):
                grade.plan(data,invalid)
        with self.assertRaises(ValueError):
            grade.plan(data,mode='other')
        with self.assertRaises(ValueError):
            grade.plan(data,mode='slope',slope=1.5)
        data['grading']['transition'][0][0][3] = 2.
        with self.assertRaises(ValueError):
            grade.plan(data,mode='slope')
        data['grading']['wall']['pad'].pop()
        with self.assertRaises(ValueError):
            grade.plan(data)
        data['grading']['area'] = .1
        with self.assertRaises(ValueError):
            grade.plan(data)


@unittest.skipUnless(importlib.util.find_spec('rhino3dm'),'rhino3dm required')
class GradeMeshTest(unittest.TestCase):
    def test_wall_ring_closes_and_exterior_keeps_uv(self):
        import rhino3dm as rh
        from PIL import Image
        from jijeokdo.site3d.rhino_direct import Site
        data = model()
        with TemporaryDirectory() as tmp, chdir(tmp):
            ground = Path('ground.png')
            Image.new('RGB',(12,12),'green').save(ground)
            writer = Site()
            grade.draw(writer,data,grade.plan(data,28),ground)
            writer.finish(Path('site.3dm'),'mm')
            doc = rh.File3dm.Read('site.3dm')
            meshes = {doc.Layers[o.Attributes.LayerIndex].Name:o.Geometry for o in doc.Objects}
            self.assertTrue(all(m.IsValid for m in meshes.values()))
            self.assertTrue(meshes[grade.LAYERS['wall']].IsClosed)
            pad = meshes[grade.LAYERS['pad']]
            self.assertTrue(pad.IsSolid)
            self.assertEqual({round(p.Z) for p in pad.Vertices},{2700,3000})
            outer = meshes[grade.OUTSIDE]
            self.assertEqual(len(outer.Faces),len(data['grading']['outside']))
            self.assertEqual(len(outer.TextureCoordinates),len(outer.Vertices))
            for p,uv in zip(outer.Vertices,outer.TextureCoordinates):
                self.assertAlmostEqual(uv.X,(p.X+50000)/100000,places=6)
                self.assertAlmostEqual(uv.Y,(p.Y+50000)/100000,places=6)
            self.assertEqual(len(doc.EmbeddedFiles),1)

    def test_slope_only_update_omits_static_exterior(self):
        from jijeokdo.site3d.rhino_direct import Site
        data = model()
        writer = Site()
        grade.draw(writer,data,grade.plan(data,27.5,'slope'),None,outside=False)
        self.assertNotIn(grade.OUTSIDE,writer.layers)
        self.assertIn(grade.LAYERS['slope'],writer.layers)
        self.assertIn(grade.LAYERS['pad'],writer.layers)
        self.assertTrue(all(o.Geometry.IsValid for o in writer.doc.Objects))

import unittest
import tempfile
from pathlib import Path

import ezdxf
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from jijeokdo.site3d.grading import clip_terrain
from jijeokdo.site3d.export_cad import export


class SiteModelTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(origin=[100,200,15],cadOrigin=[90,195],
                         nodes=[[0,0,0],[10,0,10],[10,10,20],[0,10,10]],
                         triangles=[[0,1,2],[0,2,3]],spots=[],contours=[],buildings=[],
                         site=[[[0,0,0],[10,0,10],[10,10,20],[0,10,10],[0,0,0]]])

    def test_separate_boundaries(self):
        site = unary_union([box(101,202,103,207),box(104,203,108,209)])
        clip_terrain(self.data,site)
        grade = self.data['grading']
        self.assertAlmostEqual(grade['area'],34)
        self.assertAlmostEqual(sum(Polygon(t).area for t in grade['outside']),66)
        for t in grade['inside']:
            for x,y,z in t:
                self.assertAlmostEqual(z,x+y)

    def test_hole(self):
        site = box(100,200,110,210).difference(box(101,201,104,204))
        clip_terrain(self.data,site)
        self.assertAlmostEqual(self.data['grading']['area'],91)

    def test_outside(self):
        with self.assertRaises(ValueError):
            clip_terrain(self.data,box(100,200,111,210))

    def test_cad_radius(self):
        self.data['radius'] = 1500
        clip_terrain(self.data,box(100,200,110,210))
        with tempfile.TemporaryDirectory() as tmp:
            export(Path(tmp),self.data)
            doc = ezdxf.readfile(Path(tmp)/'대지지형_3D.dxf')
            c = doc.modelspace().query('CIRCLE')[0]
            self.assertEqual(tuple(c.dxf.center),(10000,5000,0))
            self.assertEqual(c.dxf.radius,1500000)

    def test_cad_origin(self):
        clip_terrain(self.data,box(100,200,110,210))
        with tempfile.TemporaryDirectory() as tmp:
            export(Path(tmp),self.data)
            doc = ezdxf.readfile(Path(tmp)/'대지지형_3D.dxf')
            self.assertEqual(doc.units,4)
            self.assertEqual(len(doc.modelspace().query('3DFACE')),2)
            edge = doc.modelspace().query('POLYLINE')[0]
            self.assertTrue(edge.is_closed)
            self.assertEqual(tuple(edge.vertices[0].dxf.location),(10000,5000,15000))

import math
import unittest
from shapely.geometry import box
from shapely.ops import unary_union
from jijeokdo.site3d.extent import extent, footprint, windows


class ExtentTests(unittest.TestCase):
    def test_max_radius(self):
        site = box(200001,530000,200100,530045)
        c,b = extent(site,1500,80)
        self.assertEqual(c,[200050.5,530022.5])
        circle = footprint(c,b,1500)
        self.assertLess(abs(circle.area-math.pi*1500**2),23)
        tiles = [box(*w) for w in windows(circle)]
        self.assertEqual(len(tiles),9)
        self.assertTrue(all(t.area <= 2_000_000 for t in tiles))
        self.assertTrue(unary_union(tiles).covers(circle))
        self.assertEqual(len(circle.exterior.coords),1441)

    def test_multiple_boundaries(self):
        site = unary_union([box(0,0,10,10),box(1400,100,1800,300)])
        self.assertEqual(extent(site,1000,30)[0],[900,150])
        with self.assertRaises(ValueError):
            extent(site,800,30)

    def test_invalid(self):
        for radius in (-5,0,3001):
            with self.assertRaises(ValueError):
                extent(box(0,0,50,50),radius,30)

    def test_old_rectangle(self):
        c,b = extent(box(0,0,90,40),None,80)
        self.assertEqual(b,[-80,-80,170,120])
        self.assertEqual(list(windows(footprint(c,b,0))),[tuple(b)])

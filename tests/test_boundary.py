"""0.9.7 boundary height differences, wall ring, balance level and road grades."""
import unittest
import numpy as np
from shapely.geometry import box, Polygon
from jijeokdo.site3d import detail, grading


def plane(x, y):
    # Model-relative ground rising 0.1 m per metre to the east.
    return [x, y, 0.1*x]


class Boundary(unittest.TestCase):
    def setUp(self):
        self.data = dict(origin=[0, 0, 0], nodes=[[-50, -50, -5], [50, -50, 5], [50, 50, 5], [-50, 50, -5]],
                         triangles=[[0, 1, 2], [0, 2, 3]])
        self.site = box(0, 0, 20, 10)
        grading.clip_terrain(self.data, self.site)

    def test_balance_is_mean_height(self):
        # Ground 0.1x over x in [0,20] has mean 1.0.
        self.assertAlmostEqual(grading.balance(self.data), 1.0, places=6)

    def test_edges_sample_outside_and_classify(self):
        side = lambda x, y: ('도로', 'R1') if y < 0 else ('대지', 'P1')
        grading.boundary(self.data, self.site, plane, side)
        edges = self.data['grading']['edges']
        self.assertAlmostEqual(sum(e[4] for e in edges), 60.0, places=6)
        south = [e for e in edges if e[1] == 0 and e[3] == 0]
        self.assertTrue(south and all(e[6] == '도로' for e in south))
        east = [e for e in edges if e[0] == 20 and e[2] == 20]
        # Sampled 0.5 m outside the east side: x = 20.5.
        self.assertTrue(all(abs(e[5]-2.05) < 1e-6 for e in east))

    def test_bands(self):
        self.assertEqual([grading.band(v) for v in (0.2, -0.8, 1.5, -3)],
                         ['경미', '낮은 단차', '옹벽 검토', '높은 옹벽·안전시설 검토'])

    def test_wall_ring_and_pad(self):
        grading.wall(self.data, self.site, plane, thickness=0.3)
        wall = self.data['grading']['wall']
        ring = sum(Polygon([p[:2] for p in t]).area for t in wall['tris'])
        pad = sum(Polygon([p[:2] for p in t]).area for t in wall['pad'])
        self.assertAlmostEqual(pad, 19.4*9.4, places=6)
        self.assertAlmostEqual(ring+pad, 200, places=6)
        # Ring vertices carry ground at the nearest boundary point.
        from shapely.geometry import Point
        edge = self.site.boundary
        for tri in wall['tris']:
            for x, y, g in tri:
                p = edge.interpolate(edge.project(Point(x, y)))
                self.assertAlmostEqual(g, 0.1*p.x, places=4)
        self.assertTrue(wall['sides'])

    def test_wall_skipped_when_too_thin(self):
        data = dict(origin=[0, 0, 0], nodes=self.data['nodes'], triangles=self.data['triangles'])
        site = box(0, 0, 0.5, 10)
        grading.clip_terrain(data, site)
        grading.wall(data, site, plane, thickness=0.3)
        self.assertNotIn('wall', data['grading'])


class RoadGrades(unittest.TestCase):
    def test_longitudinal_and_cross(self):
        # 100 m long, 10 m wide road rising 5 m along x, 0.2 m across y.
        road = Polygon([(0, 0, 0), (100, 0, 5), (100, 10, 5.2), (0, 10, 0.2)])
        rows = detail.road_grades([('차도', 'a', road, ''), ('보도', 'b', road, '')])
        self.assertEqual(len(rows), 1)
        fid, kind, length, longitudinal, cross, lo, hi, rms = rows[0][:8]
        self.assertEqual((fid, kind), ('a', '일반'))
        self.assertAlmostEqual(length, 100, places=2)
        self.assertAlmostEqual(longitudinal, 5.0, places=2)
        self.assertAlmostEqual(cross, 2.0, places=2)
        self.assertLess(rms, 1e-6)

    def test_short_pieces_skipped(self):
        road = Polygon([(0, 0, 0), (5, 0, 0), (5, 3, 0), (0, 3, 0)])
        self.assertEqual(detail.road_grades([('차도', 'a', road, '')]), [])


if __name__ == '__main__':
    unittest.main()

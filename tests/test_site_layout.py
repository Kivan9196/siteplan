"""SITE 중심, 도곽 여유와 도로 중심선 회귀 시험."""
import unittest
from shapely.geometry import box, LineString, Polygon, Point
from jijeokdo import core
from jijeokdo.__main__ import _site_meta, _plan_frames, load_cfg

S = core.S


class SiteLayout(unittest.TestCase):
    def test_work_origin_remains_fixed(self):
        meta = dict(org=[100, 200], center=[400, 500])
        site = box(0, 0, 10*S, 10*S).union(box(80*S, 40*S, 100*S, 80*S))
        revised = _site_meta(meta, site)
        self.assertEqual(revised['center'], [150, 240])
        self.assertEqual(revised['org'], meta['org'])
        self.assertEqual(meta['center'], [400, 500])

    def test_asymmetric_road_fits_at_site_center(self):
        site = box(0, 0, 175*S, 100*S)
        road = box(-10*S, 100*S, 185*S, 119*S)
        _, (_, _, scale) = core.pick_scale(site, [road], (786, 495), [250, 300], 20)
        self.assertEqual(scale, 300)
        _, (_, _, scale) = core.pick_scale(site, [road], (786, 495), [250, 300], 20, force=250)
        self.assertEqual(scale, 250)

    def test_longest_edge_wins(self):
        site = Polygon([(0, 0), (140*S, 20*S), (120*S, 80*S), (0, 80*S)])
        _, (name, _, _) = core.pick_scale(site, [], (786, 495), [500])
        self.assertEqual(name, '141m 변 정렬')

    def test_multi_frame_recommended_radius(self):
        sites = [('A', box(0, 0, 100*S, 100*S), 0),
                 ('B', box(300*S, 100*S, 360*S, 170*S), 0)]
        site = sites[0][1].union(sites[1][1])
        meta = _site_meta(dict(org=[0, 0]), site)
        frames, radius = _plan_frames(sites, site, [0, 0], meta, load_cfg(), {'paved': []})
        self.assertEqual(len(frames), 3)
        self.assertGreaterEqual(radius, 180)

    def test_bent_frontage(self):
        site = Polygon([(0, 0), (80*S, 0), (80*S, 70*S), (60*S, 130*S), (0, 130*S)])
        edge = LineString([(80*S, 0), (80*S, 70*S), (60*S, 130*S)])
        road = edge.buffer(9*S).difference(site.buffer(300))
        lines = core.road_centerlines(road, site)
        for p in [Point(84*S, 25*S), Point(74*S, 100*S)]:
            self.assertLess(min(l.distance(p) for l in lines), S)

    def test_shared_frontage(self):
        lines = [LineString([(0, 0), (120*S, 0)]), LineString([(150*S, 200), (20*S, 200)])]
        result = core._clean_frontages(lines, box(-S, -S, 160*S, S))
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0].length, 150*S, delta=10)

    def test_separate_parallel_roads(self):
        lines = [LineString([(0, y), (50*S, y)]) for y in (0, 4*S)]
        self.assertEqual(len(core._clean_frontages(lines, box(0, -S, 50*S, 6*S))), 2)

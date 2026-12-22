"""Road cross-section rule (0.9.8), boundary strips, surveyed overrides, furniture and 1.0.0 switches."""
import unittest
from unittest import mock
import numpy as np
from shapely.geometry import box, LineString, Point, Polygon
from jijeokdo.site3d import streets, elements, crossings


def bars_in(g):
    return [b for _,bars in crossings.stripes(g) for b in bars]


def flat(xy):
    return np.zeros(len(xy))


ASKED = []


def run(parcels, site, sprd, extra=None, buildings=(), rows=(), on=None, ramps=True):
    layers = {'lt_l_sprd': sprd, **(extra or {})}
    data = dict(origin=[0, 0, 0], mapWarnings=[], ramps=ramps)

    def wfs(layer, *a):
        ASKED.append(layer)
        return layers.get(layer, [])
    with mock.patch.object(streets, 'wfs', wfs):
        strips = streets.generate(data, Point(0, 0).buffer(150), site, parcels, list(rows), list(buildings),
                                  flat, None, '', '', on=on)
    return data['streets'], strips


def xy(polys):
    return np.array([p[:2] for poly in polys for p in poly])


class Rule(unittest.TestCase):
    def test_thresholds(self):
        cases = {5.9: ('6m 미만', (0, 0), False, False), 6: ('6~9m', (0, 0), True, False),
                 9: ('6~9m', (0, 0), True, False), 9.01: ('9~12m', (1.5, 0), True, False),
                 12: ('9~12m', (1.5, 0), True, False), 12.5: ('12~18m', (1.5, 1.5), True, True),
                 18: ('12~18m', (1.5, 1.5), True, True), 20: ('18~24m', (2, 2), True, True),
                 24: ('18~24m', (2, 2), True, True), 25: ('24m 초과', (3, 3), True, True)}
        for width, (label, walks, centre, lanes) in cases.items():
            got = streets.rule(width)
            self.assertEqual((got[0], got[1], got[2], got[3]), (label, walks, centre, lanes), width)
        self.assertTrue(streets.rule(10)[4])
        self.assertFalse(streets.rule(13)[4])

    def test_width_snaps_to_half_metre(self):
        np.testing.assert_allclose(streets.nominal([5.92, 5.7, 6.01, 8.9, 9.2]), [6, 5.5, 6, 9, 9])
        runs = streets.classify(np.full(20, 2.96), np.full(20, 2.96))
        self.assertEqual([r[2] for r in runs], ['6~9m'])

    def test_lane_count(self):
        self.assertEqual([streets.lane_count(h) for h in (1, 4.5, 6, 9.6, 30)], [1, 1, 2, 3, 5])

    def test_short_runs_fold_into_neighbours(self):
        self.assertEqual(streets.runs(['A']*10+['B']*2+['A']*10), [(0, 22, 'A')])
        self.assertEqual(streets.runs(['A']*3+['B']*10), [(0, 13, 'B')])
        self.assertEqual(streets.runs(['A']*5+['B']*5), [(0, 5, 'A'), (5, 10, 'B')])

    def test_ray_cast_to_both_curbs(self):
        edges = streets.Edges(box(0, 0, 10, 100))
        d = edges.cast([[3, 50], [3, 50]], [[1, 0], [-1, 0]], 45)
        np.testing.assert_allclose(d, [7, 3])
        self.assertTrue(np.isnan(edges.cast([[3, 50]], [[1, 0]], 5))[0])

    def test_dashes_paint_and_gap(self):
        pieces = streets.dashes([[0, 0], [20, 0]], (3, 5))
        self.assertEqual([round(p[0][0], 6) for p in pieces], [0, 8, 16])
        self.assertAlmostEqual(pieces[-1][-1][0], 19)

    def test_crosswalk_bars(self):
        bars = bars_in(box(0, 0, 8.5, 3))
        self.assertEqual(len(bars), 9)
        self.assertTrue(all(abs(b.area-.45*3) < 1e-6 for b in bars))


class Strip(unittest.TestCase):
    road = (1, {'jibun': '1도'}, box(-200, -8.5, 200, 8.5))
    lot = (2, {'jibun': '2대'}, box(-20, 8.5, 20, 40))

    def test_front_setback_becomes_road(self):
        roads, strips = streets.road_area([self.road, self.lot], box(-20, 10.5, 20, 40), Point(0, 0).buffer(150))
        self.assertEqual(len(strips), 1)
        self.assertAlmostEqual(strips[0].area, 80, places=3)
        self.assertTrue(roads.contains(Point(0, 9.5)))

    def test_side_gap_stays_land(self):
        _, strips = streets.road_area([self.road, self.lot], box(-19, 8.5, 20, 40), Point(0, 0).buffer(150))
        self.assertEqual(strips, [])

    def test_site_over_road_is_removed(self):
        roads, _ = streets.road_area([self.road, self.lot], box(-20, 6, 20, 40), Point(0, 0).buffer(150))
        self.assertFalse(roads.contains(Point(0, 7)))

    def test_parcel_gap_is_sealed(self):
        a = (1, {'jibun': '1도'}, box(-100, -5, 0, 5))
        b = (2, {'jibun': '2도'}, box(0.1, -5, 100, 5))
        roads, _ = streets.road_area([a, b], box(-10, 50, 10, 70), Point(0, 0).buffer(150))
        self.assertEqual(roads.geom_type, 'Polygon')


class WalkSurfaceTest(unittest.TestCase):
    def setUp(self):
        self.mesh = streets.WalkSurface(dict(
            origin=[200000, 400000, 20],
            nodes=[[0,0,0], [2,0,0], [0,2,0], [2,2,2]],
            triangles=[[0,1,2], [1,2,3]]))

    def test_bent_ground_inside_cap_and_curb(self):
        faces = self.mesh.mesh([box(200000,400000.5,200002,400001.5)],
                               [[(200000,400000.5),(200002,400000.5)]])
        curbs = [np.array(q) for q in faces if len(q) == 4]
        self.assertEqual(len(curbs), 2)
        for q in curbs:
            np.testing.assert_allclose(q[3:1:-1] - q[:2], [[0,0,.2]]*2)
        area = 0
        for face in faces:
            if len(face) == 3:
                area += Polygon(face).area
            else:
                face = face[2:]
            for x,y,z in [*face,np.mean(face,axis=0)]:
                self.assertAlmostEqual(z-max(0,x+y-2), .2)
        self.assertAlmostEqual(area, 2)

    def test_hole_and_shared_terrain_edge(self):
        ring = box(199999,399999,200003,400003).difference(box(200000.5,400000.5,200001.5,400001.5))
        faces = self.mesh.mesh([ring], [[(200002,400000),(200000,400002)]])
        self.assertAlmostEqual(sum(Polygon(t).area for t in faces if len(t)==3), 3)
        self.assertEqual(sum(len(f)==4 for f in faces), 1)


class Generate(unittest.TestCase):
    sprd = [({'rn': '시험로', 'road_bt': '17'}, LineString([(-200, 0), (200, 0)]))]

    def test_setback_frontage_follows_rule(self):
        road = (1, {'jibun': '1도'}, box(-200, -8.5, 200, 8.5))
        lot = (2, {'jibun': '2대'}, box(-30, 8.5, 30, 40))
        s, strips = run([road, lot], box(-30, 10.5, 30, 40), self.sprd)
        self.assertEqual(len(strips), 1)
        labels = {r[3]: r for r in s['report']}
        self.assertIn('12~18m', labels)
        self.assertIn('18~24m', labels)
        self.assertEqual(labels['18~24m'][10], '예')
        self.assertEqual(labels['18~24m'][5:7], [2.0, 2.0])
        pts = xy(s['walk_rule'])
        front = pts[(np.abs(pts[:, 0]) < 20)]
        self.assertTrue(np.any(np.isclose(front[:, 1], 10.5, atol=.05)))
        self.assertTrue(np.any(np.isclose(front[:, 1], 8.5, atol=.05)))
        away = pts[(pts[:, 0] < -60) & (pts[:, 1] > 0)]
        self.assertAlmostEqual(away[:, 1].min(), 7.0, places=1)
        self.assertTrue(s['mark_rule']['yellow'] and s['mark_rule']['white'])
        curbs = [q for q in s['walk_rule'] if len(q) == 4]
        ends = [q for q in curbs if abs(q[0][0]-q[1][0]) < .01 and abs(abs(q[0][1]-q[1][1])-2.0) < .01]
        self.assertGreaterEqual(len(ends), 4)
        tops = [t for t in s['walk_rule'] if len(t) == 3]
        self.assertTrue(all(abs(p[2]-streets.WALK_LIFT) < 1e-9 for t in tops for p in t))
        # 1.0.1: blocks stand 200 mm above the road, curb faces exactly that high.
        self.assertAlmostEqual(streets.WALK_LIFT, .2)
        self.assertTrue(all(abs(q[3][2]-q[0][2]-.2) < 1e-9 and abs(q[2][2]-q[1][2]-.2) < 1e-9 for q in curbs))

    def test_narrow_road_has_no_paint_or_walk(self):
        road = (1, {'jibun': '1도'}, box(-200, -2.5, 200, 2.5))
        s, _ = run([road], box(-10, 60, 10, 80), [({'road_bt': '5'}, LineString([(-200, 0), (200, 0)]))])
        self.assertEqual({r[3] for r in s['report']}, {'6m 미만'})
        self.assertEqual(s['walk_rule'], [])
        self.assertEqual(s['mark_rule'], {'yellow': [], 'white': []})

    def test_one_sidewalk_goes_to_the_built_side(self):
        road = (1, {'jibun': '1도'}, box(-200, -5, 200, 5))
        homes = [box(-60, -20, 60, -7)]
        s, _ = run([road], box(-10, 60, 10, 80), [({'road_bt': '10'}, LineString([(-200, 0), (200, 0)]))],
                   buildings=homes)
        pts = xy(s['walk_rule'])
        self.assertTrue(len(pts) and pts[:, 1].max() < -3.4)
        self.assertEqual(s['mark_rule']['white'], [])

    def test_surveyed_paint_and_sidewalk_replace_rule(self):
        road = (1, {'jibun': '1도'}, box(-200, -10, 200, 10))
        hd = {'lt_l_b2surfacelinemark': [({'kind': 501, 'type': 121}, LineString([(-200, 0), (-40, 0)]))]}
        walk = Polygon([(40, 7), (140, 7), (140, 10), (40, 10)])
        rows = [('보도', 'w1', walk, '1')]
        s, _ = run([road], box(-10, 60, 10, 80), [({'road_bt': '20'}, LineString([(-200, 0), (200, 0)]))],
                   extra=hd, rows=rows)
        yellow = xy(s['mark_rule']['yellow'])
        self.assertTrue(len(yellow) and yellow[:, 0].min() > -50)
        self.assertTrue(s['mark_hd']['yellow'])
        north = xy(s['walk_rule'])
        north = north[north[:, 1] > 0]
        self.assertFalse(np.any((north[:, 0] > 50) & (north[:, 0] < 120)))
        self.assertTrue(s['walk_hd'])

    def test_paint_only_near_centre(self):
        road = (1, {'jibun': '1도'}, box(-200, -10, 200, 10))
        extra = {'lt_l_b2surfacelinemark': [({'kind': 503, 'type': 212}, LineString([(-140, 3), (140, 3)]))],
                 'lt_p_c6postpoint': [({'type': 2}, Point(20, -9)), ({'type': 1}, Point(-120, 9))],
                 'lt_c_b3surfacemark': [({'kind': 5321}, box(-120, -8, -117, 0.5)), ({'kind': 5321}, box(10, -8, 13, 0.5)),
                                        ({'kind': 5381}, box(-100, 2, -98, 4))],
                 'lt_c_c4speedbump': [({'type': 1}, box(-110, -8, -108, 8))]}
        with mock.patch.object(streets, 'PAINT_RADIUS', 50.0):
            s, _ = run([road], box(-10, 60, 10, 80), [({'road_bt': '20'}, LineString([(-200, -1), (200, -1)]))],
                       extra=extra)
        for polys in [*s['mark_rule'].values(), *s['mark_hd'].values()]:
            if polys:
                self.assertLess(np.abs(xy(polys)[:, 0]).max(), 52)
        self.assertEqual(s['furniture']['bumps'], [])
        self.assertEqual(len(s['mark_hd']['white']) > 0, True)
        self.assertGreater(np.abs(xy(s['walk_rule'])[:, 0]).max(), 100)

    def test_no_signals_or_posts(self):
        # 0.9.9: survey points are signal heads over the road; poles there stood in the carriageway.
        road = (1, {'jibun': '1도'}, box(-200, -10, 200, 10))
        extra = {'lt_p_c1trafficlight': [({'type': 11}, Point(30, 0, 6.0))],
                 'lt_p_c6postpoint': [({'type': 2}, Point(31, -9))]}
        ASKED.clear()
        s, _ = run([road], box(-10, 60, 10, 80), self.sprd, extra=extra)
        self.assertEqual(set(s['furniture']), {'bumps', 'guards', 'lights', 'trees'})
        self.assertNotIn('lt_p_c1trafficlight', ASKED)
        self.assertNotIn('lt_p_c6postpoint', ASKED)
        self.assertNotIn('signals', s['stats'])


def is_rect(poly):
    c = np.asarray(poly.exterior.coords)[:-1]
    if len(c) != 4:
        return False
    sides = [c[(i+1) % 4]-c[i] for i in range(4)]
    return all(abs(np.dot(sides[i], sides[(i+1) % 4])) < 1e-6 for i in range(4))


class Crosswalk(unittest.TestCase):
    """1.0.0: whole rectangular bars only (user, 2026-12-15)."""

    def test_skewed_outline_drops_cut_bars(self):
        outline = Polygon([(0, 0), (10, 0), (12, 4), (2, 4)])
        bars = bars_in(outline)
        self.assertGreaterEqual(len(bars), 8)
        for bar in bars:
            self.assertTrue(is_rect(bar))
            self.assertAlmostEqual(bar.area, .45*4, places=6)
            self.assertGreaterEqual(bar.intersection(outline).area, .995*bar.area-1e-9)
        xs = [bar.bounds[0] for bar in bars]
        self.assertGreater(min(xs), 1.5)
        self.assertLess(max(xs), 10)

    def test_bars_stay_whole_at_circle_and_sidewalk(self):
        from shapely import STRtree
        walk = STRtree([box(7, -1, 9, 4)])
        lot = box(0, 0, 8.5, 3)
        bars,_,reason = crossings.place(lot,box(-1,-1,5,4),walk,None,None,[])
        self.assertFalse(bars)
        self.assertIn('경계',reason)
        bars,_,_ = crossings.place(lot,box(-1,-1,12,4),walk,None,None,[])
        self.assertTrue(all(bar.bounds[2] <= 7.1 for bar in bars))
        self.assertEqual(len(bars), 7)

    def test_surveyed_bars_kept_as_rectangles(self):
        parts = [box(i, 0, i+.45, 3) for i in range(5)]+[Polygon([(6, 0), (6.45, 0), (6.45, 3)])]
        from shapely.geometry import MultiPolygon
        bars = bars_in(MultiPolygon(parts))
        self.assertEqual(len(bars), 5)
        self.assertTrue(all(is_rect(b) for b in bars))


class Furnish(unittest.TestCase):
    def rim(self, width, start=10.):
        pts = np.array([[0., 0.], [100., 0.]])
        return (pts, np.array([[0., 1.], [0., 1.]]), np.array([width, width]), 8., start)

    def test_lights_and_trees_along_a_curb(self):
        lights, trees = streets.furnish([self.rim(3.)], box(-10, -10, 110, 10))
        self.assertEqual([round(l[0]) for l in lights], [10, 40, 70])
        self.assertTrue(all(abs(l[1]-streets.LIGHT_BACK) < 1e-9 for l in lights))
        self.assertTrue(all(abs(l[2]-(-90)) < 1e-6 for l in lights))   # arm toward the road (-y)
        self.assertTrue(all(l[3] == 8. and l[4] for l in lights))
        xs = [t[0] for t in trees]
        self.assertTrue(xs and all(abs(t[1]-streets.TREE_BACK) < 1e-9 for t in trees))
        self.assertTrue(all(min(abs(x-l[0]) for l in lights) >= streets.TREE_CLEAR for x in xs))

    def test_narrow_walk_no_trees_and_clearances(self):
        lights, trees = streets.furnish([self.rim(1.5)], box(-10, -10, 110, 10))
        self.assertEqual(trees, [])
        self.assertEqual(len(lights), 3)
        from shapely import STRtree
        lights, _ = streets.furnish([self.rim(1.5)], box(-10, -10, 110, 10),
                                    houses=STRtree([box(35, 0, 45, 5)]), crossings=STRtree([box(68, -5, 72, 0)]))
        self.assertEqual([round(l[0]) for l in lights], [10])
        lights, trees = streets.furnish([self.rim(3.)], box(-10, -10, 50, 10), lights_on=False)
        self.assertEqual(lights, [])
        self.assertTrue(trees and max(t[0] for t in trees) < 50)

    def test_no_sidewalk_pole_on_the_rim(self):
        lights, trees = streets.furnish([self.rim(0.)], box(-10, -10, 110, 10))
        self.assertTrue(all(abs(l[1]) < 1e-9 and not l[4] for l in lights))
        self.assertEqual(trees, [])


class Switches(unittest.TestCase):
    sprd = [({'rn': '시험로', 'road_bt': '20'}, LineString([(-200, 0), (200, 0)]))]
    road = (1, {'jibun': '1도'}, box(-200, -10, 200, 10))

    def test_wide_road_gets_lights_and_trees_on_both_walks(self):
        s, _ = run([self.road], box(-10, 60, 10, 80), self.sprd)
        f = s['furniture']
        self.assertTrue(f['lights'] and f['trees'])
        for x, y, z, angle, height in f['lights']:
            self.assertTrue(8 <= abs(y) <= 10, y)
            self.assertAlmostEqual(z, streets.WALK_LIFT)
            self.assertEqual(height, 10.)
            self.assertAlmostEqual(abs(angle), 90, places=3)
            self.assertLess(y*np.sin(np.radians(angle)), 0)      # arm reaches over the road
        self.assertEqual({np.sign(l[1]) for l in f['lights']}, {-1, 1})
        self.assertTrue(all(8 <= abs(t[1]) <= 10 for t in f['trees']))
        self.assertEqual(s['stats']['lights'], len(f['lights']))

    def test_lane_road_without_walk_poles_at_edge(self):
        road = (1, {'jibun': '1도'}, box(-200, -3.5, 200, 3.5))
        s, _ = run([road], box(-10, 60, 10, 80), [({'road_bt': '7'}, LineString([(-200, 0), (200, 0)]))])
        f = s['furniture']
        self.assertEqual(s['walk_rule'], [])
        self.assertTrue(f['lights'])
        self.assertEqual(f['trees'], [])
        for x, y, z, angle, height in f['lights']:
            self.assertAlmostEqual(abs(y), 3.5-streets.EDGE_POLE, places=6)
            self.assertEqual(z, 0)
            self.assertEqual(height, 6.)

    def test_ramps_require_walk_and_paint_and_can_be_disabled(self):
        extra={'lt_c_b3surfacemark':[({'id':'a','kind':5321},box(10,-8,13,8))]}
        for on,enabled,count in [(['walk','crosswalk'],True,2),(['walk','crosswalk'],False,0),
                                 (['walk'],True,0),(['crosswalk'],True,0)]:
            s,_=run([self.road],box(-10,60,10,80),self.sprd,extra=extra,on=on,ramps=enabled)
            self.assertEqual(s['stats']['ramp_ends'],count)
            self.assertEqual(bool(s['mark_hd']['white']),'crosswalk' in on)
            if 'walk' in on:
                tops=[v[2] for f in s['walk_rule'] if len(f)==3 for v in f]
                self.assertAlmostEqual(min(tops),.02 if count else .20)

    def test_left_out_elements_are_not_built_or_requested(self):
        from jijeokdo.site3d import elements
        extra = {'lt_l_b2surfacelinemark': [({'kind': 501, 'type': 121}, LineString([(-50, 0), (50, 0)]))],
                 'lt_c_b3surfacemark': [({'kind': 5321}, box(10, -8, 13, 8))],
                 'lt_c_c4speedbump': [({'type': 1}, box(-30, -8, -28, 8))]}
        off = ['lanes', 'crosswalk', 'bumps', 'guards', 'lights', 'street_trees']
        ASKED.clear()
        s, _ = run([self.road], box(-10, 60, 10, 80), self.sprd, extra=extra, on=elements.enabled(off))
        # A walk needs crossing locations for refuges and C3 edges even with paint off.
        self.assertEqual(ASKED, ['lt_l_sprd','lt_c_b3surfacemark','lt_l_c3vehicleprotectionsafety'])
        self.assertTrue(s['walk_rule'])
        self.assertEqual(s['mark_rule'], {'yellow': [], 'white': []})
        self.assertFalse(any(s['mark_hd'].values()))
        self.assertEqual(s['furniture'], dict(bumps=[], guards=[], lights=[], trees=[]))
        self.assertTrue(s['report'])
        ASKED.clear()
        s, _ = run([self.road], box(-10, 60, 10, 80), self.sprd, extra=extra, on=elements.enabled(['walk']))
        self.assertEqual(s['walk_rule'], [])
        self.assertEqual(s['walk_hd'], [])
        self.assertTrue(s['furniture']['lights'])
        self.assertTrue(all(l[2] == 0 for l in s['furniture']['lights']))
        self.assertIn('lt_c_b3surfacemark', ASKED)
        self.assertEqual(s['stats']['crosswalk_bars'], 17)


class Marks(unittest.TestCase):
    def test_each_surveyed_kind_is_independent(self):
        lines = {'501':'centre', '502':'uturn', '503':'lane_lines', '504':'exclusive',
                 '505':'edge', '506':'no_change', '515':'no_parking', '516':'no_parking',
                 '525':'guide', '530':'stop', '531':'safety', '999':'other_lines'}
        extra = {
            'lt_l_b2surfacelinemark': [
                ({'kind':int(code), 'type':211}, LineString([(x,1), (x,5)]))
                for x,code in enumerate(lines)],
            'lt_c_b3surfacemark': [({'kind':5321},box(25,0,33.5,3))],
            'lt_c_c4speedbump': [({},box(40,0,43,4))]}
        for key in elements.MARK_KEYS:
            with self.subTest(key=key):
                s, _ = run([Switches.road], box(-10,60,10,80), [], extra=extra, on=[key])
                self.assertEqual([k for k,n in s['marking_pieces'].items() if n], [key])
                self.assertEqual(bool(s['furniture']['bumps']), key=='bumps')
                self.assertEqual(bool(s['stats']['crosswalk_bars']), key=='crosswalk')
                if key in elements.LINE_KEYS:
                    # All lines are white. Distinguish their geometry by position.
                    actual = set(np.rint(xy(s['mark_hd']['white'])[:,0]))
                    self.assertEqual(actual, {i for i,k in enumerate(lines.values()) if k==key})

    def test_width_rule_marks_are_independent(self):
        road = (1, {'jibun':'1도'}, box(-200,-12,200,12))
        for key in ('centre','lane_lines','edge','stop'):
            with self.subTest(key=key):
                s, _ = run([road], box(-10,60,10,80), Switches.sprd, on=[key])
                self.assertEqual([k for k,n in s['marking_pieces'].items() if n],
                                 [] if key=='stop' else [key])
                self.assertEqual(bool(s['mark_rule']['yellow']), key=='centre')
                self.assertEqual(bool(s['mark_rule']['white']), key in ('edge','lane_lines'))

    def test_all_off_with_trees_keeps_crossing_clear_but_unpainted(self):
        extra = {'lt_c_b3surfacemark':[({'kind':'5321'},box(10,-8,13,.5))]}
        on = elements.enabled(elements.parse('markings'))
        s, _ = run([Switches.road], box(-10,60,10,80), Switches.sprd, extra=extra, on=on)
        self.assertFalse(any(s['mark_rule'].values()) or any(s['mark_hd'].values()))
        self.assertEqual(s['stats']['hd_marks'], 0)
        self.assertFalse(s['furniture']['bumps'])
        self.assertTrue(s['walk_rule'] and s['furniture']['lights'])
        self.assertFalse(set(elements.MARK_KEYS) & set(on))
        self.assertEqual(set(elements.parse('lanes')), set(elements.LINE_KEYS))

    def test_arrows_letters_and_numbers_are_never_drawn(self):
        # 1.0.0: the data holds only bounding rectangles for these; they showed as white blocks.
        road = (1, {'jibun': '1도'}, box(-200, -10, 200, 10))
        extra = {'lt_c_b3surfacemark': [({'kind': k}, box(x, -6, x+.8, -2)) for k, x in
                                        (('5371', -40), ('5381', -30), ('5382', -20), ('534', -10), ('544', 0))]}
        s, _ = run([road], box(-10, 60, 10, 80), Switches.sprd, extra=extra)
        self.assertEqual(s['mark_hd'], {'yellow': [], 'white': [], 'blue': []})
        extra['lt_c_b3surfacemark'].append(({'kind': '5321'}, box(20, -8, 23, 8)))
        s, _ = run([road], box(-10, 60, 10, 80), Switches.sprd, extra=extra)
        pts = xy(s['mark_hd']['white'])
        self.assertTrue(len(pts) and pts[:, 0].min() >= 20 - 1e-6)


class Elements(unittest.TestCase):
    def test_parse_and_enabled(self):
        from jijeokdo.site3d import elements
        self.assertEqual(elements.parse(' lights, street_trees,lights '), ['lights', 'street_trees'])
        self.assertEqual(elements.parse(''), [])
        with self.assertRaises(ValueError):
            elements.parse('lights,signals')
        on = elements.enabled(['lights'])
        self.assertNotIn('lights', on)
        self.assertEqual(on, [k for k in elements.KEYS if k != 'lights'])
        self.assertEqual(elements.enabled(None), list(elements.KEYS))
        self.assertEqual(set(elements.GROUPS), {g for _, _, g in elements.ELEMENTS})


if __name__ == '__main__':
    unittest.main()

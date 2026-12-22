import json
import unittest

import shapely as sh
from shapely.geometry import Point, box

from jijeokdo.site3d import diagnostic_crossings, pedestrian


def mesh(geometry, z):
    return [[[x, y, z] for x, y in tri.exterior.coords[:-1]]
            for tri in sh.get_parts(sh.constrained_delaunay_triangles(geometry))]


def bands(first, last, y=0):
    return [list(box(x - .15, y - .7, x + .15, y + .7).exterior.coords)[:-1] for x in (first, last)]


def sample(walk=None, top=.02):
    geometry = (box(-30, -2, -2, 2).union(box(10, -2, 35, 2))) if walk is None else walk
    ground = mesh(box(-50, -30, 80, 30), 0.)
    return dict(origin=[1000, 2000, 0], elements=['walk', 'crosswalk'],
                nodes=[vertex for face in ground for vertex in face], triangles=[[0, 1, 2], [3, 4, 5]],
                streets=dict(walk_rule=mesh(geometry, top), bars_xy={'walk': bands(0, 8)},
                             approaches=[['walk', 'A', 998, 2000, 2.0, '접속 후보'],
                                         ['walk', 'B', 1010, 2000, 2.0, '접속 후보']]))


def inspect(model):
    previous = diagnostic_crossings.analyze(model)
    return pedestrian.analyze(model, previous), previous


class PedestrianTests(unittest.TestCase):
    def test_continuous_width_catches_a_gap_between_three_older_rays(self):
        left = box(-30, -2, -2, 2)
        slit = box(-3.40, .22, -2.00, .32)
        model = sample(left.difference(slit).union(box(10, -2, 35, 2)))
        before = json.dumps(model, sort_keys=True)
        report, previous = inspect(model)
        self.assertEqual(previous['rows'][0]['level'], 3)
        self.assertTrue(all(1.9 < value < 2.1 for value in previous['rows'][0]['ends'][0]['hits']))
        row = report['rows'][0]
        self.assertEqual(row['oldLevel'], 3)
        self.assertEqual(row['phase'], 'additional-review')
        self.assertEqual(row['status'], 'review')
        self.assertLess(row['ends'][0]['width'], .5)
        self.assertFalse(row['ends'][0]['fullBand'])
        self.assertAlmostEqual(row['ends'][0]['fullWidthRuns'][0][0], 3.4, places=2)
        self.assertEqual(report['totals']['additionalReview'], 1)
        self.assertEqual(json.dumps(model, sort_keys=True), before)
        json.dumps(report, allow_nan=False)

    def test_disconnected_bands_do_not_sum_into_a_continuous_landing(self):
        left = box(-2.4, -2, -2, 2).union(box(-2.9, -2, -2.5, 2))
        report, _ = inspect(sample(left.union(box(10, -2, 35, 2))))
        end = report['rows'][0]['ends'][0]
        self.assertEqual(end['status'], 'review')
        self.assertAlmostEqual(end['depth'], .40)
        self.assertEqual(len(end['fullWidthRuns']), 1)

    def test_low_height_candidate_and_unknown_height_are_distinct(self):
        model = sample()
        row = inspect(model)[0]['rows'][0]
        self.assertEqual(row['status'], 'candidate')
        self.assertEqual(row['ends'][0]['heightDelta'], .02)
        self.assertTrue(row['ends'][0]['fullBand'])
        self.assertEqual(row['ends'][0]['heightSamples'], 9)
        self.assertEqual(row['ends'][0]['support'], 'ground')
        model['nodes'] = []
        review = inspect(model)[0]['rows'][0]
        self.assertEqual(review['status'], 'unknown')
        self.assertIsNone(review['ends'][0]['heightDelta'])
        self.assertEqual(review['ends'][0]['width'], 1.2)

    def test_height_obstruction_and_unsupported_upper_path(self):
        lifted = sample(top=.20)
        row = inspect(lifted)[0]['rows'][0]
        self.assertEqual(row['status'], 'review')
        self.assertEqual(row['ends'][0]['heightDelta'], .20)
        model = sample(box(10, -2, 35, 2))
        street = model['streets']
        street['walk_hd'] = mesh(box(-30, -2, -2, 2), 4.)
        street['supported_outputs'] = [dict(role='walk_hd', support='deck-a', start=0, count=len(street['walk_hd']))]
        row = inspect(model)[0]['rows'][0]
        self.assertEqual(row['ends'][0]['status'], 'review')
        self.assertEqual(row['ends'][0]['otherSupports'], ['deck-a'])
        self.assertIsNone(row['ends'][0]['component'])

    def test_obstacles_consider_height_and_ground_support(self):
        model = sample()
        obstruction = [list(box(-1.8, -.2, -1.2, .2).exterior.coords)]
        model['buildings'] = [dict(id='standing', loops=obstruction, base=0, height=2),
                              dict(id='above', loops=obstruction, base=6, height=2),
                              dict(id='uncertain', loops=obstruction)]
        result = inspect(model)[0]['rows'][0]['ends'][0]
        self.assertEqual(result['status'], 'review')
        self.assertEqual([(item['id'], item['status']) for item in result['obstacles']],
                         [('standing', 'overlap'), ('uncertain', 'unknown')])

    def test_same_component_island_candidate_with_distinct_crossings(self):
        waterless = box(-35, -3, -2, 3).union(box(24, -3, 57, 3)).union(box(9, -2, 13, 2))
        model = sample(waterless)
        model['streets']['bars_xy']['next'] = bands(14, 22)
        report, _ = inspect(model)
        self.assertEqual(len(report['links']), 1)
        link = report['links'][0]
        self.assertEqual((link['fromId'], link['fromSide'], link['toId'], link['toSide']), ('walk', 'B', 'next', 'A'))
        self.assertEqual(link['status'], 'candidate')
        # A hole within the same component can still block the direct connection.
        blocked = waterless.difference(Point(11, 0).buffer(.4))
        model['streets']['walk_rule'] = mesh(blocked, .02)
        review = inspect(model)[0]
        self.assertEqual(review['links'][0]['status'], 'unknown')

        model['streets']['walk_rule'] = mesh(waterless, .02)
        model['buildings'] = [dict(id='barrier', loops=[list(box(10.7, -.15, 11.2, .15).exterior.coords)],
                                   base=0., height=1.4)]
        obstructed = inspect(model)[0]['links'][0]
        self.assertEqual(obstructed['status'], 'unknown')
        self.assertEqual([item['id'] for item in obstructed['obstacles']], ['barrier'])

    def test_reviewer_reuses_indices_for_candidates_without_prior_measurements(self):
        model = sample()
        previous = diagnostic_crossings.analyze(model)
        reviewer = pedestrian.Reviewer(model)
        original = pedestrian.analyze(model, previous, reviewer=reviewer)
        candidate = reviewer.measure('walk', bands(-.3, 7.7))
        self.assertAlmostEqual(candidate['ends'][0]['gap'], 1.7)
        self.assertAlmostEqual(original['rows'][0]['ends'][0]['gap'], 2)
        self.assertIsNone(candidate['oldLevel'])

    def test_disabled_walk_is_unknown_even_if_stale_geometry_exists(self):
        model = sample()
        model['elements'] = ['crosswalk']
        report, _ = inspect(model)
        self.assertEqual(report['rows'][0]['status'], 'unknown')
        self.assertEqual(report['rows'][0]['ends'][0]['reason'], '보도 생성 꺼짐')

    def test_island_without_next_crossing_is_reported_only_with_island_evidence(self):
        model = sample(box(-3.5, -1, -1, 1).union(box(10, -2, 48, 2)))
        self.assertEqual(inspect(model)[0]['rows'][0]['status'], 'candidate')
        model['streets']['edge_audit'] = [[998, 2000.99, 2, '폐합선 · 교통섬 추정']]
        report, _ = inspect(model)
        self.assertEqual(report['rows'][0]['status'], 'unknown')
        self.assertEqual(report['rows'][0]['ends'][0]['islandLinks'][0]['status'], 'unknown')

    def test_competing_next_crossings_are_counted_as_pairs_within_one_island(self):
        surfaces = box(-32, -3, -2, 3).union(box(26, -3, 60, 3)).union(box(9, -3, 13, 3))
        model = sample(surfaces)
        model['streets']['bars_xy'].update(next=bands(14, 24, -1.4), other=bands(14, 24, 1.4))
        report, _ = inspect(model)
        self.assertEqual((report['totals']['islandComponents'], report['totals']['islandEnds'],
                          report['totals']['islandPairs'], report['totals']['islandCandidatePairs']), (1, 3, 3, 0))
        self.assertTrue(all('접점 3개' in link['reason'] for link in report['links']))


if __name__ == '__main__':
    unittest.main()

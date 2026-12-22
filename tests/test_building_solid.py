import unittest

from shapely.geometry import Polygon, box

from jijeokdo.site3d.building_solid import COURTYARD_CLEARANCE_M, separate_courtyards


class BuildingSolidTests(unittest.TestCase):
    def setUp(self):
        self.shell = box(0, 0, 20, 20).exterior

    def test_courtyard_touching_outer_ring_at_a_point_keeps_outer_and_hole(self):
        # A valid planar outline still creates a four-face vertical edge on extrusion.
        source = Polygon(self.shell, [[(20, 10), (18, 8), (16, 10), (18, 12)]])
        self.assertTrue(source.is_valid)
        self.assertEqual(source.exterior.distance(source.interiors[0]), 0)
        cleaned, status, gap = separate_courtyards(source)
        self.assertEqual(status, '분리')
        self.assertTrue(cleaned.exterior.equals_exact(source.exterior, 0))
        self.assertEqual(len(cleaned.interiors), 1)
        self.assertGreaterEqual(cleaned.exterior.distance(cleaned.interiors[0]), COURTYARD_CLEARANCE_M * .99)
        self.assertAlmostEqual(gap, cleaned.exterior.distance(cleaned.interiors[0]))
        self.assertLess(cleaned.area - source.area, COURTYARD_CLEARANCE_M ** 2 * 2)

    def test_courtyards_touching_each_other_remain_two_holes(self):
        left = box(2, 2, 9, 9)
        right = box(9, 9, 15, 15)
        source = Polygon(self.shell, [left.exterior, right.exterior])
        self.assertTrue(source.is_valid)
        cleaned, status, gap = separate_courtyards(source)
        self.assertEqual(status, '분리')
        self.assertEqual(len(cleaned.interiors), 2)
        self.assertTrue(cleaned.interiors[0].equals(left.exterior))
        self.assertGreater(cleaned.interiors[0].distance(cleaned.interiors[1]), .0005)
        self.assertAlmostEqual(gap, cleaned.interiors[0].distance(cleaned.interiors[1]))

    def test_separate_courtyard_and_building_without_holes_stay_intact(self):
        for source in (Polygon(self.shell), Polygon(self.shell, [box(3, 3, 9, 9).exterior]),
                       Polygon(self.shell, [box(12, 3, 19.9999, 9).exterior])):
            with self.subTest(holes=len(source.interiors)):
                cleaned, status, gap = separate_courtyards(source)
                self.assertIs(cleaned, source)
                self.assertIsNone(status)
                self.assertIsNone(gap)

    def test_clearance_that_would_remove_a_courtyard_is_held(self):
        hole = [(20, 10), (19.9995, 9.99), (19.9995, 10.01)]
        source = Polygon(self.shell, [hole])
        cleaned, status, gap = separate_courtyards(source)
        self.assertIs(cleaned, source)
        self.assertEqual(status, '보류')
        self.assertIsNone(gap)

    def test_sharp_courtyard_point_with_excess_removal_is_held(self):
        hole = [(20, 10), (19.9998, 9), (17, 9)]
        source = Polygon(self.shell, [hole])
        cleaned, status, gap = separate_courtyards(source)
        self.assertIs(cleaned, source)
        self.assertEqual(status, '보류')
        self.assertIsNone(gap)


if __name__ == '__main__':
    unittest.main()

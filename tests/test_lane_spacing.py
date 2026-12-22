"""Regression tests for junction lane width and B2 source preservation."""
import unittest

import numpy as np
from shapely import LineString, box
from shapely.affinity import rotate
from jijeokdo.site3d import lane_spacing as ls


def feature(key,kind,xy,left=None,right=None,style='211'):
    return (dict(id=key,kind=str(kind),type=style,l_linkid=left,r_linkid=right),LineString(xy))


def approach():
    # A straight road whose paired yellow lines drift 1.8 m over 48 m.
    return [
        feature('a',515,[(0,6.5),(48,6.5)],'outer'),
        feature('b',503,[(48,3),(0,3)],'near','outer','212'),
        feature('c',501,[(0,0),(24,.9),(48,1.8)],None,'near','111'),
        feature('d',501,[(0,-.8),(48,1)],None,'opposing','111'),
        feature('e',503,[(0,-3.8),(48,-2)],'opposing','far','212'),
        feature('f',505,[(0,-7),(48,-7)],'farther'),
        feature('s',530,[(48,1),(48,-7)])]


class LaneSpacingTests(unittest.TestCase):
    def test_straighten_both_sides_and_shorten_stop(self):
        source=approach()
        corrected,rows,updates=ls.resolve(source,[])
        self.assertEqual(rows[0][-1],'중앙선·반대편 차선 정렬')
        self.assertEqual(rows[0][4:6],[1.2,3.0])
        self.assertEqual(len(source),len(corrected))
        self.assertEqual(source[2][1].coords[-1],(48.,1.8))
        lines={p['id']:g for p,g in corrected}
        for a,b,w in [('b','c',3.),('d','e',3.),('c','d',.8),('e','f',3.2)]:
            self.assertAlmostEqual(lines[a].distance(lines[b]),w,places=4)
        self.assertAlmostEqual(lines['s'].distance(lines['d']),0)
        self.assertAlmostEqual(lines['s'].length,6.2)
        self.assertNotIn('a',updates)

    def test_orientation_and_world_origin_do_not_matter(self):
        for deg in (38,141,272):
            rotated=[(p,rotate(g.reverse(),deg,origin=(100000,500000))) for p,g in approach()]
            _,rows,_=ls.resolve(rotated,[])
            self.assertEqual(rows[0][4:6],[1.2,3.0])

    def test_no_moving_medians_at_barriers_or_blocked_sites(self):
        for medians,blockers in [([LineString([(0,-.4),(48,1.4)])],[]),
                                 ([],[box(40,-4,49,-3)])]:
            _,rows,updates=ls.resolve(approach(),medians,blockers)
            self.assertNotIn('c',updates)
            self.assertNotIn('d',updates)
            self.assertTrue(all(row[-1]!='중앙선·반대편 차선 정렬' for row in rows))

    def test_opposite_boundary_missing_or_too_close(self):
        for extra in ([],[feature('f',505,[(0,-7),(48,-6.1)],'far')]):
            _,_,updates=ls.resolve(approach()[:5]+extra,[])
            self.assertNotIn('c',updates)
            self.assertNotIn('d',updates)

    def test_insufficient_evidence_preserves_center(self):
        _,rows,updates=ls.resolve(approach()[1:],[])
        self.assertNotIn('c',updates)
        self.assertTrue(rows)
        self.assertGreaterEqual(rows[0][5],ls.MIN_PITCH)

    def test_taper_keeps_wide_end_only(self):
        source=[feature('y',501,[(0,0),(80,0)],None,'x','121'),
                feature('w',503,[(0,0),(40,3.3),(80,3.3)],'x','y')]
        _,rows,updates=ls.resolve(source,[])
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0][-1],'좁은 부분 단축')
        self.assertGreaterEqual(rows[0][5],ls.MIN_PITCH+.15)
        self.assertAlmostEqual(updates['w'][0].coords[-1][0],80.)

    def test_staggered_turn_lanes_sharing_fork_tip(self):
        lines=[feature('center',501,[(0,0),(10,3.3)],None,'inner'),
               feature('outside',503,[(0,0),(24,0)],'middle','outer')]
        _,rows,updates=ls.resolve(lines,[])
        self.assertGreaterEqual(rows[0][5],ls.MIN_PITCH)
        self.assertLess(updates['outside'][0].length,17)
        self.assertGreater(updates['outside'][0].length,13)

    def test_exclude_narrow_divider_only(self):
        source=[feature('y',501,[(0,0),(10,0)],None,'road'),
                feature('w',503,[(0,1),(10,1)],'road','2')]
        corrected,rows,updates=ls.resolve(source,[])
        self.assertEqual([p['id'] for p,_ in corrected],['y'])
        self.assertEqual(updates,{'w':[]})
        self.assertIsNone(rows[0][5])

    def test_ignore_unrelated_links_continuations_and_crossing_lines(self):
        source=[feature('y',501,[(0,0),(22,0)],None,'a'),
                feature('other',503,[(0,1),(22,1)],'b','c'),
                feature('cross',506,[(12,-9),(12,9)],'a','d'),
                feature('next',503,[(22,0),(32,0)],'a','d')]
        self.assertEqual(ls.resolve(source,[])[1],[])

    def test_fallback_respects_short_anonymous_segments(self):
        for length,expected in [(4,False),(14,True)]:
            lines=[feature('y',501,[(0,0),(length,0)]),
                   feature('w',503,[(0,1),(length,1)])]
            self.assertEqual(bool(ls.resolve(lines,[])[1]),expected)

    def test_rule_respects_minimum_room(self):
        self.assertEqual(ls.fit_count(3,np.array([9.8,7.4,9.8])),2)
        self.assertEqual(ls.fit_count(2,[5.4,5.5]),2)
        self.assertEqual(ls.fit_count(2,[5.39,5.5]),1)

    def test_review_replaces_only_changed_ids(self):
        info=dict(markings=[['501',[[0,0],[5,1]]],['503',[[0,1],[3,1]]],['503',[[8,4],[9,4]]]],
                  marking_ids=['a','b','c'])
        ls.update_review(info,{'a':[LineString([(0,0),(5,0)])],'b':[]},box(-10,-10,10,10),
                         lambda x,y:[x,y,1])
        self.assertEqual(len(info['markings']),2)
        self.assertEqual(info['markings'][0][1][-1],[5,0,1])
        self.assertEqual(info['markings'][1],['503',[[8,4],[9,4]]])

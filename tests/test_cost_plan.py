import json
import unittest
from unittest.mock import patch

from shapely.geometry import Polygon, box

from jijeokdo.site3d import cost_plan


def ring(x1, y1, x2, y2, z=0):
    return [[x, y, z] for x, y in box(x1, y1, x2, y2).exterior.coords]


def triangles(x=230, y=50, z=0):
    a, b, c, d = [list(p) for p in ((x,y,z), (x+2,y,z), (x+2,y+2,z), (x,y+2,z))]
    return [[a,b,c], [a,c,d]]


def curbs(x=230, y=50, dz=.2):
    return [[[s,y,0], [s+2,y,0], [s+2,y,dz], [s,y,dz]] for s in (x,x+2)]


def sample():
    return dict(site=[ring(0,0,20,20)], siteArea=400, origin=[200000,500000,20],
                elements=['lights','street_trees','park_trees','walk','centre','crosswalk'],
                streets=dict(furniture={'lights': [[20,170,0,15,7], [300,60,0,15,7]],
                                        'trees': [[290,70,0]]},
                             mark_hd={'yellow': triangles()}, walk_rule=curbs()),
                detail={'trees': [[280,75,0]]})


class CostPlanTests(unittest.TestCase):
    def test_full_leaves_all_cost_and_inputs_intact(self):
        data = sample()
        before = json.dumps(data, sort_keys=True)
        report = cost_plan.plan(data, 'full')
        self.assertEqual(report['merges'], [])
        self.assertEqual(report['repetitions'], {'lights': [], 'street_trees': [], 'park_trees': []})
        self.assertEqual(report['summary']['beforeFaces'], report['summary']['afterFaces'])
        self.assertEqual(json.dumps(data,sort_keys=True), before)
        json.dumps(report, allow_nan=False)

    def test_balanced_plans_safe_quad_and_retains_exact_200mm_curb(self):
        data = sample()
        report = cost_plan.plan(data)
        self.assertEqual(report['repetitions'], {'lights': [1], 'street_trees': [0], 'park_trees': [0]})
        self.assertEqual(report['summary']['curbMergedPairs'], 1)
        self.assertEqual(report['summary']['savedFaces'], 40)
        walls = next(row for row in report['merges'] if row['surfaceKind']=='curb')
        self.assertEqual(walls['indices'], [0,1])
        self.assertEqual({v[2] for v in walls['polygons'][0]}, {0., .2})
        self.assertEqual(len(walls['polygons'][0]), 4)
        tops = next(row for row in report['merges'] if row['surfaceKind']=='paint')
        self.assertTrue(Polygon([p[:2] for p in tops['polygons'][0]]).equals(box(230,50,232,52)))
        self.assertEqual(report['summary']['beforeFaces'], sum(tile['beforeFaces'] for tile in report['tiles']))
        self.assertEqual(report['summary']['afterFaces'], sum(band['afterFaces'] for band in report['distanceBands']))

    def test_multiple_sites_and_hole_distances_keep_near_detailed_objects(self):
        data = sample()
        data.update(site=[ring(0,0,500,500), ring(20,20,480,480), ring(700,0,720,20)], siteArea=38800)
        data['streets']['furniture']['lights'] = [[250,250,0,0,7], [722,0,0,0,7], [700,10,0,0,7]]
        report = cost_plan.plan(data)
        self.assertEqual(report['repetitions']['lights'], [0])
        lights = [placement for placement in report['placements'] if placement['kind']=='lights']
        self.assertEqual([r['distance'] for r in lights], [230, 2, 0])

    def test_protected_crossings_manual_corrections_and_support_ranges(self):
        data = sample()
        street = data['streets']
        street['bars_xy'] = {'c': [ring(296,58,302,62)]}
        street['references'] = {'manual': {'edit': {'hide': True}, 'rings': [ring(226,48,234,53)]}}
        street['furniture']['trees'].append([231,50,0])
        street['supported_outputs'] = [dict(role='walk_hd', support='deck:s', start=0, count=2)]
        street['walk_hd'] = triangles(250,65)
        report = cost_plan.plan(data)
        self.assertEqual(report['repetitions']['lights'], [])
        self.assertEqual(report['merges'], [])
        self.assertIn('횡단보도·양끝 접속', report['summary']['protectionReasons'])
        self.assertIn('사용자 보정·잠금', report['summary']['protectionReasons'])

    def test_non_planar_partial_overlap_duplicate_seam_and_tile_boundary_are_held(self):
        for faces in (triangles(), triangles(x=199.5), triangles() + triangles()[:1]):
            data = sample()
            if faces[0][0][0] == 230 and len(faces)==2:
                faces[1][2][2] += .001
            data['streets']['mark_hd']['yellow'] = faces
            self.assertFalse(any(row['surfaceKind']=='paint' for row in cost_plan.plan(data)['merges']))

    def test_original_top_partition_chunks_are_preserved(self):
        data = sample()
        data['streets']['walk_hd'] = [triangles(270)[0], curbs(245)[0], *triangles(250)]
        with patch.object(cost_plan,'CHUNK',2):
            report = cost_plan.plan(data)
        self.assertFalse(any(row['path']==['streets','walk_hd'] for row in report['merges']))

    def test_unsupported_missing_protection_and_disabled_elements(self):
        data = sample()
        data['elements'] = ['walk']
        self.assertFalse(any(cost_plan.plan(data)['repetitions'].values()))
        self.assertFalse(any(row['surfaceKind']=='paint' for row in cost_plan.plan(data)['merges']))
        data['site'] = []
        report = cost_plan.plan(data)
        self.assertTrue(report['warnings'])
        self.assertEqual(report['summary']['savedFaces'],0)

    def test_enabled_building_skirts_are_fixed_faces_in_the_estimated_budget(self):
        data = sample()
        data['buildings'] = [dict(loops=[ring(5,5,7,7)[:-1]], base=2., foot=0., height=5.)]
        before = cost_plan.plan(data)
        data['elements'].append('skirts')
        after = cost_plan.plan(data)
        self.assertEqual(after['summary']['beforeFaces']-before['summary']['beforeFaces'], 4)
        self.assertEqual(after['summary']['savedFaces'], before['summary']['savedFaces'])
        self.assertEqual(after['summary']['byKind']['building_skirts']['protectedFaces'], 4)


if __name__ == '__main__':
    unittest.main()

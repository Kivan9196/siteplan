import copy
import json
import unittest
from unittest.mock import patch

from jijeokdo.site3d.auto_rules import DUPLICATE_PAINT, fingerprint, plan


BASE = [[0, 0, .012], [1, 0, .012], [0, 1, .012]]
CYCLED = BASE[1:] + BASE[:1]


def paint(faces=None, color='yellow', role='mark_hd'):
    faces = [BASE, CYCLED] if faces is None else faces
    return dict(origin=[200000, 500000, 20], elements=['centre', 'crosswalk'],
                streets={role: {color: copy.deepcopy(faces)}, 'references': {}, 'bars_xy': {},
                         'crossing_audit': [], 'supported_outputs': []})


class AutoRulesTests(unittest.TestCase):
    def plan(self, model, locks=None):
        return plan(model, locks=locks, enabled_rules=[DUPLICATE_PAINT])

    def test_default_only_proposes_and_selected_removal_reverses_exactly(self):
        source = paint([BASE, CYCLED, BASE])
        before = fingerprint(source)
        draft = plan(source)
        self.assertEqual(draft['changes'], [])
        self.assertEqual([row['status'] for row in draft['proposals']], ['eligible', 'eligible'])

        result = self.plan(source)
        self.assertEqual(fingerprint(source), before)
        self.assertEqual([row['path'][-1] for row in result['changes']], [2, 1])
        self.assertEqual(result['validation']['sections'][0]['uniqueBefore'], 1)
        self.assertEqual(result['validation']['sections'][0]['uniqueAfter'], 1)
        self.assertEqual(result['validation']['newHardConflicts'], 0)
        copied = copy.deepcopy(source)
        bucket = copied['streets']['mark_hd']['yellow']
        for change in result['changes']:
            position = change['path'][-1]
            self.assertEqual(fingerprint(bucket[position]), change['sourceFingerprint'])
            self.assertEqual(change['evidence']['beforeRings'], change['evidence']['afterRings'])
            bucket.pop(position)
        self.assertEqual(bucket, [BASE])
        self.assertEqual(self.plan(copied)['changes'], [])
        for change in reversed(result['changes']):
            bucket.insert(change['path'][-1], change['before'])
        self.assertEqual(fingerprint(copied), before)
        json.dumps(result, allow_nan=False)

    def test_other_materials_roles_z_and_winding_do_not_merge(self):
        for opposing in (list(reversed(BASE)), [[x, y, z+.001] for x, y, z in BASE]):
            with self.subTest(face=opposing):
                report = self.plan(paint([BASE, CYCLED, opposing]))
                self.assertEqual(report['changes'], [])
                self.assertTrue(all(row['status']=='held' and '면 방향' in row['reason'] for row in report['proposals']))
        source = paint([BASE])
        source['streets']['mark_hd']['white'] = [CYCLED]
        source['streets']['mark_rule'] = {'yellow': [CYCLED]}
        self.assertEqual(self.plan(source)['changes'], [])

    def test_slots_are_not_shifted_even_when_a_duplicate_itself_is_ground(self):
        third = [[x+3, y, z] for x, y, z in BASE]
        source = paint([BASE, CYCLED, third])
        source['streets']['supported_outputs'] = [dict(role='mark_hd', color='yellow', support='deck-1', start=2, count=1)]
        before = fingerprint(source)
        result = self.plan(source)
        self.assertEqual(result['changes'], [])
        self.assertIn('슬롯', result['proposals'][0]['reason'])
        self.assertEqual(fingerprint(source), before)

    def test_white_derived_geometry_protects_crossings_and_missing_references(self):
        source = paint(color='white')
        row = ['sample', 200000, 500000, '', '', 1, '생성']
        source['streets']['crossing_audit'] = [row]
        self.assertEqual(self.plan(source)['changes'], [])
        source['streets']['bars_xy'] = {'sample': [[[-1,-1], [2,-1], [2,2], [-1,2]]]}
        result = self.plan(source)
        self.assertEqual(result['changes'], [])
        self.assertIn('횡단보도', result['proposals'][0]['reason'])
        source['streets']['bars_xy'] = {'sample': [[[4,4], [5,4], [5,5], [4,5]]]}
        self.assertEqual(len(self.plan(source)['changes']), 1)

    def test_manual_original_and_moved_locations_and_unknown_locks_are_preserved(self):
        source = paint()
        manual = dict(hash='source-hash', dx=-4., dy=-4., angle=0., hide=False)
        source['streets']['references'] = {'cross': dict(hash='different-source-hash',
            rings=[[[4,4], [5,4], [5,5], [4,5]]])}
        result = self.plan(source, {'cross': manual})
        self.assertEqual(result['changes'], [])
        self.assertIn('cross', result['proposals'][0]['reason'])
        self.assertEqual(self.plan(source, {'unmapped': manual})['changes'], [])
        self.assertEqual(len(self.plan(source)['changes']), 1)
        source['streets']['references']['cross']['edit'] = manual
        self.assertEqual(self.plan(source)['changes'], [])

    def test_locked_occurrence_keeps_the_entire_exact_cluster(self):
        source = paint([BASE, CYCLED, BASE])
        lock = self.plan(source)['changes'][0]['id']
        result = self.plan(source, {lock})
        self.assertEqual(result['changes'], [])
        self.assertEqual(result['counts']['held'], 2)

    def test_renderer_batch_and_disabled_marking_are_respected(self):
        with patch('jijeokdo.site3d.auto_rules.MESH_BATCH', 2):
            result = self.plan(paint([BASE, CYCLED, BASE]))
        self.assertEqual(result['changes'], [])
        self.assertIn('편집 묶음', result['proposals'][0]['reason'])
        disabled = paint()
        disabled['elements'] = ['walk']
        self.assertEqual(self.plan(disabled)['changes'], [])
        disabled = paint(role='mark_rule')
        disabled['elements'] = ['lane_lines', 'crosswalk']
        self.assertEqual(self.plan(disabled)['changes'], [])

    def test_partial_xy_overlap_is_not_an_exact_duplicate(self):
        shifted = [[x+.001,y,z] for x,y,z in BASE]
        source = paint([BASE, shifted])
        result = self.plan(source)
        self.assertEqual(result['changes'], [])
        self.assertEqual(result['counts']['eligible'], 0)


if __name__ == '__main__':
    unittest.main()

import csv
import io
import unittest
from unittest.mock import patch

from jijeokdo.site3d import diagnostics


class MobilityReportTests(unittest.TestCase):
    origin = [200000, 500000, 20]

    def compare(self, crossings, pedestrian, drive, sources=(), corrections=(), selected=('walk', 'crosswalk')):
        model = {'origin': self.origin}
        walking = {'rows': pedestrian, 'links': [], 'warnings': []}
        driving = {'rows': drive, 'laneRows': [], 'paintRows': [], 'warnings': []}
        with (
            patch('jijeokdo.site3d.pedestrian.analyze', return_value=walking) as walk_check,
            patch('jijeokdo.site3d.drive_review.analyze', return_value=driving) as drive_check,
        ):
            result = diagnostics._mobility_review(model, {'rows': crossings}, sources, corrections,
                                                  list(selected), [], [])
        self.assertIs(walk_check.call_args.kwargs['reviewer'], drive_check.call_args.kwargs['reviewer'])
        self.assertEqual(drive_check.call_args.args[0]['mobilityCorrections'], corrections)
        self.assertEqual(model, {'origin': self.origin})
        return result

    @staticmethod
    def crossing(ident, level):
        return dict(id=ident, x=1, y=2, level=level, reason='기존 근거')

    def test_source_only_evidence_and_unconfirmed_ends_are_separate(self):
        report = self.compare(
            [self.crossing('S', 3), self.crossing('P', 3), self.crossing('H', 2)],
            [{'id': ident, 'status': status} for ident,status in [('S','candidate'),('P','review'),('H','unknown')]],
            [{'id': ident, 'sources': ['형상 ID 미확인'], 'reviewRequired': False,
              'original': {'metrics': {'offRoadArea': 0, 'heightKnown': True}}} for ident in 'SPH'])
        self.assertEqual([row['added'] for row in report['rows']], [False, True, False])
        self.assertEqual([row['pending'] for row in report['rows']], [False, False, True])
        self.assertEqual(report['summary']['additional'], 1)
        self.assertEqual(report['summary']['auditReview'], 1)
        self.assertEqual(report['summary']['remainingInspected'], 2)

    def test_candidate_end_values_and_excluded_manual_record_in_csv(self):
        original = {'metrics': {'centerGaps': [3.55, 1.25]}}
        candidate = {'metrics': {'centerGaps': [3.15, 1.25]}, 'status': 'held'}
        mobility = self.compare(
            [self.crossing('C', 2)], [], [{'id':'C', 'original': original, 'candidate': candidate}],
            [{'id':'=Hidden', 'east':200009, 'north':500008, 'decision':'사용자 제외'}],
            [{'id':'=Hidden', 'values': {'hide': True}}])
        rows = list(csv.DictReader(io.StringIO(diagnostics._mobility_csv({'origin':self.origin, 'mobility':mobility}))))
        a = next(row for row in rows if row['비교 지표']=='중앙 측선 거리' and row['끝']=='A')
        hold = next(row for row in rows if row['원본 ID']=="'=Hidden")
        self.assertEqual([a['저장 원본'], a['검토 후보']], ['3.55','3.15'])
        self.assertEqual([hold['E5186(m)'],hold['수동 보정']], ['200009','기록 있음'])
        self.assertEqual(mobility['summary']['omitted'], 1)

    def test_missing_geometry_does_not_claim_normal_zero(self):
        report = self.compare([], [], [])
        self.assertIn('정상 0건 여부 미확인', report['sourceState'])
        report = self.compare([], [], [], selected=['walk'])
        self.assertIn('옵션 꺼짐', report['sourceState'])

import copy
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, patch

from jijeokdo.site3d import field_audit


def loop(x, y, size=10):
    return [[x,y],[x+size,y],[x+size,y+size],[x,y+size]]


def models():
    a = dict(origin=[200000,500000,12],radius=225,buildings=[
        dict(id='stable', loops=[loop(0,0)], height=10),
        dict(id='shifted', loops=[loop(25,25)], height=8),
        dict(id='cut', loops=[loop(180,4)], height=10, clipped=True),
    ], streets={'bars_xy':{'cross':[loop(40,40,2)]}},
       hydro={'surfaces':[dict(status='accepted',loops=[loop(55,0,25)])]})
    b = copy.deepcopy(a)
    b['radius'] = 325
    b['buildings'][1]['loops'] = [loop(25.08,25)]
    b['buildings'].append(dict(id='outer',loops=[loop(215,5)],height=7))
    return a,b


class FieldAuditTests(unittest.TestCase):
    def test_roster_is_fixed_and_balanced_with_representatives_first(self):
        rows = field_audit._roster()
        self.assertEqual(len(rows),30)
        self.assertEqual(len({r['id'] for r in rows}),30)
        self.assertEqual(len({(r['lon'],r['lat']) for r in rows}),30)
        self.assertEqual(set(Counter(r['kind'] for r in rows).values()),{5})
        self.assertEqual(len({r['kind'] for r in rows[:6]}),6)
        self.assertTrue(all(r['state']=='pending' and r['fieldStatus']=='unverified' for r in rows))

    def test_radius_compare_tracks_core_features_and_plan_drift(self):
        a,b = models()
        comparison = field_audit.compare_radius(a,b)
        self.assertEqual(comparison['coreRadiusM'],185)
        self.assertEqual(comparison['buildings']['common'],2)
        self.assertEqual(comparison['buildings']['afterOnly'],[])
        self.assertEqual([row['id'] for row in comparison['buildings']['changed']],['shifted'])
        self.assertEqual(comparison['crossings']['common'],1)
        self.assertEqual(comparison['water']['symmetricDifferenceArea'],0)

    def test_radius_compare_rejects_a_shifted_project_origin(self):
        a,b = models()
        b['origin'][0] += 1
        with self.assertRaisesRegex(ValueError,'EPSG:5186'):
            field_audit.compare_radius(a,b)

    def test_source_evidence_distinguishes_empty_and_failed_without_copying_errors(self):
        rows = []
        empty = field_audit._instrument(lambda layer: iter([]), rows, lambda layer: layer)
        self.assertEqual(empty('example-empty'),[])
        def fail(layer):
            raise RuntimeError('internal upstream address')
        broken = field_audit._instrument(fail, rows, lambda layer: layer)
        with self.assertRaises(RuntimeError):
            broken('example-fail')
        self.assertEqual([(r['state'],r['count']) for r in rows],[('empty',0),('failed',None)])
        self.assertNotIn('internal upstream address',str(rows))

    def test_report_separates_generated_failed_running_and_pending(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            rows = field_audit._roster()
            for row,state in zip(rows,('generated','failed','running')):
                row['state'] = state
            report = dict(samples=rows)
            field_audit._update_report(directory/'index.json',report,2.0)
            self.assertEqual(report['summary'],dict(planned=30,started=3,generated=1,failed=1,pending=27,deferred=0,
                                                   running=1,sketchupVerified=0))
            self.assertEqual([p.name for p in directory.iterdir()],['index.json'])

    def test_upstream_notice_does_not_follow_redirects_or_include_auth_values(self):
        response = Mock(status_code=302, headers={'Location':'https://www.vworld.kr/notice/serviceNotice.html'})
        response.json.side_effect = AssertionError('a redirect has no data payload')
        with patch('requests.get',return_value=response) as request:
            record = field_audit._probe_upstream({'VWORLD_API_KEY':'not-a-real-key'})
        self.assertTrue(record['held'])
        self.assertEqual(record['httpStatus'],302)
        self.assertFalse(request.call_args.kwargs['allow_redirects'])
        self.assertNotIn('not-a-real-key',str(record))

    def test_four_distinct_vworld_failures_probe_once_and_defer_without_starting_a_worker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            failed = [dict(source=layer,state='failed') for layer in
                      ('LP_PA_CBND_BUBUN','LT_C_BLDGINFO','lt_c_a3drivewaysection','lt_l_toisdepcntah')]
            previous = dict(id='urban-01',state='generated',finished='2026-01-01T10:00:00+00:00',queries=failed)
            field_audit._write(root/field_audit.REPORT, dict(samples=[previous]))
            notice = dict(held=True,httpStatus=302,reason='서비스 공지 페이지 리디렉션',observed='2026-01-01T10:00:01+00:00')
            with (patch.object(field_audit,'_probe_upstream',return_value=notice) as probe,
                  patch.object(field_audit.subprocess,'run') as worker):
                for name in ('test-a','test-b'):
                    folder = root/name
                    folder.mkdir()
                    row = {'id':name}
                    field_audit._execute_sample(row,folder,{},180,root)
                    self.assertEqual(row['state'],'deferred')
                    self.assertEqual(row['queries'],[])
                    self.assertTrue((folder/'field_result.json').is_file())
                probe.assert_called_once_with({})
                worker.assert_not_called()
            self.assertEqual(field_audit._upstream_notice(root)['previousSample'],'urban-01')

    def test_repeated_layer_failures_and_recent_recovery_do_not_repeat_probe(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            previous = dict(id='urban-01',state='failed',finished='2026-01-01T10:00:00+00:00',
                            queries=[dict(source='LT_C_BLDGINFO',state='failed')]*4 +
                                    [dict(source='ESA WorldCover 2021',state='failed')])
            field_audit._write(root/field_audit.REPORT, dict(samples=[previous]))
            with patch.object(field_audit,'_probe_upstream') as probe:
                self.assertEqual(field_audit._execution_notice(root,{}),{})
                previous['queries'] = [dict(source=f'LT_{i}',state='failed') for i in range(4)]
                field_audit._write(root/field_audit.REPORT, dict(samples=[previous]))
                field_audit._write(root/field_audit.UPSTREAM_NOTICE, dict(held=False,observed='2026-01-01T10:00:01+00:00'))
                self.assertFalse(field_audit._execution_notice(root,{})['held'])
                probe.assert_not_called()


if __name__ == '__main__':
    unittest.main()

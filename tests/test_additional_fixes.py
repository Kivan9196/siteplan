"""Additional review regressions; real files in temporary folders, no user data."""
import contextlib
import datetime
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ezdxf
from shapely.geometry import box, mapping
from jijeokdo import app, draw, vworld
from jijeokdo import __main__ as cli


class WorkSelectionTests(unittest.TestCase):
    def test_latest_file_selected_even_without_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td) / 'sample'
            sd.mkdir()
            dxf = sd / cli.SITE_FILE
            dwg = dxf.with_suffix('.dwg')
            for boundary in (False, True):
                doc = ezdxf.new()
                if boundary:
                    doc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10)],
                                                  close=True, dxfattribs={'layer': 'site'})
                doc.saveas(dxf)
                dwg.write_bytes(b'previous DWG')
                for dxf_time, dwg_time, want_dxf in ((2000, 1000, True), (1000, 2000, False),
                                                     (2000, 2000, True)):
                    with self.subTest(boundary=boundary, times=(dxf_time, dwg_time)):
                        os.utime(dxf, (dxf_time, dxf_time))
                        os.utime(dwg, (dwg_time, dwg_time))
                        with patch.object(draw, 'to_dxf', return_value='converted.dxf') as convert:
                            selected = cli._work_file(td, 'sample')
                        self.assertEqual(selected, str(dxf) if want_dxf else 'converted.dxf')
                        self.assertEqual(convert.called, not want_dxf)
            dxf.unlink()
            with patch.object(draw, 'to_dxf', return_value='converted.dxf'):
                self.assertEqual(cli._work_file(td, 'sample'), 'converted.dxf')
            dwg.unlink()
            ezdxf.new().saveas(dxf)
            self.assertEqual(cli._work_file(td, 'sample'), str(dxf))

    def test_reset_preserves_previous_dwg_and_selects_new_empty_dxf(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / cli.SITE_FILE
            dwg = out.with_suffix('.dwg')
            previous = b'old DWG boundary data'
            dwg.write_bytes(previous)
            # Even a future modification timestamp must not resurrect the reset DWG.
            os.utime(dwg, (4000000000, 4000000000))
            fixed = datetime.datetime(2026, 10, 14, 12, 0, 0)
            collision = out.with_name(out.stem + '_새로만들기전_20261014_120000.dwg')
            collision.write_bytes(b'existing backup')
            stats = {'필지': 0, '도로덩어리': 0, '구멍': 0, '지역지구': 0}
            with patch.object(cli, '_draw_workbook', return_value=(ezdxf.new(), stats, [])), \
                    patch.object(cli.datetime, 'datetime') as dt, contextlib.redirect_stdout(io.StringIO()):
                dt.now.return_value = fixed
                cli.main(['prepare', '--center5186', '100,100', '--out', str(out)])
            self.assertFalse(dwg.exists())
            self.assertEqual(collision.read_bytes(), b'existing backup')
            backup = collision.with_name(collision.stem + '_2.dwg')
            self.assertEqual(backup.read_bytes(), previous)
            self.assertFalse(draw.read_sites(ezdxf.readfile(out)))
            self.assertEqual(cli._work_file(td, ''), str(out))

    def test_failed_reset_keeps_previous_dwg(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / cli.SITE_FILE
            dwg = out.with_suffix('.dwg')
            dwg.write_bytes(b'old DWG')
            doc = Mock()
            doc.saveas.side_effect = OSError('disk failure')
            with patch.object(cli, '_draw_workbook', return_value=(doc, {}, [])):
                with self.assertRaises(OSError):
                    cli.main(['prepare', '--center5186', '100,100', '--out', str(out)])
            self.assertEqual(dwg.read_bytes(), b'old DWG')
            self.assertEqual(list(Path(td).glob('*새로만들기전*')), [])

    def test_cad_open_only_compares_existing_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            view = SimpleNamespace(pick=SimpleNamespace(get=lambda: 'sample'))
            dxf = root / cli.SITE_FILE
            dwg = dxf.with_suffix('.dwg')
            cases = ((True, False, 2000, 1000, dxf), (False, True, 1000, 2000, dwg),
                     (True, True, 2000, 1000, dxf), (True, True, 1000, 2000, dwg),
                     (True, True, 2000, 2000, dxf), (False, False, 0, 0, None))
            for have_dxf, have_dwg, dt, wt, expected in cases:
                for path, exists, mtime in ((dxf, have_dxf, dt), (dwg, have_dwg, wt)):
                    if exists:
                        path.write_bytes(b'fixture')
                        os.utime(path, (mtime, mtime))
                    elif path.exists():
                        path.unlink()
                with self.subTest(case=(have_dxf, have_dwg, dt, wt)), \
                        patch.object(app, 'site_dir', return_value=td), \
                        patch('jijeokdo.cad_versions.open_file') as launch, \
                        patch.object(app.messagebox, 'showwarning') as warn:
                    app.App.open_work(view)
                    if expected:
                        launch.assert_called_once_with(str(expected))
                        warn.assert_not_called()
                    else:
                        launch.assert_not_called()
                        warn.assert_called_once()


class JobOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('jijeokdo.disclosure.authorize',return_value=True))

    def view(self):
        view = SimpleNamespace(pick=Mock(), runner=SimpleNamespace(busy=False, stopped=False,
                                start=Mock(return_value=True)), job_pick=None, _job_active=False,
                                new_pick=None, pending=None, text=Mock(), busy=Mock(),
                                show_rec=Mock(), show_sb=Mock(), refresh=Mock())
        view.pick.get.return_value = 'A'
        for method in ('_can_run', 'run', 'log'):
            setattr(view, method, MethodType(getattr(app.App, method), view))
        return view

    def test_rejected_request_never_redirects_running_job_results(self):
        for process_running in (True, False):
            with self.subTest(process_running=process_running), tempfile.TemporaryDirectory() as td, \
                    patch.dict(os.environ, {'JIJEOK_WORK': td}), \
                    patch.object(app.messagebox, 'showinfo'):
                view = self.view()
                app.App.do_recommend(view)
                view.runner.busy = process_running
                view.pick.get.return_value = 'B'
                app.App.do_recommend(view)
                view.log('추천 주변 범위: 600 m (A3 1/1000)')
                view.log('토지이용계획 API: 대표필지 A address · 1개 항목')
                memo = app.load_memo()
                self.assertEqual(view.job_pick, 'A')
                self.assertEqual(memo['A']['rec']['m'], 600)
                self.assertEqual(memo['A']['addr'], 'A address')
                self.assertNotIn('B', memo)
                self.assertEqual(view.runner.start.call_count, 1)
                app.App.done(view, 0)
                self.assertIsNone(view.job_pick)
                self.assertFalse(view._job_active)
                view.runner.busy = False
                app.App.do_recommend(view)
                view.log('추천 주변 범위: 900 m (A3 1/2000)')
                self.assertEqual(app.load_memo()['B']['rec']['m'], 900)
                self.assertEqual(app.load_memo()['A']['rec']['m'], 600)

    def test_busy_prepare_extend_build_do_not_modify_pending_state(self):
        view = self.view()
        view._job_active = True
        view.job_pick = 'A'
        view.pending = ('A', 600)
        view.new_pick = 'A'
        with patch.object(app.messagebox, 'showinfo'), patch.object(app, 'save_memo') as memo:
            for method in ('do_prepare', 'do_extend', 'do_build'):
                getattr(app.App, method)(view)
            memo.assert_not_called()
        self.assertEqual(view.pending, ('A', 600))
        self.assertEqual(view.new_pick, 'A')
        self.assertEqual(view.job_pick, 'A')

    def test_sites_assigns_its_own_work_and_doctor_clears_target(self):
        view = self.view()
        view.job_pick = 'previous'
        app.App.do_sites(view)
        self.assertEqual(view.job_pick, 'A')
        app.App.done(view, 0)
        app.App.do_doctor(view)
        self.assertIsNone(view.job_pick)

    def test_start_failure_releases_job_state(self):
        for failure in (False, OSError('cannot start')):
            view = self.view()
            with self.subTest(failure=str(failure)):
                if failure is False:
                    view.runner.start.return_value = False
                    self.assertFalse(view.run(['recommend'], 'test', job_pick='A'))
                else:
                    view.runner.start.side_effect = failure
                    with self.assertRaises(OSError):
                        view.run(['recommend'], 'test', job_pick='A')
                self.assertFalse(view._job_active)
                self.assertIsNone(view.job_pick)


class RegulationApiTests(unittest.TestCase):
    def response(self, status, features=()):
        return {'response': {'status': status, 'error': {'text': 'mock error'},
                            'result': {'featureCollection': {'features': list(features)}}}}

    def fetch(self, responses):
        def reply(*args, **kw):
            return io.BytesIO(json.dumps(next(responses)).encode())
        return patch.object(vworld.urllib.request, 'urlopen', side_effect=reply)

    def test_api_error_reported_as_failed_layers(self):
        with patch.object(vworld, '_key', return_value='dummy'), \
                self.fetch(iter([self.response('ERROR')] * len(vworld.REG_LAYERS))):
            result, failed = vworld.fetch_regulations(box(0, 0, 10, 10))
        self.assertEqual(result, {})
        self.assertEqual(failed, [layer for _, layer, _ in vworld.REG_LAYERS])

    def test_normal_empty_and_not_found_are_not_failures(self):
        for status in ('OK', 'NOT_FOUND'):
            with self.subTest(status=status), patch.object(vworld, '_key', return_value='dummy'), \
                    self.fetch(iter([self.response(status)] * len(vworld.REG_LAYERS))):
                self.assertEqual(vworld.fetch_regulations(box(0, 0, 10, 10)), ({}, []))

    def test_partial_failure_keeps_successful_regulations(self):
        feature = {'geometry': mapping(box(0, 0, 10, 10)), 'properties': {'uname': 'sample zone'}}
        responses = [self.response('OK', [feature]), self.response('ERROR')]
        responses += [self.response('NOT_FOUND')] * (len(vworld.REG_LAYERS) - 2)
        with patch.object(vworld, '_key', return_value='dummy'), self.fetch(iter(responses)):
            result, failed = vworld.fetch_regulations(box(0, 0, 10, 10))
        self.assertEqual(result[vworld.REG_LAYERS[0][0]], {'sample zone': 100})
        self.assertEqual(failed, [vworld.REG_LAYERS[1][1]])

    def test_transport_error_and_malformed_status_are_failures(self):
        with patch.object(vworld, '_key', return_value='dummy'), \
                patch.object(vworld.urllib.request, 'urlopen', side_effect=OSError('offline')):
            self.assertEqual(len(vworld.fetch_regulations(box(0, 0, 10, 10))[1]), len(vworld.REG_LAYERS))
        with patch.object(vworld, '_key', return_value='dummy'), self.fetch(iter([{}])):
            with self.assertRaises(vworld.VWorldError):
                vworld._fetch_raw('layer', (0, 0, 10, 10), None, 'uname')


if __name__ == '__main__':
    unittest.main(verbosity=2)

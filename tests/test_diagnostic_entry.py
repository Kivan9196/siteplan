"""Desktop and command-line entry points for the existing model report."""
import contextlib
import datetime
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from shapely import box

from jijeokdo import app, __main__ as cli
from jijeokdo.site3d import diagnostics, run


class DiagnosticEntry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_cli_routes_output_and_can_skip_browser(self):
        folder = self.root / '원본 모델'
        output = self.root / '진단 결과'
        report = output / '도시진단.html'
        with mock.patch.object(diagnostics, 'generate', return_value=report) as generate, \
                mock.patch.object(cli.webbrowser, 'open', return_value=True) as launch, \
                contextlib.redirect_stdout(io.StringIO()) as messages:
            cli.main(['diagnose', '--folder', str(folder), '--output-root', str(output), '--no-view'])
            generate.assert_called_once_with(folder, output)
            launch.assert_not_called()
            self.assertIn(str(report), messages.getvalue())
            cli.main(['diagnose', '--folder', str(folder)])
            generate.assert_called_with(folder, None)
            launch.assert_called_once_with(report.as_uri())
            cli.main(['diagnose', '--folder', str(folder), '--reuse', '--no-view'])
            generate.assert_called_with(folder, None, reuse=True)
            launch.assert_called_once()

    def test_cli_reports_invalid_result_without_opening_browser(self):
        with mock.patch.object(diagnostics, 'generate', side_effect=ValueError('model.json 오류')), \
                mock.patch.object(cli.webbrowser, 'open') as launch:
            with self.assertRaisesRegex(SystemExit, '도시 진단 오류 · model.json 오류'):
                cli.main(['diagnose', '--folder', str(self.root)])
            launch.assert_not_called()

    def test_desktop_uses_latest_completed_model_for_selected_work(self):
        base = self.root / '대지모델링'
        folders = [base / f'20261218_13000{i}_000000' for i in range(3)]
        for folder in folders:
            folder.mkdir(parents=True)
            (folder / 'model.json').touch()
            (folder / '대지모델.skp').touch()
        for folder in folders[:2]:
            (folder / '완료.txt').touch()
        view = SimpleNamespace(pick=mock.Mock(get=lambda: '현장'), _can_run=lambda: True, run=mock.Mock())
        with mock.patch.object(app, 'works', return_value=['현장']), \
                mock.patch.object(app, 'site_dir', return_value=self.root), \
                mock.patch.object(app.messagebox, 'showwarning') as warning, \
                mock.patch.object(app.messagebox, 'showinfo') as info:
            app.App.do_diagnose(view)
            args = view.run.call_args.args[0]
            self.assertEqual(args, ['diagnose', '--folder', str(folders[1]), '--reuse'])
            view.run.reset_mock()
            (folders[1] / 'model.json').unlink()
            app.App.do_diagnose(view)
            view.run.assert_not_called()
            self.assertIn('model.json', warning.call_args.args[1])
            warning.reset_mock()
            for folder in folders[:2]:
                (folder / '완료.txt').unlink()
            app.App.do_diagnose(view)
            info.assert_called_once()
            warning.assert_not_called()

    def test_model_diagnoses_after_completion_and_leaves_reopen_alone(self):
        program = self.root / 'SketchUp' / 'SketchUp 2026' / 'SketchUp'
        templates = program / 'resources' / 'en-US' / 'Templates'
        templates.mkdir(parents=True)
        (program / 'SketchUp.exe').touch()
        (templates / 'Temp01b - Simple.skp').touch()
        project = self.root / '현장'
        stamp = datetime.datetime(2026, 12, 18, 15, 10)
        folder = project / '대지모델링' / stamp.strftime('%Y%m%d_%H%M%S_%f')
        data = dict(source='시험 지형', origin=[0, 0, 0], regional=False, spots=[], contours=[], buildings=[],
                    nodes=[[0,0,0,0,0],[1,0,0,1,0],[0,1,0,0,1]],triangles=[[0,1,2]],
                    omitted=[], detail=dict(profiles=[], exits=[], trees=[]), flat=True)
        args = SimpleNamespace(reopen=False, radius=100, margin=80, pick='현장', flat=True, no_view=True)

        def build(*_):
            (folder / 'model.json').write_text('{}', encoding='utf-8')
            return data

        def sketchup(_, **_options):
            (folder / '대지모델.skp').write_bytes(b'example model')
            for stage in ('built', 'reopened'):
                (folder / f'{stage}.pass').touch()
                (folder / f'{stage}.json').write_text('{"triangles": 3, "solid": 0, "version": "2026"}', encoding='utf-8')

        def fail_after_completion(source):
            self.assertEqual(source, folder)
            self.assertTrue((source / '완료.txt').is_file())
            self.assertEqual((source / '대지모델.skp').read_bytes(), b'example model')
            raise OSError('진단 저장 오류 시험')

        with mock.patch.dict(os.environ, {'SITEPLAN_SKETCHUP': ''}), \
                mock.patch('jijeokdo.installed.candidates', return_value=[program/'SketchUp.exe']), \
                mock.patch('jijeokdo.installed.version', return_value=(26,0,0,0)), \
                mock.patch.object(sys, 'path', sys.path.copy()), \
                mock.patch.dict(sys.modules, {'build': SimpleNamespace(build=build)}), \
                mock.patch.object(run.datetime, 'datetime', mock.Mock(now=lambda: stamp)), \
                mock.patch.object(run.subprocess, 'Popen', side_effect=sketchup) as launch, \
                mock.patch('jijeokdo.site3d.export_cad.export'), \
                mock.patch.object(diagnostics, 'generate', side_effect=fail_after_completion) as generate, \
                contextlib.redirect_stdout(io.StringIO()) as messages:
            run.execute(args, project, [box(-1, -1, 1, 1)], {'org': [0, 0]})
            generate.assert_called_once_with(folder)
            self.assertIn('경고 · 도시 진단 생성 실패', messages.getvalue())
            self.assertIn('SKP 저장 위치', messages.getvalue())
            args.reopen = True
            run.execute(args, project)
            generate.assert_called_once_with(folder)
            self.assertEqual(launch.call_count, 2)


if __name__ == '__main__':
    unittest.main()

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from jijeokdo.site3d import auto_history, auto_verify, corrections, portable, run


class FastViewEntry(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.folder = self.project/'대지모델링'/'20261218_120000_000000'
        self.folder.mkdir(parents=True)
        self.model = self.folder/'대지모델.skp'
        self.model.write_bytes(b'original-model')
        (self.folder/'완료.txt').touch()
        self.spec = dict(center=[200000,500000], bounds=[199900,499900,200100,500100],
                         radius=None, fastView=False, name='test')
        self.input = self.folder/'input.json'
        self.input.write_text(json.dumps(self.spec),encoding='utf-8')
        self.exe = Path('SketchUp.exe')
        self.template = Path('template.skp')

    def reopen(self, **overrides):
        values = dict(reopen=True, margin=300, no_view=False, plain=True)
        args = SimpleNamespace(**{**values, **overrides})
        with patch.dict(os.environ,{},clear=False), patch.object(run,'_application',return_value=(self.exe,self.template)):
            run.execute(args,self.project)

    def test_reopen_inherits_saved_setting_and_allows_an_explicit_override(self):
        original = self.input.read_bytes()
        with patch.object(run,'_open_live') as open_live:
            self.reopen()
            open_live.assert_called_once_with(self.exe,self.folder,self.model,self.spec,False,plain=True)
            open_live.reset_mock()
            self.reopen(no_fast_view=False)
            open_live.assert_called_once_with(self.exe,self.folder,self.model,self.spec,True,plain=True)
        self.assertEqual(self.input.read_bytes(),original)
        self.assertEqual(self.model.read_bytes(),b'original-model')

    def test_recent_skp_needs_explicit_live_imagery(self):
        with patch.object(run,'_open_live') as opened:
            self.reopen(plain=False)
            self.assertTrue(opened.call_args.kwargs['plain'])
            self.reopen(plain=False,live_photo=True)
            self.assertFalse(opened.call_args.kwargs['plain'])
            self.reopen(plain=True,live_photo=True)
            self.assertTrue(opened.call_args.kwargs['plain'])

    def test_embedded_ortho_opens_its_copy_with_runtime_imagery_disabled(self):
        copy = self.folder/'영상내장'/'대지모델_영상내장.skp'
        with patch.object(portable,'export_copy',return_value=copy),patch.object(run,'_open_live') as open_live:
            self.reopen(ortho=Path('source.tif'),no_fast_view=False)
            open_live.assert_called_once_with(self.exe,self.folder,copy,self.spec,True,plain=True,view_only=True)
            open_live.reset_mock()
            self.reopen(ortho=Path('source.tif'),no_view=True)
            open_live.assert_not_called()

    def test_live_launch_settings_are_scoped_to_target_child_process(self):
        with patch.object(run.subprocess,'Popen') as popen:
            run._open_live(self.exe,self.folder,self.model,self.spec,False,plain=True)
        command = popen.call_args.args[0]
        env = popen.call_args.kwargs['env']
        self.assertEqual(command[-2:],[str(run.HERE/'live.rb'),str(self.model)])
        self.assertEqual(env['SITEPLAN_VIEW_MODEL'],str(self.model))
        self.assertEqual(env['SITEPLAN_FAST_VIEW'],'0')
        self.assertEqual(env['SITEPLAN_PLAIN'],'1')
        self.assertEqual(env['SITEPLAN_VIEW_ONLY'],'0')
        self.assertEqual(json.loads(env['SITEPLAN_BOUNDS']),self.spec['bounds'])

    def test_automatic_mode_checks_reopened_expanded_faces(self):
        report = self.folder/'reopened.json'
        with patch.object(run.subprocess,'Popen') as popen:
            for count, expected in ((0,'0'),(79_999,'0'),(80_000,'1'),(140_000,'1')):
                with self.subTest(count=count):
                    report.write_text(json.dumps({'costGeometry': {'expandedFaces': count}}),encoding='utf-8')
                    run._open_live(self.exe,self.folder,self.model,self.spec,True)
                    self.assertEqual(popen.call_args.kwargs['env']['SITEPLAN_FAST_VIEW'],expected)
        self.assertEqual(self.model.read_bytes(),b'original-model')

    def test_explicit_off_skips_size_lookup(self):
        with patch.object(run,'_fast_view_model_size') as classify, patch.object(run.subprocess,'Popen') as popen:
            run._open_live(self.exe,self.folder,self.model,self.spec,False)
        classify.assert_not_called()
        self.assertEqual(popen.call_args.kwargs['env']['SITEPLAN_FAST_VIEW'],'0')

    def test_missing_or_invalid_measurement_keeps_requested_setting(self):
        report = self.folder/'reopened.json'
        self.assertTrue(run._fast_view_model_size(self.folder))
        for payload in (b'{',b'[]',b'{}',b'{"costGeometry":"bad"}',b'[' * 1200 + b']' * 1200):
            report.write_bytes(payload)
            self.assertTrue(run._fast_view_model_size(self.folder))
        for count in (-1, False, '70000', 100.0, None):
            with self.subTest(count=count):
                report.write_text(json.dumps({'costGeometry': {'expandedFaces': count}}),encoding='utf-8')
                self.assertTrue(run._fast_view_model_size(self.folder))
        report.write_bytes(b'{"costGeometry":{"expandedFaces":1}}' + b' ' * 200)
        with patch.object(run,'_FAST_VIEW_REPORT_LIMIT',128):
            self.assertTrue(run._fast_view_model_size(self.folder))
        with patch.object(Path,'open',side_effect=PermissionError):
            self.assertTrue(run._fast_view_model_size(self.folder))

    def test_rollback_open_override_preserves_copied_source_spec(self):
        (self.folder/'reopened.png').write_bytes(b'screenshot')
        fixture = dict(manualLockHash='manual',sourceHash='source',fileHashes={},baseline={})

        def copy_assets(old,new):
            (new/'input.json').write_bytes((old/'input.json').read_bytes())

        with (patch.object(auto_history,'restore_from',return_value=(self.folder,fixture,{},self.spec)),
              patch.object(auto_history,'evidence',return_value={}), patch.object(corrections,'lock_fingerprint',return_value='manual'),
              patch.object(auto_verify,'compare'), patch.object(run,'_copy_assets',side_effect=copy_assets),
              patch.object(run,'_render',return_value=({},{})),patch.object(run,'_cost_mode',return_value={'version':'2026'}),
              patch.object(run,'_write_city_diagnostic'),patch.object(run,'_application',return_value=(self.exe,self.template)),
              patch.object(run,'_open_live') as open_live):
            restored = run.rollback_auto(self.folder,fast_view=True)
            open_live.assert_called_once_with(self.exe,restored,restored/'대지모델.skp',self.spec,True)
            self.assertEqual((restored/'input.json').read_bytes(),self.input.read_bytes())

    def test_legacy_and_new_results_default_to_enabled(self):
        self.assertTrue(run._fast_view({},None))
        self.assertFalse(run._fast_view({},True))


if __name__ == '__main__':
    unittest.main()

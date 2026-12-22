"""Common-model integration tests, independent of the installed public files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from jijeokdo import app, actual_ui
from jijeokdo.site3d import actual, cost_display, registered_trees


class ActualDataTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.directory/'example.csv'
        self.source.write_text('one',encoding='utf8')
        self.args = SimpleNamespace(actual_trees=self.source, registered_trees_only=True)
        self.data = dict(buildings=[], origin=[200000,550000,0],
                         streets={'furniture':{'trees':[[4,5,0]]}, 'stats':{'trees':1}})

    @staticmethod
    def plant(draft, path):
        tree = dict(xyz=[1,2,0], sheet=1, row=2, species='=test')
        d = draft['streets']
        d['registered_trees'] = [tree]
        d['furniture']['trees'].insert(0, tree['xyz'])
        d['stats']['trees'] += 1
        return dict(status='applied', previous=1, retained=1, removed=0, applied=1)

    def test_only_registered_when_matched(self):
        with patch.object(registered_trees,'apply',side_effect=self.plant):
            actual.apply(self.data, self.args)
            self.assertEqual(actual.apply(self.data, self.args), {})
        self.assertEqual(self.data['streets']['furniture']['trees'],[[1,2,0]])
        self.assertEqual(self.data['streets']['stats']['trees'],1)
        self.assertEqual(self.data['realSources']['trees']['retained'],0)
        actual.record(self.directory,self.data,{})
        for name in (actual.REPORT,'input.json','model.json'):
            self.assertNotIn(self.source.name,(self.directory/name).read_text('utf-8'))
        self.assertIn("'=test",(self.directory/'가로수_대조.csv').read_text('utf-8-sig'))

    def test_mixed_mode(self):
        self.args.registered_trees_only = False
        with patch.object(registered_trees,'apply',side_effect=self.plant):
            actual.apply(self.data,self.args)
        self.assertEqual(self.data['streets']['furniture']['trees'],[[1,2,0],[4,5,0]])

    def test_change_during_import_keeps_original(self):
        def changed(draft,path):
            result = self.plant(draft,path)
            path.write_text('modified',encoding='utf8')
            return result
        with patch.object(registered_trees,'apply',side_effect=changed):
            result = actual.apply(self.data,self.args)
        self.assertEqual(result['trees']['applied'],0)
        self.assertEqual(self.data['streets']['furniture']['trees'],[[4,5,0]])
        self.assertNotIn('registered_trees',self.data['streets'])

    def test_fingerprint_tracks_data_and_mode(self):
        work = self.directory/'work.dxf'
        work.write_text('work')
        def key():
            return cost_display.settings_fingerprint(self.args,work,self.directory)
        a = key()
        self.args.registered_trees_only = False
        b = key()
        self.source.write_text('two')
        c = key()
        self.assertEqual(len({a,b,c}),3)
        self.source.unlink()
        self.assertIsNone(key())

    def test_no_match_no_output(self):
        old = self.directory/'old'
        old.mkdir()
        self.args.folder = old
        (old/'input.json').write_text(json.dumps(dict(center=self.data['origin'][:2],bounds=[0]*4)))
        (old/'model.json').write_text(json.dumps(self.data))
        (old/'ground.png').write_bytes(b'placeholder')
        before = {p:p.read_bytes() for p in old.iterdir()}
        with self.assertRaisesRegex(ValueError,'사본을 만들지'):
            actual.replay(self.args)
        self.assertEqual([p for p in self.directory.iterdir() if p.is_dir()],[old])
        self.assertEqual(before,{p:p.read_bytes() for p in old.iterdir()})

    def test_selected_file_is_not_logged(self):
        arg = SimpleNamespace(actual_enabled={'trees':SimpleNamespace(get=lambda:True)},
                              actual_paths={'trees':self.source}, registered_only=SimpleNamespace(get=lambda:True))
        opts = actual_ui.arguments(arg)
        self.assertEqual(opts,['--actual-trees',str(self.source),'--registered-trees-only'])
        self.assertNotIn(self.source.name, app._log_args(['model', *opts]))
        self.assertNotIn(self.source.name, app._log_args(['model','--actual-heights='+str(self.source)]))

    def test_old_project_without_outline_consent(self):
        with patch('jijeokdo.app._model_folder',return_value=self.directory), \
             patch('jijeokdo.actual_ui.messagebox.askyesnocancel',return_value=False), \
             patch('jijeokdo.actual_ui.arguments',return_value=['--actual-heights',str(self.source)]):
            from unittest.mock import Mock
            view = SimpleNamespace(run=Mock(),_can_run=lambda:True,fast_view=SimpleNamespace(get=lambda:True))
            actual_ui.apply_saved(view)
            self.assertNotIn('--query-outlines',view.run.call_args.args[0])

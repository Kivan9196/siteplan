import io
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from jijeokdo import app, __main__
from jijeokdo.site3d import diagnostics
from jijeokdo.site3d.auto_rules import DUPLICATE_PAINT


class AutoUiTests(unittest.TestCase):
    def test_rules_start_in_observe_and_are_used_once(self):
        try:
            root = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        pick_var = app.tk.StringVar(master=root,value='A')
        project = app.ttk.Combobox(root,textvariable=pick_var,values=('A','B'),state='readonly')
        no = SimpleNamespace(get=lambda: False)
        view = SimpleNamespace(
            pick=project, pick_var=pick_var, elements_off=lambda: ['crosswalk'], shape3d=SimpleNamespace(get=lambda: '사각 여유(m)'),
            pad3d=SimpleNamespace(get=lambda: '80'), flat3d=no, photo3d=no, run=Mock(return_value=True),
            do_auto_rollback=lambda: None,
        )
        for name in ('toggle_auto_rules', 'show_auto_rules', 'refresh_auto_rules'):
            setattr(view,name,getattr(app.App,name).__get__(view))
        with patch.object(app,'works',return_value=['A','B']), patch.object(app,'work_dir',return_value='workspace'):
            app.App._auto_panel(view,root,0)
            self.assertEqual(view.auto_rule_body.grid_info(), {})
            self.assertFalse(view.auto_rule_vars[DUPLICATE_PAINT].get())
            app.App.do_model(view)
            self.assertNotIn('--auto-rules',view.run.call_args.args[0])
            view.auto_rule_widgets[DUPLICATE_PAINT].invoke()
            self.assertIn('1개',view.auto_rule_caption.get())
            app.App.do_model(view)
            args = view.run.call_args.args[0]
            self.assertEqual(args[args.index('--auto-rules') + 1],DUPLICATE_PAINT)
            self.assertEqual(args[args.index('--off') + 1],'crosswalk')
            self.assertFalse(view.auto_rule_vars[DUPLICATE_PAINT].get())
            view.auto_rule_widgets[DUPLICATE_PAINT].invoke()
            project.set('B')
            self.assertFalse(view.auto_rule_vars[DUPLICATE_PAINT].get())
            app.App.do_model(view)
            self.assertNotIn('--auto-rules',view.run.call_args.args[0])
            view.auto_rule_widgets[DUPLICATE_PAINT].invoke()
            with patch('jijeokdo.site3d.auto_history.demoted_rules',side_effect=OSError):
                app.App.do_model(view)
            self.assertNotIn('--auto-rules',view.run.call_args.args[0])
            with patch('jijeokdo.site3d.auto_history.demoted_rules',return_value=[DUPLICATE_PAINT]):
                view.refresh_auto_rules('B')
                self.assertIn('disabled',view.auto_rule_widgets[DUPLICATE_PAINT].state())
                self.assertIn('제안 전용',view.auto_rule_warning.cget('text'))

    def test_rollback_cli_checks_project_and_newest_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root/'A'/'대지모델링'
            old, selected, other = base/'20261218_100000_000000',base/'20261218_110000_000000',root/'B'/'대지모델링'/'run'
            for folder in (old,selected,other):
                folder.mkdir(parents=True)
                (folder/'완료.txt').write_text('complete',encoding='utf8')
            with (
                patch.object(__main__,'_works',return_value=['A','B']),
                patch.object(__main__,'site_dir',side_effect=lambda works,name: root/name),
                patch('jijeokdo.site3d.run.rollback_auto',return_value=base/'restore') as restore,
                redirect_stdout(io.StringIO()),
            ):
                for rejected in (old,other):
                    with self.assertRaisesRegex(SystemExit,'최신 완료 결과'):
                        __main__.main(['rollback-auto','--folder',str(rejected),'--worksdir',tmp,'--pick','A','--no-view'])
                restore.assert_not_called()
                __main__.main(['rollback-auto','--folder',str(selected),'--worksdir',tmp,'--pick','A','--no-view'])
                restore.assert_called_once_with(selected,no_view=True)

    def test_old_reports_and_fingerprints_remain_explicit(self):
        mobility = {'summary':{'manual':2}}
        notes, warnings = [], []
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(diagnostics._automatic_review(folder,None,[],mobility,notes,warnings))
            self.assertIn('이력 없음',notes[-1])
            for image in ('pre.png','post.png'):
                Image.new('RGB',(20,20),'blue').save(folder/image)
            proposal = {'rule':DUPLICATE_PAINT,'id':'face-1','status':'eligible'}
            record = {
                'mode':'apply','status':'applied','requested':[DUPLICATE_PAINT],'applied':[DUPLICATE_PAINT],
                'proposals':[proposal],'changes':[{**proposal,'status':'applied'}],
                'beforeImage':'pre.png','afterImage':'post.png','rollbackAvailable':True,
                'fileHashes':{'model.json':'expected'},'reversePatch':[{'rule':DUPLICATE_PAINT,'before':[[1,2,3]]}],
            }
            actual = [{'name':'model.json','sha256':'modified'}]
            report = diagnostics._automatic_review(folder,record,actual,mobility,notes,warnings)
            self.assertFalse(report['rollbackAvailable'])
            self.assertEqual(report['mismatched'],['model.json'])
            self.assertEqual(len(report['items']),1)
            self.assertEqual(report['items'][0]['status'],'applied')
            self.assertTrue(report['beforeImage'] and report['afterImage'])
            self.assertIsNone(diagnostics._review_frame(folder,'../wrong.png'))

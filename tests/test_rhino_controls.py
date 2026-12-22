"""Rhino panel entry, one-run consent and format-specific rollback selection."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from shapely.geometry import box

from jijeokdo import app, parcel_ui, __main__
from jijeokdo.site3d.auto_rules import DUPLICATE_PAINT


class RhinoControlTests(TestCase):
    def setUp(self):
        self.projects = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app,'work_dir',return_value=str(self.projects)))
        self.enterContext(patch.object(app,'works',return_value=['A','B']))
        self.enterContext(patch.object(app.App,'refresh'))
        self.enterContext(patch.object(app.App,'offer_migrate'))
        self.enterContext(patch.object(app.App,'auto_recommend'))
        try:
            root = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.geometry('760x690')
        self.view = view = app.build_window(root)
        view.pick.set('A')
        view.rhino.set(app.OUTPUT_FORMATS[1])
        view.run = Mock(return_value=True)
        root.update_idletasks()
        self.root = root

    def test_existing_panel_typical_and_cancel(self):
        view = self.view
        button = view.b_rhino_panel
        view.b_auto_rules.invoke()
        self.root.update_idletasks()
        self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),
                             self.root.winfo_rootx()+self.root.winfo_width())
        source = self.projects/'결과 폴더'/'model.json'
        with patch.object(app.filedialog,'askopenfilename',side_effect=['',str(source)]):
            button.invoke()
            view.run.assert_not_called()
            button.invoke()
        args = view.run.call_args.args[0]
        self.assertEqual(args,['rhino-panel','--model',str(source)])
        self.assertNotIn(str(source),app._log_args(args))
        with patch('jijeokdo.site3d.rhino_session.open_panel') as open_panel:
            __main__.main(args)
            open_panel.assert_called_once_with(str(source))
        view.busy(True)
        self.assertIn('disabled',button.state())
        view.busy(False)
        self.assertNotIn('disabled',button.state())

    def test_rhino_rules_are_explicit_and_consumed_only_on_new_start(self):
        view = self.view
        check = view.auto_rule_widgets[DUPLICATE_PAINT]
        consent = view.auto_rule_vars[DUPLICATE_PAINT]
        view.do_model()
        self.assertNotIn('--auto-rules',view.run.call_args.args[0])
        check.invoke()
        view.do_model(reopen=True)
        self.assertTrue(consent.get())
        self.assertNotIn('--auto-rules',view.run.call_args.args[0])
        view.run.return_value = False
        view.do_model()
        self.assertTrue(consent.get())
        view.run.return_value = True
        view.do_model()
        args = view.run.call_args.args[0]
        self.assertIn('--rhino-only',args)
        self.assertNotIn('--fast-view',args)
        self.assertEqual(args[args.index('--auto-rules')+1],DUPLICATE_PAINT)
        self.assertFalse(consent.get())
        check.invoke()
        view.pick.set('B')
        self.assertFalse(consent.get())

    def test_demoted_rhino_rule_never_leaks_to_skp(self):
        view = self.view
        check = view.auto_rule_widgets[DUPLICATE_PAINT]
        check.invoke()
        old = self.projects/'A'/'대지모델링'/'01'
        old.mkdir(parents=True)
        history = {'version':1,'status':'fell_back','demoted':[DUPLICATE_PAINT]}
        (old/'Rhino자동보정.json').write_text(json.dumps(history))
        view.do_model()
        self.assertNotIn('--auto-rules',view.run.call_args.args[0])
        self.assertIn('disabled',check.state())
        view.rhino.set(app.OUTPUT_FORMATS[2])
        self.assertNotIn('disabled',check.state())
        self.assertFalse(view.auto_rule_vars[DUPLICATE_PAINT].get())
        view.rhino.set(app.OUTPUT_FORMATS[1])
        self.assertIn('disabled',check.state())
        view.pick.set('B')
        self.assertNotIn('disabled',check.state())

    def test_parcel_picker_never_inherits_another_sites_consent(self):
        view = self.view
        view.auto_rule_widgets[DUPLICATE_PAINT].invoke()
        with patch.object(parcel_ui.Picker,'fetch'):
            picker = parcel_ui.Picker(view,self.projects)
        picker.name.set('new')
        picker.radius.set('200')
        picker.reach = 100
        picker.x = picker.y = 0
        picker.selected = {'P'}
        picker.lots = {'P':({'JIBUN':'1'},box(0,0,10,10))}
        view.run.return_value = False
        picker.start()
        self.assertNotIn('--auto-rules',view.run.call_args.args[0])
        picker.auto_rule_vars[DUPLICATE_PAINT].set(True)
        view.run.return_value = True
        with patch.object(app,'save_memo'):
            picker.start()
        args = view.run.call_args.args[0]
        self.assertIn('--rhino-only',args)
        self.assertEqual(args[args.index('--auto-rules')+1],DUPLICATE_PAINT)
        self.assertFalse(picker.winfo_exists())

    def test_newest_rhino_only_and_no_rollback_across_formats(self):
        view = self.view
        base = self.projects/'A'/'대지모델링'
        for index, marker, audit in [('01','Rhino완료.txt','Rhino자동보정.json'),
                                     ('02','Rhino완료.txt','Rhino자동보정.json'),
                                     ('03','완료.txt','자동보정이력.json')]:
            folder = base/index
            folder.mkdir(parents=True)
            (folder/marker).write_text('ok')
            (folder/audit).write_text(json.dumps({'rollbackAvailable':True}))
        with patch.object(app.messagebox,'askokcancel',return_value=True):
            view.do_auto_rollback()
            self.assertEqual(view.run.call_args.args[0],['rollback-auto','--worksdir',str(self.projects),
                             '--pick','A','--folder',str(base/'02'),'--rhino-only'])
            with patch.object(__main__,'_works',return_value=['A']), \
                 patch('jijeokdo.site3d.rhino_auto.rollback',return_value=base/'restored') as restore:
                __main__.main([*view.run.call_args.args[0],'--no-view'])
                restore.assert_called_once_with((base/'02').resolve())
            view.rhino.set(app.OUTPUT_FORMATS[0])
            view.do_auto_rollback()
            args = view.run.call_args.args[0]
            self.assertIn('--rhino',args)
            self.assertIn(str(base/'03'),args)
            self.assertNotIn('--rhino-only',args)
        view.rhino.set(app.OUTPUT_FORMATS[1])
        (base/'02'/'Rhino자동보정.json').write_text('{}')
        with patch.object(app.messagebox,'showinfo') as info:
            view.do_auto_rollback()
            info.assert_called_once()
        self.assertEqual(view.run.call_count,2)

    def test_reject_selection_change_while_confirming(self):
        view = self.view
        folder = self.projects/'A'/'대지모델링'/'01'
        folder.mkdir(parents=True)
        (folder/'Rhino완료.txt').write_text('ok')
        (folder/'Rhino자동보정.json').write_text(json.dumps({'rollbackAvailable':True}))
        def switch(*_):
            view.rhino.set(app.OUTPUT_FORMATS[0])
            return True
        with patch.object(app.messagebox,'askokcancel',side_effect=switch), patch.object(app.messagebox,'showwarning') as warn:
            view.do_auto_rollback()
            warn.assert_called_once()
            view.run.assert_not_called()

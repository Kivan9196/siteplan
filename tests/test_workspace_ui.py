"""Layout tests on real Tk widgets. No external applications or API calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from shapely.geometry import box
from jijeokdo import app, parcel_ui


class WorkspaceTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app, 'work_dir', return_value=str(self.folder)))
        self.enterContext(patch.object(app, 'works', return_value=['A', 'B']))
        self.enterContext(patch.object(app, 'load_memo', return_value={}))
        self.enterContext(patch.object(app.App, 'auto_recommend'))
        self.enterContext(patch.object(app.App, 'offer_migrate'))
        try:
            self.root = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.geometry('760x590')
        self.root.update()
        self.view = app.build_window(self.root)
        self.ui = self.view.shell
        self.root.update()

    def select(self, index):
        self.ui.tabs[index][0].invoke()
        self.root.update()
        self.assertEqual(self.ui.current, index)
        self.assertEqual([p.winfo_ismapped() for p in self.ui.pages],
                         [i == index for i in range(4)])
        self.assertTrue(self.view.pick.winfo_ismapped())
        self.assertTrue(self.view.status.winfo_ismapped())
        self.assertLessEqual(self.ui.host.winfo_reqwidth(), self.ui.canvas.winfo_width())

    def test_tabs_retain_fields_and_output(self):
        view = self.view
        view.addr.insert(0, '주소')
        view.pick.set('B')
        view.recall()
        self.select(1)
        self.select(2)
        view.project.insert(0, '작업')
        self.select(3)
        view.rhino.set(app.OUTPUT_FORMATS[1])
        self.select(0)
        self.assertEqual((view.pick.get(), view.addr.get(), view.project.get()), ('B', '주소', '작업'))
        self.assertEqual(app.rhino_args(view), ['--rhino-only'])
        self.assertIn('3DM', view.recent_model.cget('text'))
        self.assertIn('disabled', view.b_detail_cost.state())

    def test_expanded_cards_and_scroll(self):
        self.select(3)
        view = self.view
        view.elem_btn.invoke()
        view.b_auto_rules.invoke()
        def expand(widget):
            if isinstance(widget, app.ttk.Button) and str(widget.cget('text')).endswith('  ＋'):
                widget.invoke()
            for child in widget.winfo_children():
                expand(child)
        expand(self.ui.pages[3])
        self.root.update()
        self.assertTrue(view.elem_body.winfo_ismapped() and view.auto_rule_body.winfo_ismapped())
        self.assertLess(view.elem_body.winfo_rooty()+view.elem_body.winfo_height(),
                        view.auto_rule_body.winfo_rooty())
        self.assertLessEqual(self.ui.host.winfo_reqwidth(), self.ui.canvas.winfo_width())
        self.ui.canvas.yview_moveto(.5)
        self.select(1)
        self.assertEqual(self.ui.canvas.yview()[0], 0)
        self.select(3)
        self.assertAlmostEqual(self.ui.canvas.yview()[0], .5, places=2)

    def test_log_and_job_buttons(self):
        view = self.view
        self.assertFalse(self.ui.logbox.grid_info())
        self.ui.log_button.invoke()
        self.assertTrue(self.ui.logbox.grid_info())
        self.ui.log_button.invoke()
        view.busy(True, '대지 모델링')
        self.assertTrue(self.ui.progress.grid_info())
        self.assertNotIn('disabled', self.ui.stop.state())
        self.assertIn('disabled', view.fast.state())
        view.done(1)
        self.assertTrue(self.ui.logbox.grid_info())
        self.assertIn('실패', view.text.get('1.0', 'end'))
        self.assertIn('disabled', self.ui.stop.state())
        self.assertNotIn('disabled', view.fast.state())
        self.assertFalse(self.ui.progress.grid_info())

    def test_picker_at_minimum_and_automatic_correction_consent(self):
        self.view.addr.insert(0, '주소')
        self.view.rhino.set(app.OUTPUT_FORMATS[1])
        with patch.object(parcel_ui.Picker, 'fetch'):
            picker = parcel_ui.Picker(self.view, self.folder)
        self.addCleanup(picker.destroy)
        picker.geometry('730x560')
        picker.update()
        lots = {'one': ({'addr': '주소', 'JIBUN': '1'}, box(-20,-10,20,10))}
        picker.result.put(((0, 0, '주소'), lots, ['one']))
        picker.received(180)
        picker.update()
        self.assertIn('800.00', picker.summary.cget('text'))
        self.assertFalse(any(var.get() for var in picker.auto_rule_vars.values()))
        self.assertLessEqual(picker.go.winfo_rootx()+picker.go.winfo_width(),
                             picker.winfo_rootx()+picker.winfo_width())
        self.assertNotIn('disabled', picker.go.state())
        picker.radius.set('0')
        self.assertIn('disabled', picker.go.state())
        self.assertGreater(picker.canvas.winfo_height(), 140)

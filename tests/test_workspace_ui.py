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

    def test_banner_and_automatic_terrain_switch(self):
        banner = self.ui.banner
        self.assertEqual(banner.itemcget('version','text'),'v'+app.__version__)
        self.assertLess(banner.bbox('wordmark')[2],banner.bbox('version')[0])
        self.assertLess(banner.bbox('version')[2],banner.winfo_width()-315)
        self.assertTrue(self.view.auto_topo.get())
        bottom = self.view.name.winfo_rooty()+self.view.name.winfo_height()
        self.assertGreater(self.view.b_auto_topo.winfo_rooty(),bottom)
        self.assertLess(self.view.b_auto_topo.winfo_rooty()+self.view.b_auto_topo.winfo_height(),
                        self.view.fast.winfo_rooty())
        with patch('jijeokdo.disclosure.authorize',return_value=True), \
             patch.object(self.view.runner,'start',return_value=False) as start:
            for args in (['prepare'],['extend'],['model','--parcel-center'],['build','--compare-topo']):
                self.view.run(args,'test')
                self.assertIn('--auto-topo',start.call_args.args[0])
            for args in (['model','--parcel-center','--flat'],['model','--reopen'],['build']):
                self.view.run(args,'test')
                self.assertNotIn('--auto-topo',start.call_args.args[0])
            self.view.b_auto_topo.invoke()
            self.view.run(['prepare'],'test')
            self.assertNotIn('--auto-topo',start.call_args.args[0])
            self.view.run(['build','--compare-topo'],'test')
            self.assertNotIn('--auto-topo',start.call_args.args[0])
            self.view.busy(False)
            self.view.b_compare_auto.invoke()
            self.assertTrue(self.view.auto_topo.get())
            self.view.run(['build','--compare-topo','--topo','local'],'test')
            self.assertNotIn('--auto-topo',start.call_args.args[0])

    def test_compare_is_an_independent_drawing_option(self):
        self.select(2)
        view = self.view
        self.assertTrue(view.ex_compare.get())
        self.assertTrue(view.ex_aerial.get() and view.ex_3d.get() and view.ex_ole.get())
        with patch.object(view,'run',return_value=False) as run:
            for value in (True,False):
                view.ex_compare.set(value)
                view.do_build()
                self.assertEqual('--compare-topo' in run.call_args.args[0],value)

    def test_setback_preview_and_manual_values_do_not_leak(self):
        self.select(2)
        v=self.view
        v.sb_pick.set(app.SB_AUTO)
        v.show_sb()
        self.assertEqual((v.sb_road.get(),v.sb_other.get()),('',''))
        with patch.object(v,'run',return_value=False) as run:
            v.do_build()
            self.assertIn('--setback-use',run.call_args.args[0])
            self.assertNotIn('--setback',run.call_args.args[0])
            v._sb_job=(v.pick.get().strip(),0,v.sb_use.get())
            v.log('공지 적용 · 6/6 m · 토지이음 테스트')
            self.assertEqual((v.sb_road.get(),v.sb_other.get()),('6','6'))
            v.sb_use.set('연립주택')
            v.show_sb()
            self.assertEqual((v.sb_road.get(),v.sb_other.get()),('',''))
            v.sb_pick.set(app.SB_MANUAL)
            v._set_sb(3,1.5,editable=True)
            v.do_build()
            self.assertIn('3,1.5',run.call_args.args[0])

    def test_photo_options_and_external_override(self):
        self.select(2)
        view=self.view
        with patch.object(view,'run',return_value=False) as start:
            view.do_build()
            first=start.call_args.args[0]
            self.assertTrue({'--aerial','--aerial-sheet','--shot3d','compass'}<=set(first))
            self.assertNotIn('--no-embed',first)
            view.ex_ole.set(False)
            view.ex_aerial.set(False)
            view.view_mode.set('대지 대각선')
            view.do_build()
            other=start.call_args.args[0]
            self.assertNotIn('--aerial-sheet',other)
            self.assertTrue({'--no-embed','--no-aerial','diagonal'}<=set(other))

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

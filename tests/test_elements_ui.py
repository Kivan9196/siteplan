"""1.0.0 ④ site element checkboxes: folded by default, remembered, passed as --off."""
import os
import tempfile
import types
import unittest
from unittest import mock

from jijeokdo import app
from jijeokdo.site3d import elements


class ElementsPanel(unittest.TestCase):
    def setUp(self):
        try:
            self.root = app.tk.Tk()
        except app.tk.TclError as exc:          # no display
            self.skipTest(str(exc))
        self.root.withdraw()
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {'JIJEOK_WORK': self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        self.root.destroy()

    def view(self):
        v = types.SimpleNamespace()
        for name in ('toggle_elements', 'set_elements', 'elements_off', 'elements_changed', 'show_elements'):
            setattr(v, name, getattr(app.App, name).__get__(v))
        panel = app.ttk.Frame(self.root)
        app.App._elements_panel(v, panel, 2)
        return v

    def test_folded_then_unfolded(self):
        v = self.view()
        self.assertFalse(v.elem_open)
        self.assertEqual(v.elem_body.grid_info(), {})
        self.assertIn('펴기', v.elem_btn.cget('text'))
        self.assertEqual(v.elements_off(), [*elements.MARK_KEYS, 'guards'])
        self.assertIn('가드레일', v.elem_sum.cget('text'))
        v.toggle_elements()
        self.assertTrue(v.elem_body.grid_info())
        self.assertIn('접기', v.elem_btn.cget('text'))
        boxes = [w for w in v.elem_body.winfo_children() if w.winfo_class() == 'TCheckbutton']
        self.assertEqual(len(boxes), len(elements.KEYS))
        v.toggle_elements()
        self.assertEqual(v.elem_body.grid_info(), {})

    def test_choice_is_remembered(self):
        v = self.view()
        v.elem_vars['lights'].set(False)
        v.elem_vars['street_trees'].set(False)
        v.elements_changed()
        self.assertEqual(app.load_elements(), [*elements.MARK_KEYS, 'guards', 'lights', 'street_trees'])
        self.assertIn('가로등', v.elem_sum.cget('text'))
        again = self.view()
        self.assertFalse(again.elem_vars['lights'].get())
        self.assertTrue(again.elem_vars['walk'].get())
        again.set_elements(True)
        self.assertEqual(app.load_elements(), [])
        again.set_elements(False)
        self.assertEqual(app.load_elements(), list(elements.KEYS))

    def test_existing_guard_choice_wins(self):
        app.save_elements(['lights'])
        self.assertEqual(self.view().elements_off(), ['lights'])
        app.save_elements([])
        self.assertTrue(self.view().elem_vars['guards'].get())

    def test_legacy_settings_and_paint_buttons(self):
        import json
        with open(app.elements_path(), 'w', encoding='utf8') as f:
            json.dump({'off':['lanes', 'lights']}, f)
        v = self.view()
        self.assertEqual(v.elements_off(), [*elements.MARK_KEYS, 'lights'])
        v.mark_all.invoke()
        self.assertEqual(v.elements_off(), ['lights'])
        v.mark_none.invoke()
        self.assertEqual(v.elements_off(), [*elements.MARK_KEYS, 'lights'])
        v.elem_vars['centre'].set(True)
        v.elements_changed()
        restored = self.view()
        self.assertIn('1/13', restored.elem_sum.cget('text'))
        self.assertTrue(restored.elem_vars['centre'].get())
        self.assertFalse(restored.elem_vars['crosswalk'].get())
        self.assertFalse(restored.elem_vars['lights'].get())

    def test_model_run_passes_off(self):
        v = self.view()
        v.mark_all.invoke()
        v.elem_vars['crosswalk'].set(False)
        v.pick = mock.Mock(get=mock.Mock(return_value='A'))
        v.pad3d, v.radius3d = mock.Mock(get=lambda: '80'), mock.Mock(get=lambda: '1500')
        v.shape3d = mock.Mock(get=lambda: '원형 반경(m)')
        v.flat3d, v.photo3d = mock.Mock(get=lambda: False), mock.Mock(get=lambda: False)
        v.run = mock.Mock()
        with mock.patch.object(app, 'works', return_value=['A']):
            app.App.do_model(v)
        args = v.run.call_args[0][0]
        self.assertEqual(args[args.index('--off')+1], 'crosswalk,guards')
        v.set_elements(True)
        with mock.patch.object(app, 'works', return_value=['A']):
            app.App.do_model(v)
        self.assertNotIn('--off', v.run.call_args[0][0])


if __name__ == '__main__':
    unittest.main()

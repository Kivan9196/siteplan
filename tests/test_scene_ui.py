"""The two scene modes must remain independent of drawing and photo settings."""
import io
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from shapely.geometry import box
from jijeokdo import __main__ as cli, app, disclosure, parcel_ui, scene_ui


def variable(value):
    return SimpleNamespace(get=lambda: value)


class SceneEntryTests(unittest.TestCase):
    def setUp(self):
        self.works = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app,'work_dir',return_value=str(self.works)))
        self.enterContext(patch.object(app,'works',return_value=['A']))
        self.enterContext(patch.object(cli.preferences,'start'))
        self.view = SimpleNamespace(
            pick=variable('A'), run=Mock(return_value=False), elements_off=lambda:['crosswalk'],
            scene_mode=variable('geometry'), scene_images=('local/ortho.tif',),
            ex_aerial=variable(True), photo3d=variable(True), pad3d=variable('80'),
            flat3d=variable(False), ramps3d=variable(True), regional=variable(True),
            shape3d=variable('사각 여유(m)'), fast_view=variable(False),
            _can_run=lambda: True, rhino=variable(app.OUTPUT_FORMATS[0]))

    def entries(self):
        v=self.view
        app.App.do_model(v)
        app.App.do_model(v,estimate=True)
        parcel_ui.Picker.start(SimpleNamespace(
            app=v,works=self.works,name=variable('B'),radius=variable('300'),x=0,y=0,
            reach=120,selected={'P'},lots={'P':({},box(0,0,50,50))}))
        with patch.object(app,'_model_folder',return_value=self.works):
            app.App.do_replay_scene(v)
        self.assertEqual(v.run.call_count,4)
        calls=[entry.args[0] for entry in v.run.call_args_list]
        self.assertIn('--estimate-cost',calls[1])
        self.assertIn('--parcel-center',calls[2])
        self.assertEqual(calls[3][0],'replay-scene')
        self.assertEqual(disclosure.scopes(calls[3]),[])
        return calls

    def test_geometry_never_reuses_photo_or_drawing_settings(self):
        for args in self.entries():
            self.assertIn('--plain',args)
            self.assertEqual(args[args.index('--scene-mode')+1],'geometry')
            self.assertFalse({'--photo','--ortho','--live-photo','--ngii-ortho','--aerial'}.intersection(args))

    def test_projection_for_selected_and_generated_imagery(self):
        self.view.scene_mode=variable('projection')
        self.assertEqual(scene_ui.arguments(SimpleNamespace(scene_mode=self.view.scene_mode)),
                         ['--scene-mode','projection'])
        self.view.scene_images=('local/ortho.tif','other/sheet.tiff')
        for args in self.entries():
            self.assertEqual(args[args.index('--scene-mode')+1],'projection')
            self.assertNotIn('--photo',args)
            self.assertNotIn('--plain',args)
            for path in self.view.scene_images:
                self.assertIn(path,args)
                self.assertNotIn(path,app._log_args(args))
                self.assertNotIn(path,cli._scene_error(SimpleNamespace(ortho=[path]),OSError(path)))

    def test_reopening_saved_result_ignores_temporary_choice(self):
        self.view.scene_mode=variable('projection')
        app.App.do_model(self.view,reopen=True)
        args=self.view.run.call_args.args[0]
        self.assertIn('--reopen',args)
        self.assertNotIn('--scene-mode',args)
        self.assertNotIn('--ortho',args)
        self.assertNotIn('--plain',args)

    def test_replay_rhino_only_and_cli_dispatch(self):
        self.view.rhino=variable(app.OUTPUT_FORMATS[1])
        self.view.scene_mode=variable('projection')
        with patch.object(app,'_model_folder',return_value=None):
            app.App.do_replay_scene(self.view)
        self.view.run.assert_not_called()
        with patch.object(app,'_model_folder',return_value=self.works):
            app.App.do_replay_scene(self.view)
        with patch.object(cli,'cmd_replay_scene',return_value=None) as replay:
            cli.main(self.view.run.call_args.args[0])
        settings=replay.call_args.args[0]
        self.assertEqual(settings.folder,str(self.works))
        self.assertEqual(settings.scene_mode,'projection')
        self.assertTrue(settings.rhino_only)
        self.assertEqual(settings.detail_mode,'full')
        self.assertFalse(settings.rhino)
        self.assertIsNone(settings.no_fast_view)

    def test_cli_preserves_legacy_and_rejects_conflicts_before_query(self):
        model=['model','--worksdir','work','--pick','A']
        with patch.object(cli,'cmd_model',return_value=None) as command:
            cli.main([*model,'--photo'])
        self.assertEqual(command.call_args.args[0].scene_mode,'legacy')
        with patch.object(cli,'_works') as works,redirect_stderr(io.StringIO()):
            for extra in (['geometry','--ortho','input.tif'],['projection','--photo'],
                          ['geometry','--live-photo'],['projection','--reopen'],
                          ['projection','--plain','--ortho','input.tiff'],['other']):
                with self.subTest(extra=extra),self.assertRaises(SystemExit):
                    cli.main([*model,'--scene-mode',*extra])
            works.assert_not_called()

    def test_real_window_shares_mode_and_never_saves_file_paths(self):
        try:
            root=app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        root.geometry('760x590')
        with patch.object(app.App,'auto_recommend'),patch.object(app.App,'offer_migrate'):
            view=app.build_window(root)
            view.shell.select(3)
            root.update_idletasks()
            choice=view.scene_choice
            self.assertEqual(view.scene_mode.get(),'geometry')
            self.assertFalse(choice.images.grid_info())
            with patch.object(parcel_ui.Picker,'fetch'):
                picker=parcel_ui.Picker(view,self.works)
            picker.geometry('730x560')
            picker.scene_choice.options['projection'].invoke()
            picker.update_idletasks()
            self.assertTrue(choice.images.grid_info())
            with patch.object(scene_ui.filedialog,'askopenfilenames',return_value=('local/map.tif','second.tiff')):
                choice.b_choose.invoke()
            self.assertIn('외 1장',view.scene_source.get())
            self.assertIn('second.tiff',scene_ui.arguments(view))
            self.assertEqual(scene_ui.load_mode(self.works),'projection')
            self.assertEqual((self.works/scene_ui.CHOICE).read_text('utf8'),'projection')
            picker.scene_choice.b_reset.invoke()
            self.assertFalse(view.scene_images)
            picker.destroy()
            choice.options['geometry'].invoke()
            self.assertEqual(scene_ui.load_mode(self.works),'geometry')
            source=self.works/'saved'
            sibling=self.works/'new'
            for folder in (source,sibling):
                folder.mkdir()
                (folder/'model.json').write_text('{}',encoding='utf8')
            with patch.object(app, '_model_folder', return_value=source), \
                    patch.object(view,'run',return_value=True):
                view.b_replay_scene.invoke()
            view.log('대지 표현 사본 저장 위치 '+str(source))
            self.assertIn('disabled',view.b_scene_output.state())
            view.log('대지 표현 사본 저장 위치 '+str(sibling))
            self.assertNotIn('disabled',view.b_scene_output.state())
            with patch.object(view,'_show') as shown:
                view.b_scene_output.invoke()
            self.assertEqual(shown.call_args.args[0],str(sibling))
            (self.works/scene_ui.CHOICE).write_bytes(b'outside-mode')
            self.assertEqual(scene_ui.load_mode(self.works),'geometry')

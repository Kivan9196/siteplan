import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jijeokdo import __main__, app, parcel_ui
from jijeokdo.site3d import cost_display, run


def value(item):
    return SimpleNamespace(get=lambda: item)


class BuildingGLBEntryTests(unittest.TestCase):
    def test_full_window_glb_controls_fit_and_start_off(self):
        try:
            root = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.geometry('760x690')
        with patch.object(app.App,'refresh'), patch.object(app,'works',return_value=[]):
            view = app.build_window(root)
        root.update_idletasks()

        def descendants(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descendants(child)

        buttons = {str(widget.cget('text')):widget for widget in descendants(root)
                   if isinstance(widget,(app.ttk.Button,app.ttk.Checkbutton))}
        self.assertFalse(view.building_glb_enabled.get())
        self.assertEqual(view.building_glb_name.get(),'선택 파일 없음')
        filename = Path('private')/'3dmap_127.000100_37.500100_250.glb'
        with patch.object(app.filedialog,'askopenfilename',return_value=str(filename)):
            buttons['GLB 선택'].invoke()
        root.update_idletasks()
        self.assertEqual(view.building_glb_name.get(),filename.name)
        for name in ('주변 건물 상세(GLB)','GLB 선택','해제','기존 결과에 적용'):
            button = buttons[name]
            self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),root.winfo_rootx()+root.winfo_width())
        buttons['해제'].invoke()
        self.assertEqual(app.building_glb_args(view),[])

    def test_new_builds_share_glb_and_recent_open_uses_saved_result(self):
        view = SimpleNamespace(
            pick=value('A'), pad3d=value('80'), shape3d=value('사각 여유(m)'),
            flat3d=value(False), regional=value(True), ramps3d=value(True), photo3d=value(False),
            elements_off=lambda: [], building_glb_enabled=value(True), building_glb_path='sample/map.glb',
            run=Mock(return_value=False),
        )
        with patch.object(app,'works',return_value=['A']), patch.object(app,'work_dir',return_value='work'):
            app.App.do_model(view)
            args = view.run.call_args.args[0]
            self.assertEqual(args[args.index('--building-glb')+1],view.building_glb_path)
            self.assertNotIn(view.building_glb_path,app._log_args(args))
            app.App.do_model(view,reopen=True)
            self.assertNotIn('--building-glb',view.run.call_args.args[0])
        with tempfile.TemporaryDirectory() as tmp:
            picker = SimpleNamespace(app=view, works=Path(tmp), name=value('New'), radius=value('380'),
                                     x=200000, y=500000, reach=300, selected={'A'}, lots={})
            with patch.object(parcel_ui.parcels,'selection',return_value=(None,None,None)), \
                 patch.object(parcel_ui.parcels,'digest',return_value='selection'):
                parcel_ui.Picker.start(picker)
        direct = view.run.call_args.args[0]
        self.assertIn('--parcel-center',direct)
        self.assertEqual(direct[direct.index('--building-glb')+1],view.building_glb_path)

    def test_replay_builds_a_separate_result_through_the_cli(self):
        replay = Mock(return_value='시각 사본')
        with patch.dict(sys.modules,{'jijeokdo.site3d.glb_replay':SimpleNamespace(replay=replay)}), \
             redirect_stdout(io.StringIO()) as output:
            __main__.main(['apply-building-glb','--folder','source','--building-glb','map.glb','--no-view','--no-fast-view'])
        replay.assert_called_once_with(Path('source'),Path('map.glb'),no_view=True,fast_view=False)
        self.assertIn('시각 사본',output.getvalue())
        with self.assertRaisesRegex(SystemExit,'최근 SKP'):
            __main__.main(['model','--worksdir','work','--pick','A','--reopen','--building-glb','map.glb'])

    def test_replay_ui_accepts_only_the_selected_model_json(self):
        view = SimpleNamespace(_can_run=lambda:True, building_glb_enabled=value(True), building_glb_path='map.glb',
                               fast_view=value(True), run=Mock())
        with patch.object(app.filedialog,'askopenfilename',return_value=str(Path('completed')/'model.json')):
            app.App.do_apply_building_glb(view)
        self.assertEqual(view.run.call_args.args[0],
                         ['apply-building-glb','--folder','completed','--building-glb','map.glb','--fast-view'])

    def test_preparation_saves_compact_payload_and_cost_identity_without_path(self):
        data = dict(buildings=[{'id':'building'}])
        glb = dict(version=1,status='applied',reason='대조 완료',credit='3dmap.kr',sha256='a'*64,
                   items=[dict(index=0,source=1,mesh='ZW5jb2RlZA==')])
        spec = {}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder/'private-place'/'default.glb'
            checksum = Mock(return_value=glb['sha256'])
            engine = SimpleNamespace(prepare=Mock(return_value=glb),source_fingerprint=checksum)
            with patch.dict(sys.modules,{'jijeokdo.site3d.glb_buildings':engine}), redirect_stdout(io.StringIO()):
                work = folder/'work.dxf'
                work.write_bytes(b'drawing')
                args = SimpleNamespace(building_glb=source)
                baseline = cost_display.settings_fingerprint(args,work,folder,include_glb=False)
                expected = cost_display.settings_fingerprint(args,work,folder)
                run._prepare_building_glb(folder,data,spec,source,baseline)
                self.assertEqual(spec['costSettingsFingerprint'],expected)
                self.assertNotEqual(expected,baseline)
                self.assertNotEqual(expected,cost_display.settings_fingerprint(
                    SimpleNamespace(building_glb=source.with_name('different-origin.glb')),work,folder))
                self.assertEqual(expected,cost_display.settings_fingerprint(
                    SimpleNamespace(building_glb=folder/source.name),work,folder))
                checksum.side_effect = ValueError('형식 만료')
                self.assertIsNone(cost_display.settings_fingerprint(args,work,folder))
            native = (folder/'model.json').read_text('utf8')
            manifest = (folder/'input.json').read_text('utf8')
            self.assertNotIn('private-place',native+manifest)
            self.assertNotIn('default.glb',native+manifest)
            self.assertEqual(json.loads(native)['glbBuildings'],glb)
            self.assertEqual(data['buildings'],[{'id':'building'}])

    def test_bad_glb_keeps_original_without_leaking_reader_path(self):
        original = {'buildings':[{'id':'existing'}]}
        engine = SimpleNamespace(prepare=Mock(side_effect=OSError(r'private\map.glb')))
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(sys.modules,{'jijeokdo.site3d.glb_buildings':engine}), redirect_stdout(io.StringIO()) as output:
            run._prepare_building_glb(Path(tmp),original,{},'map.glb','base')
            text = (Path(tmp)/'model.json').read_text('utf8')
            self.assertNotIn('private',text+output.getvalue())
            self.assertEqual(original['glbBuildings']['status'],'held')
            self.assertEqual(original['glbBuildings']['items'],[])
            self.assertEqual(original['buildings'],[{'id':'existing'}])

    def test_native_applied_and_fallback_records_both_match_held_source_states(self):
        data = dict(glbBuildings={'items':[dict(index=0,source=11),dict(index=1,source=12)]})
        entries = [dict(index=0,source=11,applied=True,faces=24,sourceSolid=True,sourceHidden=True),
                   dict(index=1,source=12,applied=False,faces=0,sourceSolid=True,sourceHidden=False)]
        actual = dict(version=1,requested=2,applied=1,fallback=1,faces=24,entries=entries)
        report = dict(glbBuildings=actual)
        self.assertEqual(run._verify_building_glb(data,report,report),actual)
        self.assertIn('1동',run._building_glb_result(data,report)[0])
        with self.assertRaises(run._BuildingGLBVerificationError):
            run._verify_building_glb(data,report,dict(glbBuildings={**actual,'applied':0}))
        entries[0]['sourceHidden'] = False
        with self.assertRaises(run._BuildingGLBVerificationError):
            run._verify_building_glb(data,report,report)

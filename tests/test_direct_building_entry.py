"""Check only wiring and synthetic responses. No live viewer or network is needed."""
import io
import json
import os
import secrets
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from shapely.geometry import box

from jijeokdo import __main__, app, parcel_ui
from jijeokdo.site3d import cost_display, glb_replay, run


class DirectBuildingEntryTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.old = self.root / 'completed'
        self.old.mkdir()
        self.files = {'model.json': b'{"buildings":[{"id":"old"}]}',
                      'input.json': b'{"center":[0,0],"bounds":[0,0,1,1],"costSettingsFingerprint":"old"}',
                      'ground.png': b'ground', 'reopened.pass': b'', '대지모델.skp': b'manual'}
        for file, raw in self.files.items():
            (self.old / file).write_bytes(raw)
        self.response = dict(version=1,status='applied',reason='건물 대조',sha256='b'*64,
                             items=[dict(index=0,source=1)])
        self.engine = SimpleNamespace(prepare=Mock(return_value=self.response),preview=Mock())
        self.secret = secrets.token_hex(16)
        from jijeokdo import preferences as prefs
        self.enterContext(patch.object(prefs,'load',return_value=dict(prefs.defaults(),key=self.secret)))
        self.enterContext(patch.object(prefs,'_active',None))
        self.env = {'VWORLD_API_KEY': self.secret,'VWORLD_DOMAIN':'http://localhost'}
        self.enterContext(patch.dict(os.environ, {'OTHER_SETTING':'private'}))
        # Direct engine calls need the same profile the CLI loads on entry.
        prefs.activate(prefs.load())
        self.assertNotIn('VWORLD_API_KEY',os.environ)
        self.enterContext(patch.dict(sys.modules,{'jijeokdo.site3d.vworld_buildings':self.engine}))
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))

    def test_session_confirmation_cancel_and_source_switch(self):
        try:
            window = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(window.destroy)
        window.geometry('760x690')
        with patch.object(app.App,'refresh'),patch.object(app,'works',return_value=[]):
            view = app.build_window(window)
        window.update_idletasks()

        def controls(root):
            if isinstance(root,(app.ttk.Button,app.ttk.Checkbutton)):
                yield str(root.cget('text')),root
            for child in root.winfo_children():
                yield from controls(child)

        buttons = dict(controls(window))
        direct = buttons['브이월드 3D 직접 조회']
        self.assertEqual(app.building_glb_args(view),[])
        for widget in (direct,buttons['3D 미리보기'],buttons['기존 결과에 적용']):
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),window.winfo_rootx()+window.winfo_width())
        with patch.object(app.filedialog,'askopenfilename',return_value='city.glb'):
            buttons['GLB 선택'].invoke()
        with patch.object(app.messagebox,'askyesno',return_value=False) as ask:
            direct.invoke()
            self.assertEqual(ask.call_args.kwargs['default'],app.messagebox.NO)
            self.assertIn('운영기관',ask.call_args.args[1])
        self.assertEqual(app.building_glb_args(view),['--building-glb','city.glb'])
        with patch.object(app.messagebox,'askyesno',return_value=True):
            direct.invoke()
        self.assertEqual(app.building_glb_args(view),['--vworld-buildings'])
        self.assertIsNone(view.building_glb_path)
        with patch.object(view,'run',return_value=False) as launch, \
             patch.object(app.filedialog,'askopenfilename',return_value=str(self.old/'model.json')):
            buttons['기존 결과에 적용'].invoke()
            self.assertEqual(launch.call_args.args[0],['apply-vworld-buildings','--folder',str(self.old),'--fast-view','--rhino'])
            buttons['3D 미리보기'].invoke()
            self.assertEqual(launch.call_args.args[0],['preview-vworld-buildings','--folder',str(self.old)])
        with patch.object(app.filedialog,'askopenfilename',return_value='new.glb'):
            buttons['GLB 선택'].invoke()
        self.assertFalse(view.vworld_buildings.get())
        self.assertEqual(app.building_glb_args(view),['--building-glb','new.glb'])

    def test_new_generation_sources_parcel_picker_and_recent_open(self):
        def value(x):
            return SimpleNamespace(get=lambda:x)

        view = SimpleNamespace(pick=value('A'),elements_off=lambda:[],pad3d=value('80'),
                               shape3d=value('사각 여유(m)'),flat3d=value(False),photo3d=value(False),
                               regional=value(True),ramps3d=value(True),fast_view=value(False),
                               vworld_buildings=value(True),detail_mode=value('전체 상세'),run=Mock(return_value=False))
        with patch.object(app,'works',return_value=['A']),patch.object(app,'work_dir',return_value='work'):
            app.App.do_model(view)
            self.assertIn('--vworld-buildings',view.run.call_args.args[0])
            app.App.do_model(view,estimate=True)
            self.assertIn('--vworld-buildings',view.run.call_args.args[0])
            app.App.do_model(view,reopen=True)
            self.assertNotIn('--vworld-buildings',view.run.call_args.args[0])
        picker = SimpleNamespace(app=view,works=self.root,name=value('new'),radius=value('300'),
                                 x=0,y=0,reach=50,selected={'P'},lots={})
        with patch.object(parcel_ui.parcels,'selection',return_value=(None,None,None)), \
             patch.object(parcel_ui.parcels,'digest',return_value='selection'):
            parcel_ui.Picker.start(picker)
        args = view.run.call_args.args[0]
        self.assertIn('--vworld-buildings',args)
        self.assertNotIn('--building-glb',args)
        self.assertIn('--no-fast-view',args)
        self.assertEqual(args[args.index('--detail-mode')+1],'full')

    def test_preview_uses_stored_model_and_never_collects_geometry(self):
        __main__.main(['preview-vworld-buildings','--folder',str(self.old)])
        self.engine.preview.assert_called_once_with(json.loads(self.files['model.json']),self.env)
        self.engine.prepare.assert_not_called()
        self.assertEqual(set(self.root.iterdir()),{self.old})
        self.assertEqual(set(file.name for file in self.old.iterdir()),set(self.files))
        self.assertNotIn(self.secret,self.stdout.getvalue())

    def test_exclusive_flags_reopen_and_cost_query_do_not_fetch(self):
        args = ['model','--worksdir',str(self.root),'--pick','completed','--vworld-buildings']
        with redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            __main__.main([*args,'--building-glb','city.glb'])
        with self.assertRaisesRegex(SystemExit,'최근 SKP'):
            __main__.main(['--confirm-data-rights',*args,'--reopen'])
        source = self.old/'work.dxf'
        source.write_bytes(b'work')
        settings = SimpleNamespace(vworld_buildings=True)
        direct = cost_display.settings_fingerprint(settings,source,self.old)
        self.assertNotEqual(direct,cost_display.settings_fingerprint(SimpleNamespace(),source,self.old))
        with patch.object(__main__,'_works',return_value=['completed']), \
             patch.object(__main__,'_work_file_raw',return_value=source),patch.object(run,'execute') as execute:
            __main__.main([*args,'--estimate-cost'])
            execute.assert_not_called()
        self.engine.prepare.assert_not_called()
        self.engine.preview.assert_not_called()

    def test_replay_protects_original_and_only_publishes_verified_copy(self):
        with patch.object(run,'_application',return_value=('exe','template')), \
             patch.object(run,'_render',return_value=({'version':'2026','glbBuildings':{'applied':1}},None)), \
             patch.object(run,'_write_city_diagnostic'),patch.object(run,'_open_live') as opened:
            __main__.main(['--confirm-data-rights','apply-vworld-buildings','--folder',str(self.old),'--no-view'])
        opened.assert_not_called()
        self.engine.prepare.assert_called_once()
        model, env = self.engine.prepare.call_args.args
        self.assertEqual(model['buildings'],[{'id':'old'}])
        self.assertEqual(env,self.env)
        self.assertEqual({name:(self.old/name).read_bytes() for name in self.files},self.files)
        target, = set(self.root.iterdir())-{self.old}
        spec = json.loads((target/'input.json').read_bytes())
        self.assertEqual(spec['buildingGlb'],{'sha256':self.response['sha256'],'sourceType':'vworld'})
        self.assertNotIn('costSettingsFingerprint',spec)
        self.assertEqual(json.loads((target/'브이월드재생성.json').read_bytes())['reopened'],1)
        self.assertIn('© 브이월드',(target/'완료.txt').read_text(encoding='utf8'))
        for file in target.iterdir():
            self.assertNotIn(self.secret.encode(),file.read_bytes())

    def test_failed_query_does_not_create_copy_or_leak_key(self):
        with patch.object(run,'_application') as application:
            self.engine.prepare.side_effect = RuntimeError('https://service/?key='+self.secret)
            with self.assertRaises(ValueError) as failure:
                glb_replay.replay(self.old,None,vworld_buildings=True)
            self.assertNotIn(self.secret,str(failure.exception)+self.stdout.getvalue())
            self.engine.prepare.side_effect = None
            self.engine.prepare.return_value = {**self.response,'reason':self.secret}
            with self.assertRaisesRegex(ValueError,'검증하지 못'):
                glb_replay.replay(self.old,None,vworld_buildings=True)
        application.assert_not_called()
        self.assertEqual(self.engine.prepare.call_count,2)
        self.assertEqual(set(self.root.iterdir()),{self.old})

    def test_normal_generation_on_network_error_keeps_original_without_cost_prediction(self):
        self.engine.prepare.side_effect = OSError(self.secret)
        model = dict(source='시험',origin=[0,0,0],regional=False,spots=[],contours=[],omitted=[],
                     detail=dict(profiles=[],exits=[],trees=[]),buildings=[
                         {'id':'old','estimated':False,'clipped':False,'review':False}])
        args = SimpleNamespace(reopen=False,radius=100,margin=80,pick='A',flat=True,no_view=True,
                               vworld_buildings=True,cost_settings_fingerprint='same')
        report = dict(version='test',triangles=0,solid=1)
        history = dict(status='observed',changes=[])
        with patch.dict(sys.modules,{'build':SimpleNamespace(build=Mock(return_value=model))}), \
             patch.object(sys,'path',list(sys.path)),patch.object(run,'_application',return_value=('exe','template')), \
             patch.object(run,'_construction',return_value=(model,report,history)), \
             patch.object(run,'_cost_mode',return_value=report),patch.object(run,'_write_city_diagnostic'):
            run.execute(args,self.old,[box(-1,-1,1,1)],{'org':[0,0]})
        self.engine.prepare.assert_called_once()
        result, = (self.old/'대지모델링').iterdir()
        saved = json.loads((result/'model.json').read_bytes())
        self.assertEqual(saved['buildings'][0]['id'],'old')
        self.assertEqual(saved['glbBuildings']['items'],[])
        self.assertIsNone(json.loads((result/'input.json').read_bytes())['costSettingsFingerprint'])
        self.assertIn('기존 건물 유지',(result/'완료.txt').read_text(encoding='utf8'))
        for file in result.iterdir():
            self.assertNotIn(self.secret.encode(),file.read_bytes())

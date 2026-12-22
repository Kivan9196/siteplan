"""Rhino panel worker, entry points and publication of validated sibling runs."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,skipUnless
from unittest.mock import patch
from importlib.util import find_spec

from PIL import Image

from jijeokdo import __main__ as cli
from jijeokdo.site3d import auto_history as ah, rhino_session as session, rhino_export as export


@skipUnless(find_spec('rhino3dm'),'rhino3dm required')
class PanelTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/'현장'/'대지모델링'/'20261220'
        self.folder.mkdir(parents=True)
        self.source = self.folder/'model.json'
        tri = [[0.,0.,0.],[5.,0.,1.],[0.,5.,0.]]
        rest = [[5.,0.,1.,1.,1.],[5.,5.,1.,1.,0.],[0.,5.,0.,0.,0.]]
        self.data = dict(origin=[200000,500000,15],site=[tri+tri[:1]],siteArea=12.5,
                         nodes=[[0,0,0,0,1],*rest],triangles=[[0,1,3],[1,2,3]],
                         grading=dict(inside=[tri],area=12.5,outside=[rest]),
                         buildings=[dict(id='A',name='사업대지',target=True,base=0,height=5,
                                         loops=[[[0,0],[2,0],[2,2],[0,2]]])],
                         elements=['centre'],streets=dict(mark_rule={'yellow':[tri,tri]}))
        ah.store(self.folder,'model.json',self.data)
        ah.store(self.folder,'input.json',{'center':[200000,500000],'radius':80,'bounds':[0,0,1,1]})
        Image.new('RGB',(8,8),'silver').save(self.folder/'ground.png')
        self.req = dict(model=ah.file_hash(self.source),ground=ah.file_hash(self.folder/'ground.png'))
        self.enterContext(patch.dict(os.environ,ProgramFiles=str(self.root/'no-SketchUp')))

    def test_macro_launch(self):
        path = self.folder/session.MODEL
        args,env = session.launch_settings(self.root/'Rhino 8'/'Rhino.exe',path)
        self.assertIn(' /runscript="_-RunPythonScript (',args)
        self.assertTrue(args.endswith(')" "'+str(path)+'"'))
        self.assertEqual(env['SITEPLAN_R8_FILE'],str(path))
        self.assertTrue((Path(env['SITEPLAN_R8_ROOT'])/'jijeokdo/site3d/rhino_panel.py').is_file())

    def test_stale_input(self):
        self.source.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError,'입력'):
            session.process(self.folder,dict(self.req,action='preview'),self.root)
        self.assertFalse(list(self.root.rglob('*.3dm')))

    def test_version_change_creates_separate_graded_copy(self):
        import rhino3dm as rh
        from jijeokdo import rhino_versions
        from jijeokdo.site3d import rhino_auto
        with patch.dict(os.environ, SITEPLAN_3DM='7', SITEPLAN_RHINO=''):
            host = rhino_versions.resolve()
            if host and host['version'] < 7:
                self.skipTest('7 형식 저장에 필요한 Rhino 버전 미충족')
            first = rhino_auto.generate(self.folder,self.folder.parent.parent,[ah.RULE],level=15.6)
            self.assertEqual(rh.File3dm.ReadArchiveVersion(str(first)),70)
            before = ah.file_hash(first)
            inputs = ah.file_hash(self.folder/'input.json')
            self.assertTrue(session._matches(first))
            os.environ['SITEPLAN_3DM'] = '6'
            self.assertFalse(session._matches(first))
            with patch.object(export,'open_result') as show:
                second = session.open_panel(self.source)
                show.assert_called_once_with(second)
            self.assertNotEqual(first.parent,second.parent)
            self.assertTrue(session._matches(second))
            third = rhino_auto.rollback(first.parent)/session.MODEL
            for path in (second,third):
                doc = rh.File3dm.Read(str(path))
                self.assertEqual(doc.ArchiveVersion,60)
                self.assertEqual(json.loads(path.with_name('input.json').read_bytes())['output'],'rhino6')
                self.assertEqual(json.loads(doc.Strings.GetValue('siteplan','grade'))['level'],15.6)
            self.assertEqual(ah.file_hash(first),before)
            self.assertEqual(ah.file_hash(self.folder/'input.json'),inputs)

    def test_partial_preview(self):
        import rhino3dm as rh
        for outside in (True,False):
            work = self.root/str(outside)
            work.mkdir()
            reply = session.process(self.folder,dict(self.req,action='preview',level=15.8,outside=outside),work)
            self.assertEqual(reply['grade']['level'],15.8)
            doc = rh.File3dm.Read(str(work/'plan.3dm'))
            self.assertEqual(any(layer.Name.startswith('12_') for layer in doc.Layers),outside)
            self.assertTrue(all(part.Attributes.GetUserString('siteplan.plan') for part in doc.Objects))
            self.assertNotIn('geometry',reply['grade'])

    def test_existing_model_open_new_then_reuse(self):
        original = self.folder/session.MODEL
        original.write_bytes(b'legacy')
        with patch.object(export,'open_result') as show:
            cli.main(['rhino-panel','--model',str(self.source)])
            new = show.call_args.args[0]
            self.assertNotEqual(new.parent,self.folder)
            self.assertTrue(session._matches(new))
            self.assertEqual(original.read_bytes(),b'legacy')
            self.assertEqual(session.open_panel(new.with_name('model.json')),new)

    def test_correct_with_grade_and_cli_restore(self):
        import rhino3dm as rh
        info = session.process(self.folder,dict(self.req,action='info'),self.root)
        self.assertEqual(info['history']['counts']['eligible'],1)
        reply = session.process(self.folder,dict(self.req,action='correct',level=15.6,mode='wall'),self.root)
        self.assertEqual(reply['history']['counts']['applied'],1)
        new = Path(reply['path'])
        self.assertEqual(ah.file_hash(self.source),self.req['model'])
        with patch.object(export,'open_result') as show:
            cli.main(['rollback-auto','--folder',str(new.parent),'--rhino-only'])
            restored = show.call_args.args[0]
        self.assertNotEqual(restored,new)
        self.assertEqual(json.loads(restored.with_name('model.json').read_bytes()),self.data)
        for path in (new,restored):
            doc = rh.File3dm.Read(str(path))
            self.assertEqual(json.loads(doc.Strings.GetValue('siteplan','grade'))['level'],15.6)
            visibility = {layer.Name:layer.IsVisible for layer in doc.Layers}
            self.assertTrue(visibility['31_계획 평탄면'])
            self.assertFalse(visibility['05_대지내 기존건물'])
        self.assertFalse(list(self.root.rglob('*.skp')))

    def test_flat_with_corrections_only(self):
        ah.store(self.folder,'model.json',dict(self.data,flat=True))
        self.req['model'] = ah.file_hash(self.source)
        info = session.process(self.folder,dict(self.req,action='info'),self.root)
        self.assertIn('평지',info['reason'])
        self.assertEqual(info['history']['counts']['eligible'],1)
        with self.assertRaisesRegex(ValueError,'평지'):
            session.process(self.folder,dict(self.req,action='save',level=15.),self.root)
        self.assertFalse(list(self.root.rglob('*.3dm')))

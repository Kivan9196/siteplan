import io
import importlib.util
import json
import os
import sys
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from PIL import Image
from shapely.geometry import box

from jijeokdo import __main__, app, parcel_ui
from jijeokdo.site3d import glb_replay, rhino_export, run


class SelectionTest(TestCase):
    def test_mutually_exclusive(self):
        with redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            __main__.main(['model','--pick','A','--worksdir','.','--rhino','--rhino-only'])

    def test_both_entry_points_and_recent(self):
        def var(value):
            return SimpleNamespace(get=lambda:value)

        view = SimpleNamespace(pick=var('A'),elements_off=lambda:[],pad3d=var('80'),rhino=var(app.OUTPUT_FORMATS[1]),
                               shape3d=var('사각 여유(m)'),flat3d=var(False),photo3d=var(False),
                               regional=var(True),ramps3d=var(True),run=Mock(return_value=False))
        with patch.object(app,'works',return_value=['A']),patch.object(app,'work_dir',return_value='work'):
            app.App.do_model(view)
            app.App.do_model(view,reopen=True)
        with TemporaryDirectory() as tmp:
            picker = SimpleNamespace(app=view,works=Path(tmp),name=var('new'),radius=var('300'),
                                     x=0,y=0,reach=50,selected={'P'},lots={'P':({},box(0,0,50,50))})
            parcel_ui.Picker.start(picker)
        self.assertEqual(view.run.call_count,3)
        for call in view.run.call_args_list:
            args = call.args[0]
            self.assertIn('--rhino-only',args)
            self.assertNotIn('--rhino',args)
            self.assertNotIn('--vworld-buildings',args)
        self.assertIn('--reopen',view.run.call_args_list[1].args[0])

    def test_existing_input_dialog(self):
        view = SimpleNamespace(_can_run=lambda:True,rhino=SimpleNamespace(get=lambda:app.OUTPUT_FORMATS[1]),run=Mock())
        with patch.object(app.filedialog,'askopenfilename',return_value='model.json'):
            app.App.do_rhino(view)
        self.assertEqual(view.run.call_args.args[0],['rhino','--model','model.json'])


@skipUnless(importlib.util.find_spec('rhino3dm'),'rhino3dm required')
class DirectTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/'model.json'
        self.data = dict(origin=[200000,500000,13.5],nodes=[[0,0,0,0,1],[5,0,1,1,1],[5,5,2,1,0],[0,5,1,0,0]],
                         triangles=[[0,2,1],[0,2,3]],site=[[[0,0,0],[5,0,1],[5,5,2],[0,5,1],[0,0,0]]],
                         streets={'furniture':{'trees':[[4,1,.5]],'lights':[[3,2,.5,45,6]]}},
                         buildings=[dict(name='중정 건물',id='a',base=-1,height=12,target=False,
                                         loops=[[[0,0],[4,0],[4,4],[0,4]],[[1,1],[1,2],[2,2],[2,1]]])])
        self.source.write_text(json.dumps(self.data),encoding='utf8')
        Image.new('RGB',(12,12),'green').save(self.root/'ground.png')
        (self.root/'input.json').write_text(json.dumps(dict(center=[200000,500000],bounds=[0,0,1,1])))
        self.enterContext(patch.dict(os.environ,ProgramFiles=str(self.root/'empty')))
        for name in ['_application','_construction','_launch','_open_live','_render']:
            self.enterContext(patch.object(run,name,side_effect=AssertionError(name)))

    def test_native_geometry_offline(self):
        import rhino3dm as rh
        from jijeokdo import rhino_versions
        __main__.main(['rhino','--model',str(self.source)])
        path = self.root/'대지모델.3dm'
        saved = rh.File3dm.Read(str(path))
        self.assertEqual(saved.ArchiveVersion,10*rhino_versions.target())
        self.assertEqual(saved.Settings.ModelUnitSystem,rh.UnitSystem.Millimeters)
        parts = [ob for ob in saved.Objects if not ob.Attributes.IsInstanceDefinitionObject]
        building = next(ob for ob in parts if isinstance(ob.Geometry,rh.Extrusion))
        self.assertTrue(building.Geometry.IsSolid)
        self.assertEqual(building.Attributes.GetUserString('siteplan.id'),'a')
        self.assertEqual(building.Geometry.ProfileCount,2)
        self.assertEqual(tuple(building.Geometry.GetBoundingBox(True).Max),(4000,4000,11000))
        self.assertEqual(len(saved.InstanceDefinitions),2)
        self.assertEqual(len(saved.EmbeddedFiles),1)
        ground = next(ob.Geometry for ob in parts if saved.Layers[ob.Attributes.LayerIndex].Name=='01_현황지형')
        self.assertTrue(ground.IsSolid)
        self.assertEqual(len(ground.Faces),8)
        self.assertEqual(len(ground.TextureCoordinates),8)
        self.assertAlmostEqual(ground.GetBoundingBox(True).Min.Z,-300.)
        self.assertAlmostEqual(ground.GetBoundingBox(True).Max.Z,2000.)
        self.assertFalse(list(self.root.rglob('*.skp')))

    def test_downlevel_round_trip(self):
        from jijeokdo import rhino_versions
        import rhino3dm as rh
        verified = 0
        for version in (6,7,8):
            with self.subTest(version=version), patch.dict(os.environ, SITEPLAN_3DM=str(version), SITEPLAN_RHINO=''):
                host = rhino_versions.resolve()
                if host and host['version'] < version:
                    with self.assertRaises(ValueError):
                        rhino_export.export_model(self.source)
                    continue
                path = rhino_export.export_model(self.source)
                self.assertEqual(rhino_versions.archive(path),version)
                doc = rh.File3dm.Read(str(path))
                self.assertEqual(doc.Settings.ModelUnitSystem,rh.UnitSystem.Millimeters)
                self.assertEqual(len(doc.InstanceDefinitions),2)
                self.assertEqual(len(doc.EmbeddedFiles),1)
                self.assertEqual(bytes(next(iter(doc.EmbeddedFiles)).ToByteArray()),(self.root/'ground.png').read_bytes())
                building = next(obj.Geometry for obj in doc.Objects if isinstance(obj.Geometry,rh.Extrusion))
                self.assertTrue(building.IsSolid and building.IsValid)
                self.assertEqual(building.ProfileCount,2)
                self.assertEqual(tuple(building.GetBoundingBox(True).Max),(4000,4000,11000))
                with self.assertRaises(ValueError):
                    rhino_versions.check(doc, 6 if version!=6 else 8)
                verified += 1
        self.assertEqual(len(list(self.root.glob('*.3dm'))),verified)

    def test_generation_and_reopen_skip_sketchup(self):
        import shutil
        def build(spec,site,parcels):
            folder = Path(os.environ['SITEPLAN_SITE_RUN'])
            for name in ['model.json','ground.png']:
                shutil.copyfile(self.root/name,folder/name)
            return self.data
        args = SimpleNamespace(pick='A',radius=50,margin=30,flat=True,reopen=False,rhino_only=True,no_view=True)
        with patch.dict('sys.modules',build=SimpleNamespace(build=build)),patch('sys.path',list(sys.path)):
            path = run.execute(args,self.root,[box(0,0,5,5)],{'org':[0,0]})
        self.assertTrue(path.is_file())
        self.assertFalse(list(self.root.rglob('*.skp')))
        self.assertFalse((path.parent/'완료.txt').exists())
        args.reopen = True
        args.no_view = False
        with patch.object(rhino_export,'open_result') as show:
            self.assertEqual(run.execute(args,self.root),path)
            show.assert_called_once_with(path)

    def test_no_publish_on_bad_input_or_map_change(self):
        def change(source,staged):
            staged.write_bytes(b'test')
            source.with_name('ground.png').write_bytes(b'changed')
            return dict(objects=1)
        with patch.object(rhino_export,'_worker',side_effect=change),self.assertRaises(ValueError):
            rhino_export.export_model(self.source)
        self.source.write_text('{}')
        with self.assertRaises(ValueError):
            rhino_export.export_model(self.source)
        self.assertFalse(list(self.root.rglob('*.3dm')))

    def test_duplicate_file_and_hidden_elements(self):
        import rhino3dm as rh
        prev = self.root/'대지모델.3dm'
        prev.write_bytes(b'prior')
        self.data['elements'] = []
        self.data['glbBuildings'] = dict(status='applied',items=[dict(index=0,id='a',mesh='bad')])
        self.source.write_text(json.dumps(self.data))
        new = rhino_export.export_model(self.source)
        self.assertEqual(prev.read_bytes(),b'prior')
        saved = rh.File3dm.Read(str(new))
        self.assertEqual(len(saved.InstanceDefinitions),0)
        layers = {layer.Name:layer.IsVisible for layer in saved.Layers}
        self.assertTrue(layers['05_주변건물'])
        self.assertNotIn('29_건물상세_GLB',layers)

    def test_existing_detail_copy_needs_no_skp(self):
        import base64
        import struct
        import zlib
        with TemporaryDirectory() as tmp:
            import shutil
            old = Path(tmp)/'old'
            shutil.copytree(self.root,old)
            raw = struct.pack('<9f3I',0,0,0,1,0,0,0,1,0,0,1,2)
            item = dict(index=0,id='a',mesh=base64.b64encode(zlib.compress(raw)).decode(),
                        triangles=1,vertices=3,rgb=[32,56,78])
            prepared = dict(status='applied',sha256='test',items=[item])
            with patch.object(glb_replay,'prepare',return_value=prepared):
                new = glb_replay.replay(old,old/'optional.glb',no_view=True,rhino_only=True)
            self.assertTrue((new/'대지모델.3dm').is_file())
            self.assertFalse(list(Path(tmp).rglob('*.skp')))
            self.assertFalse(list(old.glob('*.3dm')))

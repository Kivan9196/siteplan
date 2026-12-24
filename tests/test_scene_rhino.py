"""Independent archive checks for projected and image-free Rhino sites."""
from contextlib import chdir, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PIL import Image

from jijeokdo.site3d import auto_history as ah, bodies, rhino_auto, rhino_export


@skipUnless(find_spec('rhino3dm'), 'rhino3dm required')
class SceneRhinoTest(TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / '대지모델링' / '시험'
        self.folder.mkdir(parents=True)
        self.source = self.folder / 'model.json'
        self.ground = self.folder / 'ground.png'
        raster = Image.new('RGB', (32, 32), '#D7D2C5')
        raster.paste('#626A73', (24, 0, 28, 32))
        raster.paste('#E3B23C', (2, 27, 4, 31))
        raster.save(self.ground)
        ring = [[0,0,0],[6,0,1],[6,6,1],[0,6,0],[0,0,0]]
        outer = [[6,0,1,.75,1],[8,0,1,1,1],[6,6,1,.75,0]]
        stripe = [[0,0,.01],[1,0,.01],[0,1,.01]]
        deck = [[6,0,5],[7,0,5],[6,1,5]]
        self.data = dict(
            origin=[200000.,500000.,12.], site=[ring], siteArea=36.,
            grading=dict(area=36, inside=[ring[:3],[ring[0],ring[2],ring[3]]], outside=[outer]),
            nodes=[[0,0,0,0,1],outer[0],outer[2],[0,6,0,0,0],outer[1]],
            triangles=[[0,1,2],[0,2,3],[1,4,2]],
            roadFootprint=[[[[6,0],[7,0],[7,6],[6,6]]]],
            greenFootprint=[[[[6.5,0],[7.5,0],[7.5,6],[6.5,6]]]],
            buildings=[dict(id='a', name='중정 건물', base=.5, height=7, target=False,
                            loops=[[[1,1],[4,1],[4,4],[1,4]],[[2,2],[2,3],[3,3],[3,2]]])],
            streets=dict(mark_rule={'yellow':[stripe]}, walk_hd=[stripe,deck],
                         supported_outputs=[dict(role='walk_hd', color=None, support='bridge', start=1, count=1)]))

    def prepare(self, mode):
        self.data.update(scene_mode=mode, scene=dict(mode=mode, groundSHA256=ah.file_hash(self.ground)))
        ah.store(self.folder, 'model.json', self.data)
        ah.store(self.folder, 'input.json', dict(name='지형 경계 시험', scene_mode=mode))

    def write(self, mode, version=8):
        import rhino3dm as rh
        from jijeokdo.site3d.rhino_direct import Site
        self.prepare(mode)
        target = self.root / f'{mode}{version}.3dm'
        with TemporaryDirectory() as tmp, chdir(tmp), patch(
                'jijeokdo.rhino_versions.target',return_value=version):
            stats = Site().write(self.source, target)
        doc = rh.File3dm.Read(str(target))
        self.assertEqual(doc.ArchiveVersion, 10*version)
        self.assertFalse(doc.CreatedBy or doc.LastEditedBy)
        raw = target.read_bytes().lower()
        for encoding in ('utf-8','utf-16-le'):
            self.assertNotIn(str(target.parent).encode(encoding).lower(),raw)
            self.assertNotIn(str(Path.home()).encode(encoding).lower(),raw)
        self.assertEqual(doc.Strings.GetValue('siteplan','sceneMode'), mode)
        solids = [o.Geometry for o in doc.Objects if isinstance(o.Geometry,rh.Extrusion)]
        self.assertEqual(len(solids), 1)
        self.assertTrue(solids[0].IsSolid)
        self.assertEqual(solids[0].ProfileCount, 2)
        self.assertEqual(stats['sceneMode'], mode)
        return doc

    def test_projection_inside_clipped_layers_and_archive(self):
        for version in (6,7,8):
            with self.subTest(version=version):
                doc = self.write('projection', version)
                self.assertEqual(len(doc.EmbeddedFiles), 1)
                image = next(iter(doc.EmbeddedFiles))
                self.assertEqual(bytes(image.ToByteArray()), self.ground.read_bytes())
                self.assertEqual(image.Filename, 'siteplan_'+ah.file_hash(self.ground)[:20]+'.png')
                seen, supports = set(), []
                for obj in doc.Objects:
                    attr, mesh = obj.Attributes, obj.Geometry
                    layer = doc.Layers[attr.LayerIndex].Name
                    if layer == bodies.WALK:
                        supports.append(attr.GetUserString('siteplan.supportId'))
                    self.assertNotEqual(layer, bodies.PAINT)
                    if layer not in bodies.GROUND:
                        continue
                    seen.add(layer)
                    texture = doc.Materials[attr.MaterialIndex].GetBitmapTexture()
                    self.assertEqual(texture.FileName, image.Filename)
                    self.assertTrue(texture.Enabled and mesh.IsSolid)
                    self.assertEqual(len(mesh.Vertices), len(mesh.TextureCoordinates))
                    for p, uv in zip(mesh.Vertices,mesh.TextureCoordinates):
                        self.assertAlmostEqual(uv.X, p.X/8000, places=6)
                        self.assertAlmostEqual(uv.Y, p.Y/6000, places=6)
                self.assertEqual(seen, {bodies.SITE,bodies.ROAD,bodies.BLOCK})
                self.assertEqual(supports, ['bridge'])

    def test_no_image_solid_ground_priority_and_edges(self):
        doc = self.write('geometry')
        self.assertEqual(len(doc.EmbeddedFiles), 0)
        self.assertFalse(any(mat.GetBitmapTexture() for mat in doc.Materials))
        seen, supports = {}, []
        for obj in doc.Objects:
            attr, mesh = obj.Attributes, obj.Geometry
            layer = attr.GetUserString('siteplan.body')
            if not layer:
                continue
            self.assertTrue(mesh.IsSolid)
            self.assertEqual(len(mesh.TextureCoordinates), 0)
            if layer == bodies.WALK:
                supports.append(attr.GetUserString('siteplan.supportId'))
            if layer in bodies.GROUND:
                seen[layer] = seen.get(layer,0) + float(attr.GetUserString('siteplan.areaM2'))
                self.assertEqual(attr.ObjectColor[:3], tuple(bytes.fromhex(bodies.PALETTE[layer])))
                if layer == bodies.ROAD:
                    # Wall normals must not shade the road cap at shared corners.
                    for i in range(int(attr.GetUserString('siteplan.upperFaces'))):
                        for v in (mesh.Faces[i].A, mesh.Faces[i].B, mesh.Faces[i].C):
                            self.assertGreater(mesh.Normals[v].Z,.999)
        self.assertEqual(set(seen),set(bodies.GROUND))
        self.assertAlmostEqual(sum(seen.values()), 42)
        self.assertAlmostEqual(seen[bodies.ROAD], 4.5)
        self.assertEqual(sorted(supports), ['bridge','ground'])

    def test_refuse_mismatched_pixels_or_uvs(self):
        from jijeokdo.site3d.rhino_direct import Site
        self.prepare('projection')
        Image.new('RGB',(16,16),'silver').save(self.ground)
        with self.assertRaisesRegex(ValueError, '원래 ground'):
            Site().write(self.source,self.root/'invalid.3dm')
        self.data['nodes'][0][3] = 1.1
        self.prepare('projection')
        with self.assertRaisesRegex(ValueError, '투영 이미지'):
            Site().write(self.source,self.root/'invalid.3dm')
        self.assertFalse((self.root/'invalid.3dm').exists())

    def test_no_author_or_source_path_in_new_untextured_files(self):
        for version in (6,7,8):
            with self.subTest(version=version):
                doc = self.write('geometry',version)
                self.assertEqual(len(doc.EmbeddedFiles),0)

    def test_preview_without_image(self):
        import rhino3dm as rh
        from jijeokdo.site3d import rhino_grade, rhino_direct
        self.prepare('geometry')
        writer = rhino_direct.Site()
        rhino_grade.draw(writer,self.data,rhino_grade.plan(self.data,12.7),self.ground)
        writer.finish(self.root/'plan.3dm','mm')
        preview = rh.File3dm.Read(str(self.root/'plan.3dm'))
        self.assertFalse(len(preview.EmbeddedFiles))
        self.assertFalse(any(m.GetBitmapTexture() for m in preview.Materials))

    def test_no_second_image_request_for_baked_input(self):
        self.prepare('projection')
        args = SimpleNamespace(reopen=True,no_view=True,photo=True,ortho='unused.tif')
        with patch('jijeokdo.site3d.ortho.receive',side_effect=AssertionError), \
                patch.object(rhino_export,'export_model',side_effect=AssertionError):
            rhino_export.direct_result(self.folder,dict(scene_mode='projection'),args)
        with self.assertRaisesRegex(ValueError, '다시 생성'):
            rhino_export.export_model(self.source,ortho='unused.tif')

    def test_baked_paint_correction_grade_and_rollback(self):
        import rhino3dm as rh
        self.data['streets']['mark_rule']['yellow'] *= 2
        self.prepare('projection')
        path = rhino_auto.generate(self.folder,self.root,[ah.RULE],level=12.6)
        record = json.loads((path.parent/rhino_auto.HISTORY).read_bytes())
        self.assertEqual(record['status'], 'applied', record['checks'])
        self.assertEqual(record['baseline']['paintFaces'], 2)
        self.assertEqual(record['result']['paintFaces'], 1)
        restored = rhino_auto.rollback(self.folder)
        self.assertEqual(json.loads((restored/'model.json').read_bytes()),self.data)
        for item in (path, restored/rhino_auto.MODEL):
            doc = rh.File3dm.Read(str(item))
            self.assertEqual(doc.Strings.GetValue('siteplan','sceneMode'),'projection')
            self.assertEqual(json.loads(doc.Strings.GetValue('siteplan','grade'))['level'],12.6)
            self.assertEqual(bytes(next(iter(doc.EmbeddedFiles)).ToByteArray()),self.ground.read_bytes())

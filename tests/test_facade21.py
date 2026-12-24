"""Synthetic colour targets exercise orientation and embedding, never real user photos."""
import base64
from contextlib import chdir
from copy import deepcopy
import csv
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, PngImagePlugin
import rhino3dm as rh

from jijeokdo.site3d import facade
from jijeokdo.site3d.rhino_direct import Site


class WallPhotos(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        img=Image.new('RGB',(128,128),'red')
        img.paste('blue',(0,64,128,128))
        img.paste('lime',(64,0,128,64))
        img.paste('white',(64,64,128,128))
        tags=PngImagePlugin.PngInfo()
        tags.add_text('metadata','not public')
        img.save(self.root/'front.png',pnginfo=tags)
        self.spec=dict(buildingId='sample',edge=0,image='front.png',credit='임시 색상 표적')
        self.roof=dict(buildingId='sample',roof=True,image='front.png')
        self.data=dict(scene_mode='projection',origin=[200000.,500000.,12.],
                       nodes=[[0,0,0,0,1],[12,0,0,1,1],[12,12,0,1,0],[0,12,0,0,0]],
                       triangles=[[0,1,2],[0,2,3]],site=[],
                       buildings=[dict(id='sample',name='=A1',target=False,height=9,base=1,
                           loops=[[[1,1],[10,1],[10,10],[1,10]],[[3,3],[3,7],[7,7],[7,3]]])])
        Image.new('RGB',(32,32),'gray').save(self.root/'ground.png')

    def prepare(self,*rows):
        return facade.prepare(self.root,self.data,list(rows),self.root)

    def render(self,ver):
        src=self.root/'model.json'
        src.write_text(json.dumps(self.data),encoding='utf8')
        dest=self.root/f'case-{ver}.3dm'
        with TemporaryDirectory() as work, chdir(work), patch('jijeokdo.rhino_versions.target',return_value=ver):
            stats=Site().write(src,dest)
        return rh.File3dm.Read(str(dest)),stats

    def test_saved_solid_photo_uv_and_courtyard_678(self):
        self.prepare(self.spec,self.roof)
        for v in (6,7,8):
            with self.subTest(version=v):
                doc,stats=self.render(v)
                self.assertEqual(stats['facadeFaces'],2)
                self.assertEqual(len(doc.EmbeddedFiles),2)
                solids=[o.Geometry for o in doc.Objects if isinstance(o.Geometry,rh.Extrusion)]
                self.assertEqual(len(solids),1)
                self.assertTrue(solids[0].IsSolid)
                self.assertEqual(solids[0].ProfileCount,2)
                by_id={o.Attributes.GetUserString('siteplan.photoIndex'):o.Geometry for o in doc.Objects
                       if doc.Layers[o.Attributes.LayerIndex].Name==facade.LAYER}
                wall=by_id['0']
                self.assertEqual([(t.X,t.Y) for t in wall.TextureCoordinates],[(0,0),(1,0),(1,1),(0,1)])
                self.assertTrue(all(abs(p.Y-990)<.01 for p in wall.Vertices))
                self.assertAlmostEqual(wall.Vertices[2].Z,10000,places=4)
                roof=by_id['1']
                area=0.
                for face in roof.Faces:
                    a,b,c=[roof.Vertices[face[i]] for i in range(3)]
                    area+=((b.X-a.X)*(c.Y-a.Y)-(c.X-a.X)*(b.Y-a.Y))*.5
                self.assertAlmostEqual(area/1e6,81-16)
                self.assertFalse(doc.CreatedBy or doc.LastEditedBy)

    def test_clockwise_wall_outside_and_index(self):
        self.data['buildings'][0]['loops'][0]=[[10,1],[1,1],[1,10],[10,10]]
        payload=self.prepare(self.spec)
        self.assertEqual(payload['items'][0]['plane'],[[1,1,1],[10,1,1],[1,1,10]])
        file=facade.write_index(self.root,self.data)
        with file.open(encoding='utf-8-sig',newline='') as fp:
            contents=list(csv.reader(fp))
        self.assertEqual(len(contents),5)
        self.assertEqual(contents[1][1],"'=A1")
        self.assertEqual(float(contents[1][3]),200001.)
        self.assertEqual(float(contents[1][9]),180.)

    def test_metadata_stripped_and_oblique_rectification(self):
        p=self.prepare(dict(self.spec,corners=[[20,5],[120,15],[110,126],[8,117]]))
        self.assertEqual(self.data['buildings'][0]['facade_source'],'photo')
        self.assertNotIn('front.png',json.dumps(p))
        self.assertNotIn(str(self.root),json.dumps(p))
        with Image.open(BytesIO(base64.b64decode(next(iter(p['images'].values()))))) as im:
            self.assertFalse(im.info)
            self.assertEqual(im.width,im.height)
            self.assertEqual(im.getpixel((5,5)), (255,0,0))
            self.assertEqual(im.getpixel((5,im.height-5)),(0,0,255))
            self.assertEqual(im.getpixel((im.width-5,5)),(0,255,0))
        self.prepare()
        self.assertEqual(self.data['buildings'][0]['facade_source'],'none')
        self.assertNotIn('facades',self.data)

    def test_reject_unavailable_targets_without_partial_write(self):
        before=deepcopy(self.data)
        for changes in [dict(buildingId='missing'),dict(edge=99),dict(edge=-1),dict(edge=False),
                        dict(roof=True),dict(corners=[[1,1],[1,1],[2,2],[3,3]])]:
            with self.assertRaises(ValueError):
                self.prepare(dict(self.spec,**changes))
        with self.assertRaisesRegex(ValueError,'같은 면'):
            self.prepare(self.spec,self.spec)
        self.assertEqual(before,self.data)
        for change in [dict(target=True),dict(clipped=True)]:
            self.data=deepcopy(before)
            self.data['buildings'][0].update(change)
            with self.assertRaises(ValueError):
                self.prepare(self.spec)
        self.data=deepcopy(before)
        self.data['buildings'].append(deepcopy(before['buildings'][0]))
        with self.assertRaises(ValueError):
            self.prepare(self.spec)

    def test_conflict_with_landmark_and_detail(self):
        self.data['landmarks']=[dict(kind='roof',buildingIds=['sample'])]
        with self.assertRaisesRegex(ValueError,'지붕'):
            self.prepare(self.roof)
        self.prepare(self.spec)
        self.data['landmarks'][0]['kind']='building'
        with self.assertRaisesRegex(ValueError,'상세'):
            self.prepare(self.spec)
        self.data.pop('landmarks')
        self.data['glbBuildings']=dict(items=[dict(id='sample')])
        with self.assertRaisesRegex(ValueError,'상세'):
            self.prepare(self.spec)

    def test_avoid_private_paths_and_corrupt_payload(self):
        for path in ('../front.png','/front.png','A:/front.png','image.png:extra.png','a.tiff','NUL.png'):
            with self.assertRaises(ValueError):
                self.prepare(dict(self.spec,image=path))
        with patch.object(facade,'MAX_TOTAL',8), self.assertRaises(ValueError):
            self.prepare(self.spec)
        payload=self.prepare(self.spec)
        sha=payload['items'][0]['sha256']
        payload['images'][sha]=base64.b64encode(b'substitute').decode('ascii')
        with self.assertRaisesRegex(ValueError,'지문'):
            facade._payload(self.data)

    def test_saved_frame_identity_and_geometry_replay(self):
        self.prepare(self.spec)
        self.data['buildings'][0]['height']+=1
        with self.assertRaisesRegex(ValueError,'대응면'):
            facade._payload(self.data)
        self.data['scene_mode']='geometry'
        doc,stats=self.render(8)
        self.assertFalse(len(doc.EmbeddedFiles))
        self.assertNotIn('facadeFaces',stats)
        with self.assertRaisesRegex(ValueError,'투영'):
            self.prepare(self.spec)

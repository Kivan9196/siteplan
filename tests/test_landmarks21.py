"""Exercise manual assignments independently of desktop application installs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import base64
import zlib

from jijeokdo import city_ui
from jijeokdo.site3d import landmarks as lm, city_detail as city


class Assignments(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))
        self.file=self.path/'shape.obj'
        self.file.write_text('v -5 -4 0\nv 5 -4 0\nv 5 4 0\nv -5 4 0\nv 0 0 12\n'
                             'usemtl RGB_012345\nf 4 3 2 1\nusemtl RGB_aabbcc\nf -5 -4 -1\n'
                             'f 2 3 5\nf 3 4 5\nf 4 1 5\n',encoding='utf8')
        self.b=dict(id='b',name='가상 경기장',height=12,base=1,loops=[[[-5,-4],[5,-4],[5,4],[-5,4]]])
        self.data=dict(buildings=[self.b],origin=[200000,500000,20],scene_mode='geometry',
                       nodes=[[-80,-80,0],[80,-80,0],[80,80,0],[-80,80,0]])
        self.row=dict(kind='building',buildingId='b',file=self.file.name,source='검증용')
        self.config=self.path/'test.json'

    def test_color_geometry_and_integrity(self):
        item,=lm.prepare(self.data,[self.row],self.path)
        self.assertEqual(item['bounds'],[-5,-4,1,5,4,13])
        self.assertEqual(item['triangles'],6)
        self.assertEqual(item['palette'],[[1,35,69],[170,187,204]])
        self.assertEqual(zlib.decompress(base64.b64decode(item['faceColors'])),bytes([0,0,1,1,1,1]))
        self.assertEqual(lm.hidden_ids(self.data),{'b'})
        self.assertEqual(next(city.identify(self.data))['status'],'OBJ')
        self.assertNotIn(str(self.path),str(item))
        self.assertEqual(self.b['height'],12)

    def test_roof_shape_limits(self):
        r=dict(kind='roof',buildingId='b',height=2,source='연습')
        for shape in ('parapet','box','gable'):
            row=dict(r,shape=shape,width=.25,size=[2,4],angle=32)
            item,=lm.prepare(self.data,[row],self.path)
            self.assertEqual((item['bounds'][2],item['bounds'][5]),(13,15))
            self.assertEqual(lm.hidden_ids(self.data),set())
            with self.assertRaises(ValueError):
                lm.prepare(self.data,[row,self.row],self.path)
        for invalid in [dict(shape='box',size=[2,25]),dict(shape='parapet',width=-1),dict(shape='gable',height=0)]:
            with self.assertRaises(ValueError):
                lm.prepare(self.data,[dict(r,**invalid)],self.path)

    def test_fixed_infrastructure_datum(self):
        r=dict(kind='infrastructure',file=self.file.name,source='가상')
        with self.assertRaises(ValueError):
            lm.prepare(self.data,[r],self.path)
        item,=lm.prepare(self.data,[dict(r,origin=[200025,500000,22])],self.path)
        self.assertEqual(item['bounds'],[20,-4,2,30,4,14])
        self.assertFalse(lm.hidden_ids(self.data))

    def test_assignment_barriers(self):
        for invalid in [dict(file='../shape.obj'),dict(offset=[3,5,0]),dict(offset=[0,0,5]),
                        dict(source=''),dict(buildingId='absent'),dict(angle=float('inf'))]:
            with self.assertRaises(ValueError):
                lm.prepare(self.data,[dict(self.row,**invalid)],self.path)
        for extra in [dict(glbBuildings=dict(items=[dict(id='b')])),
                      dict(buildings=[dict(self.b,target=True)]),dict(buildings=[dict(self.b,clipped=True)])]:
            with self.assertRaises(ValueError):
                lm.prepare(dict(self.data,**extra),[self.row],self.path)
        self.data['buildings'].append(dict(self.b,id='c',loops=[[[5,-4],[9,-4],[9,4],[5,4]]]))
        with self.assertRaisesRegex(ValueError,'침범'):
            lm.prepare(self.data,[dict(self.row,offset=[1,0,0])],self.path)

    def test_damaged_obj(self):
        for f in ['f 0 2 1','f 3 3 1','f 1 2 3 5','v nan 2 0']:
            self.file.write_text('v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 1 1\n'+f,encoding='utf8')
            with self.assertRaises(ValueError):
                lm.obj(self.file)

    def test_selection_and_release(self):
        app=SimpleNamespace(city_enabled=Mock(),scene_mode=Mock(),city_info=Mock())
        self.config.write_text(json.dumps(dict(version=1,facades=[{}])),encoding='utf8')
        city_ui.select(app,self.config)
        app.scene_mode.set.assert_called_once_with('projection')
        self.assertIn('--city-assets',city_ui.arguments(app))
        city_ui.reset(app)
        self.assertEqual(city_ui.arguments(app),['--city-detail'])
        app.city_enabled.get.return_value=False
        self.assertEqual(city_ui.arguments(app),['--no-city-detail'])
        self.config.write_text('{"unknown":1}',encoding='utf8')
        with self.assertRaises(ValueError):
            city_ui.select(app,self.config)

    def test_replay_disabled_preserves_solids(self):
        lm.prepare(self.data,[self.row],self.path)
        self.data['cityDetail']=dict(enabled=True)
        spec={'cityDetail':True}
        city.prepare(self.path,self.data,spec,SimpleNamespace(city_detail=False))
        self.assertNotIn('cityDetail',spec)
        self.assertFalse(city.active(self.data))
        self.assertFalse(city.attached(self.data))
        self.assertEqual(self.data['buildings'],[self.b])

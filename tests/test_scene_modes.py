import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from pyproj import Transformer

from jijeokdo.site3d import bodies, scene, scene_replay, cost_display


class Scenes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/'source'
        self.folder.mkdir()
        Image.new('L',(128,128),0).save(self.folder/'land.png')
        self.spec = dict(center=[200000,500000],bounds=[199950,499950,200050,500050],radius=None)
        geo = Transformer.from_crs(5186,3857,always_xy=True)
        left,bottom,right,top = geo.transform_bounds(*self.spec['bounds'])
        nodes = []
        for x,y in [(-50,-50),(50,-50),(50,50),(-50,50)]:
            east,north = geo.transform(x+200000,y+500000)
            nodes.append([x,y,x*.02,(east-left)/(right-left),(top-north)/(top-bottom)])
        face = [[-20,-4,0],[20,-4,0],[0,4,0]]
        elevated = [[-30,20,5],[30,20,5],[0,40,5]]
        self.data = dict(origin=[200000,500000,0],site=[],grading={},buildings=[],
                         nodes=nodes,triangles=[[0,1,2],[0,2,3]],
                         streets=dict(walk_rule=[face],mark_hd={'yellow':[face,elevated]},
                            supported_outputs=[dict(role='mark_hd',color='yellow',start=1,count=1,support='deck1')]))
        self.args = SimpleNamespace(folder=self.folder,scene_mode='projection',rhino_only=True,no_view=True)
        for name,value in [('model',self.data),('input',self.spec)]:
            (self.folder/(name+'.json')).write_text(json.dumps(value),encoding='utf8')

    def tif(self, filename, west=199950):
        import rasterio
        from rasterio.transform import from_origin
        path = self.folder/filename
        with rasterio.open(path,'w',driver='GTiff',width=100,height=100,count=3,dtype='uint8',
                           crs='EPSG:5186',transform=from_origin(west,500050,1,1)) as f:
            rgb = np.zeros((3,100,100),'uint8')
            rgb[0,:50,:] = 200
            rgb[2,50:,:] = 200
            f.write(rgb)
        return path

    def test_geometry_split_including_holes_preserves_surface(self):
        d = self.data
        d['scene_mode']='geometry'
        d['roadFootprint']=[[[[-10,-50],[10,-50],[10,50],[-10,50]]]]
        d['greenFootprint']=[[[[-40,-40],[40,-40],[40,40],[-40,40]],
                             [[20,-10],[30,-10],[30,10],[20,10]]]]
        d['site']=[[[0,0],[15,0],[15,10],[0,10],[0,0]]]
        totals={}
        for body in bodies.terrain(d):
            layer=body['layer']
            totals[layer]=totals.get(layer,0)+body['area']
            self.assertEqual(bodies.PALETTE[layer],body['color'])
            self.assertGreater(body['depth'],0)
            for x,y,z,*_ in body['p'][:len(body['p'])//2]:
                self.assertAlmostEqual(z,.02*x,places=6)
        self.assertAlmostEqual(sum(totals.values()),10000)
        self.assertAlmostEqual(totals[bodies.SITE],150)
        self.assertAlmostEqual(totals[bodies.ROAD],1900)
        self.assertAlmostEqual(totals[bodies.GREEN],4550)

    def test_ground_only_baked_and_reversible(self):
        original=json.dumps(self.data['streets'])
        previous=list(bodies.features(self.data))
        info=scene.prepare(self.folder,self.data,self.spec,'projection')
        self.assertEqual(info['baked'],{'walk':1,'paint':1})
        self.assertEqual([b['support'] for b in bodies.features(self.data)],['deck1'])
        self.assertEqual(json.dumps(self.data['streets']),original)
        with Image.open(self.folder/'ground.png') as material:
            self.assertEqual(material.getpixel((1024,1024)),(227,178,60))
        scene.prepare(self.folder,self.data,self.spec,'geometry')
        self.assertEqual(previous,list(bodies.features(self.data)))
        self.assertNotIn('groundSHA256',self.data['scene'])
        with Image.open(self.folder/'ground.png') as im:
            self.assertEqual(im.size,(1,1))

    def test_geo_north_no_flip_and_partial_fallback(self):
        path=self.tif('workspace-local.tif',200000)
        info=scene.prepare(self.folder,self.data,self.spec,'projection',[path])
        self.assertAlmostEqual(info['orthoPercent'],50,delta=.15)
        with Image.open(self.folder/'ground.png') as im:
            self.assertGreater(im.getpixel((1500,300))[0],180)
            self.assertGreater(im.getpixel((1500,1700))[2],180)
            self.assertGreater(min(im.getpixel((300,300))),150)
        self.assertNotIn(path.name,json.dumps(info))
        self.assertNotIn(str(path),(self.folder/'input.json').read_text('utf8'))

    def test_misalignment_refused(self):
        with self.assertRaisesRegex(ValueError,'유효 픽셀'):
            scene.prepare(self.folder,self.data,self.spec,'projection',[self.tif('elsewhere.tif',300000)])
        self.assertFalse((self.folder/'ground.png').exists())
        self.data['nodes'][1][4]-=.05
        with self.assertRaisesRegex(ValueError,'좌표'):
            scene.prepare(self.folder,self.data,self.spec,'projection')

    def test_cannot_mix_image_sources(self):
        for option in [dict(scene_mode='geometry',ortho=['one.tif']),
                       dict(scene_mode='projection',live_photo=True),dict(scene_mode='unknown')]:
            with self.assertRaises(ValueError):
                scene.mode_for(SimpleNamespace(**option))
        self.assertEqual(scene.mode_for(SimpleNamespace()),'legacy')

    def test_cache_binds_mode_and_file_contents(self):
        with patch('jijeokdo.sketchup_versions.resolve',return_value={}):
            def fingerprint():
                return cost_display.settings_fingerprint(self.args,self.folder/'input.json',self.folder)
            first=fingerprint()
            self.args.scene_mode='geometry'
            second=fingerprint()
            self.args.scene_mode='projection'
            path=self.tif('input.tif')
            self.args.ortho=[path]
            third=fingerprint()
            path.write_bytes(path.read_bytes()+b'x')
            self.assertEqual(len({first,second,third,fingerprint()}),4)

    def test_offline_failure_leaves_no_partial_result(self):
        before=scene_replay._hashes(self.folder)
        with patch('jijeokdo.site3d.rhino_export.export_model',side_effect=ValueError('failed')):
            with self.assertRaisesRegex(ValueError,'failed'):
                scene_replay.replay(self.args)
        self.assertEqual(before,scene_replay._hashes(self.folder))
        self.assertEqual(list(self.folder.parent.iterdir()),[self.folder])

    def test_export_race_holds_sibling(self):
        def change(path):
            (self.folder/'input.json').write_text('{}',encoding='utf8')
            out=path.parent/'test.3dm'
            out.write_bytes(b'3dm')
            return out
        self.args.scene_mode='geometry'
        with patch('jijeokdo.site3d.rhino_export.export_model',side_effect=change):
            with self.assertRaisesRegex(ValueError,'원본 결과'):
                scene_replay.replay(self.args)
        self.assertEqual(list(self.folder.parent.iterdir()),[self.folder])

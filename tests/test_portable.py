import json
import tempfile
import unittest
from pathlib import Path
from PIL import Image
import numpy as np
from jijeokdo.site3d.portable import patches,prepare


class Portable(unittest.TestCase):
    data = dict(nodes=[[0,0],[100,0],[100,100],[0,100]],origin=[200000,550000,0],
                triangles=[[0,1,2],[0,2,3]])

    def test_limits(self):
        items = list(patches(self.data,.001))
        self.assertEqual(sorted(i for p in items for i in p['ids']),[0,1])
        for p in items:
            self.assertLessEqual(max(p['size']),2048)
            self.assertTrue(p['x']<0 and p['y']>100)

    def test_adjacent_sheets(self):
        import rasterio
        from rasterio.transform import from_origin
        with tempfile.TemporaryDirectory() as root:
            f = Path(root)
            (f/'model.json').write_text(json.dumps(self.data))
            (f/'input.json').write_text(json.dumps(dict(bounds=[200000,550000,200100,550100])))
            Image.new('RGB',(100,100)).save(f/'ground.png')
            files = []
            for i in range(3):
                files.append(f/f'{i}.tif')
                with rasterio.open(files[-1],'w',driver='GTiff',count=3,dtype='uint8',
                                   width=50,height=100,crs=5186,
                                   transform=from_origin(200000+[0,50,500][i],550100,1,1)) as dst:
                    arr = np.zeros((3,100,50),dtype='uint8')
                    arr[i] = 255
                    dst.write(arr)
            prepare(f,files[:2],f)
            with Image.open(f/'0.jpg') as im:
                self.assertGreater(im.getpixel((20,50))[0],240)
                self.assertGreater(im.getpixel((75,50))[1],240)
            with self.assertRaises(ValueError):
                prepare(f,files[2:],f)

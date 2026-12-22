import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from jijeokdo.site3d import ortho


class Ortho(unittest.TestCase):
    def test_circle(self):
        spec = dict(center=[211593.65,550429.05],radius=1500,bounds=[210093,548929,213093,551929])
        self.assertEqual(ortho.sheets(spec),['37705075','37705076','37705085','37705086'])

    @patch.object(ortho.requests,'get')
    def test_prices(self,get):
        def row(year,price):
            return dict(map5000Nu='123',fileForma='TIF',mapPrice=price,zoneYy=str(year))
        get.return_value.json.return_value = dict(ortMapList=[row(2024,0),row(2026,5),row(2025,0)])
        self.assertEqual(ortho.query('123','11110')['zoneYy'],'2025')

    def test_project(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            (p/'outside.tif').touch()
            directory = p/'정사영상'
            directory.mkdir()
            with ZipFile(directory/'s.zip','w') as z:
                for filename in ('../bad.tif','test.txt','sheet/img.TIF'):
                    z.writestr(filename,'test')
            self.assertEqual(len(ortho.sources(directory)),1)
            self.assertTrue(ortho.sources(directory)[0].endswith('sheet/img.TIF'))

    @patch.object(ortho,'sheets',return_value=['12345678'])
    @patch.object(ortho,'catalogue',return_value=[dict(map5000Nu='12345678')])
    @patch.object(ortho.time,'sleep')
    def test_receipt(self,sleep,cat,sheets):
        with tempfile.TemporaryDirectory() as root:
            f = Path(root)/'대지모델링'/'run'
            f.mkdir(parents=True)
            d = Path(root)/'정사영상'
            d.mkdir()
            (d/'old12345678.tif').touch()
            new = d/'new12345678.tif'
            def add(*args):
                new.write_bytes(b'image')
                return True
            with patch.object(ortho,'application',side_effect=add):
                self.assertEqual(ortho.receive(f,{},True,1),[str(new)])
            cat.reset_mock()
            self.assertEqual(len(ortho.receive(f,{})),2)
            cat.assert_not_called()

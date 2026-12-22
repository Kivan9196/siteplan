import importlib.util
import io
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image


class ImageryCostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1]/'jijeokdo'/'site3d'/'imagery.py'
        spec = importlib.util.spec_from_file_location('cost_test_imagery',source)
        cls.imagery = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {
            'site_data':SimpleNamespace(configure=None,vworld=None),
            'build':SimpleNamespace(WEST=0,SOUTH=0,EAST=0,NORTH=0,WIDTH=0,HEIGHT=0),
        }):
            spec.loader.exec_module(cls.imagery)

    def test_tile_placements_preserve_the_same_pixels(self):
        coords = [(10+x,20+y) for y in range(3) for x in range(2)]
        def retrieve(pair):
            return Image.new('RGB',(256,256),(pair[0],pair[1],40))
        with Image.new('RGB',(512,768)) as expected, Image.new('RGB',(512,768)) as actual:
            for x,y in coords:
                with retrieve((x,y)) as tile:
                    expected.paste(tile,((x-10)*256,(y-20)*256))
            self.imagery.paste_tiles(actual,coords,retrieve,10,20)
            self.assertEqual(actual.tobytes(),expected.tobytes())

    def test_same_and_different_overviews_keep_bgra_header_and_rows(self):
        with Image.new('RGB',(2,2),(12,34,56)) as image, Image.new('RGB',(2,2),(67,90,12)) as alternate:
            for overview in (image,alternate):
                output = io.BytesIO()
                self.imagery.write_frames(output,image,overview)
                expected = (struct.pack('<II',2,2) + overview.convert('RGBA').tobytes('raw','BGRA',0,-1)
                            + image.convert('RGBA').tobytes('raw','BGRA',0,-1))
                self.assertEqual(output.getvalue(),expected)

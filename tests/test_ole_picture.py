import io
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import ezdxf
from PIL import Image

from jijeokdo import ole_picture as pic, shot3d


class Pictures(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.img=self.folder/'photo.png'
        self.original=Image.new('RGB',(91,75),(17,46,94))
        self.original.putpixel((21,1),(247,84,13))
        self.original.save(self.img)
        self.item=dict(path=self.img,layer='0',box=(-90,3,92,153),max_px=0)

    def test_compass_ignores_site_rotation(self):
        for rotation in (-29.3,0,76,131.6):
            heads=shot3d.headings(rotation,'compass')
            self.assertEqual([shot3d.wind(x+180) for x in heads],list('동서남북'))

    def test_bottom_up_dib_and_pixel_colour(self):
        with Image.open(io.BytesIO(pic.bitmap(self.original))) as im:
            self.assertEqual(im.convert('RGB').tobytes(),self.original.tobytes())

    def test_tiles_cover_exact_bounds_without_gaps(self):
        tiles=list(pic.tiles(self.img,self.item['box'],0,40))
        self.assertEqual(len(tiles),6)
        self.assertEqual(sum((r-l)*(t-b) for _,(l,b,r,t) in tiles),182*150)
        self.assertEqual(tiles[0][1],(-90,79,-30,153))
        self.assertEqual(tiles[-1][1],(30,3,92,79))
        self.assertEqual(tiles[0][0].getpixel((21,1)),(247,84,13))

    @skipUnless(os.name=='nt','Windows structured storage')
    def test_no_images_required_after_reopening(self):
        doc=ezdxf.new('R2018')
        pic.insert(doc,[self.item])
        self.img.unlink()
        target=self.folder/'alone.dxf'
        doc.saveas(target)
        loaded=ezdxf.readfile(target)
        self.assertFalse(loaded.audit().errors)
        m=loaded.modelspace()
        self.assertFalse(m.query('IMAGE'))
        ole,=m.query('OLE2FRAME')
        self.assertEqual(ole.acdb_ole2frame.get_first_value(71),3)
        buf=ole.binary_data()
        self.assertEqual(buf[128:136],pic.CFB)
        self.assertEqual(struct.unpack_from('<I',buf,124)[0],len(buf)-128)
        self.assertIn(pic.STATIC_DIB,buf)
        self.assertIn(pic.bitmap(self.original),buf)
        self.assertEqual(tuple(ole.bbox().extmax),(92,153,0))
        self.assertEqual(dict(m.get_redraw_order())[ole.dxf.handle],'1')

    def test_partial_write_is_rolled_back(self):
        doc=ezdxf.new()
        with patch.object(pic,'payload',side_effect=[b'one',OSError('disk')]):
            with self.assertRaises(OSError):
                pic.insert(doc,[self.item,self.item])
        self.assertFalse(doc.modelspace().query('OLE2FRAME'))

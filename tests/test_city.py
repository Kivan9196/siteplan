from pathlib import Path
import tempfile
import unittest

from PIL import Image
from shapely.geometry import box
from jijeokdo.site3d.city import LandMap,context,land_code


class CityTests(unittest.TestCase):
    def test_land_codes(self):
        self.assertEqual(land_code('17-6도'),1)
        self.assertNotEqual(land_code('4천'),2)
        self.assertEqual(land_code('57 공 '),4)

    def test_water_and_voids(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            background = LandMap(100,lambda x,y:(x/100,y/100))
            background.polygon(box(0,0,100,100),3)
            background.polygon(box(10,10,90,90).difference(box(20,20,80,80)),1)
            background.finish({'water':[box(12,12,16,16)]},box(50,50,60,60),[],[0,0],folder)
            with Image.open(folder/'land.png') as im:
                self.assertEqual([im.getpixel(p) for p in [(14,14),(11,11),(45,45),(55,55)]],[2,1,3,7])

    def test_distinct_plan_layers(self):
        def source(key):
            if key.endswith('151'):
                raise ValueError()
            yield 1,{'lcl_nam':'공원'},box(-1,-1,1,1)
            yield 2,{'lcl_nam':'광장'},box(1,1,2,2)
        result,warnings = context(source,box(0,0,3,3))
        self.assertEqual(len(warnings),1)
        self.assertEqual(sum(p.area for p in result['parks']),1)
        self.assertEqual(sum(p.area for p in result['water']),2)
        self.assertEqual(result['plans'],[])

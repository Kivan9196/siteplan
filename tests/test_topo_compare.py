"""Ensure the comparison is separate, planar, unshifted and reloadable."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from shapely.geometry import box
from jijeokdo import __main__ as cli, draw, topo, topo_compare as tc


class CompareTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = cli.load_cfg()
        self.out = draw.new_doc(self.cfg)
        self.origin = (185000,550000)
        self.area = (-10000,-10000,10000,10000)
        self.cmp = tc.Comparison(self.origin,self.origin,self.area)
        self.site = box(-4000,-3000,2000,3000)
        self.lots = [({'JIBUN':'1'},self.site)]
        self.raw = ezdxf.new()
        self.ms = self.raw.modelspace()

    def load(self):
        self.raw.saveas(self.root/'tile.dxf')
        return topo.load(str(self.root),self.origin,self.origin,comparison=self.cmp)

    def place(self):
        return self.cmp.place(self.out,self.lots,self.site,self.cfg,-15000,1600)

    def test_sheet_without_heights_and_y_offset(self):
        self.ms.add_lwpolyline([(184999,450000),(185003,450000),(185003,450002)],
                               close=True,dxfattribs={'layer':'B0014111'})
        self.ms.add_line((184970,450005),(185020,450005),dxfattribs={'layer':'A0013115'})
        self.ms.add_line((184970,450003),(185020,450003),dxfattribs={'layer':'H003'})
        self.assertIsNone(self.load())
        self.assertEqual(len(self.cmp.lines),2)
        self.assertLess(self.place(),-35000)
        path=self.root/'result.dxf'
        self.out.saveas(path)
        doc=ezdxf.readfile(path)
        self.assertFalse(doc.audit().has_errors)
        refs = {ref.dxf.name:ref for ref in doc.modelspace().query('INSERT')}
        self.assertEqual(refs[tc.TOPO].dxf.insert,refs[tc.MAP].dxf.insert)
        self.assertEqual(refs[tc.TOPO].dxf.layer,tc.SURVEY)
        self.assertNotEqual(refs[tc.TOPO].dxf.layer,refs[tc.MAP].dxf.layer)
        data = {e.dxf.layer:e for e in doc.blocks[tc.TOPO]}
        self.assertEqual(len(data),2)
        self.assertTrue(data[tc.CATEGORIES['B'][0]].closed)
        self.assertEqual(tuple(data[tc.CATEGORIES['B'][0]].get_points('xy')[0]),(-1000,0))
        self.assertEqual(list(map(tuple,data[tc.CATEGORIES['A'][0]].get_points('xy'))),
                         [(-10000,5000),(10000,5000)])

    def test_elevation_map_unchanged_and_overlay_is_independent(self):
        self.ms.add_line((185000,550000,15),(185005,550005,15),dxfattribs={'layer':'F001'})
        self.ms.add_point((185000,550001,11.25),dxfattribs={'layer':'F002'})
        self.ms.add_circle((185000,550000),1,dxfattribs={'layer':'C012'})
        t=self.load()
        self.assertEqual(t,topo.load(str(self.root),self.origin,self.origin))
        self.assertEqual(t['spots'],[(0,1000,11.25)])
        t['spots']=[]
        self.assertEqual(len(self.cmp.spots),1)
        self.place()
        self.assertEqual(len(self.out.blocks[tc.TOPO].query('TEXT')),1)
        self.assertEqual(len(self.out.blocks[tc.TOPO].query('LWPOLYLINE')),2)

    def test_no_empty_comparison_or_reserved_space(self):
        self.ms.add_line((188000,550000),(188004,550005),dxfattribs={'layer':'A001'})
        self.load()
        self.assertEqual(self.place(),-15000)
        self.assertNotIn(tc.TOPO,self.out.blocks)
        self.assertNotIn(tc.SURVEY,self.out.layers)

    def test_switch_off_by_default_for_cli(self):
        with patch.object(cli,'cmd_build') as build:
            cli.main(['build'])
            self.assertFalse(build.call_args.args[0].compare_topo)
            cli.main(['build','--compare-topo'])
            self.assertTrue(build.call_args.args[0].compare_topo)

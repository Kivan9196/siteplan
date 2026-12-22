"""Blank editable sample and its use with the normal DXF output path."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ezdxf
import yaml
from ezdxf.xclip import XClip
from shapely.geometry import box
from jijeokdo import preferences as prefs, templates as sheet, draw


class SampleSheetTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        local=patch.object(prefs,'directory',return_value=self.folder)
        local.start()
        self.addCleanup(local.stop)
        self.cfg=yaml.safe_load((prefs.ROOT/'config/default.yaml').read_text('utf8'))

    def test_private_profile_is_never_used(self):
        with patch.object(prefs,'current',side_effect=AssertionError),patch.object(draw,'import_sheet_blocks',side_effect=AssertionError):
            one=sheet.sample()
            data=one.read_bytes()
            two=sheet.sample()
        self.assertNotEqual(one,two)
        self.assertEqual(data,one.read_bytes())
        doc=ezdxf.readfile(one)
        self.assertEqual(doc.units,4)
        self.assertEqual({b.name for b in doc.blocks if not b.name.startswith('*')},
                         {sheet.BUILTIN,sheet.NORTH})
        self.assertEqual({b.dxf.name for b in doc.styles},{'Standard','SHEET_TITLE','SHEET_TEXT'})
        self.assertEqual({b.dxf.name for b in doc.layers},
                         {'0','Defpoints','SHEET_LINE','SHEET_PAGE','SHEET_LABEL','SHEET_NORTH','SHEET_SHADE'})
        self.assertEqual(len(doc.modelspace().query('INSERT')),2)
        self.assertFalse(any(x.dxftype() in ('IMAGE','IMAGEDEF','OLE2FRAME','UNDERLAY','ACAD_PROXY_ENTITY')
                             for x in doc.entitydb.values() if x.is_alive))
        self.assertNotIn(b':\\',data)
        self.assertNotIn(b'LOGO',data.upper())
        self.assertFalse(doc.audit().has_errors)

    def test_public_frame_preserves_map_and_editable_fields(self):
        doc=ezdxf.readfile(sheet.sample())
        b=doc.blocks.get(sheet.BUILTIN)
        self.assertFalse(list(b.query('INSERT')))
        self.assertEqual([x.dxf.text for x in b.query('TEXT')],['도면명','축척','도면번호'])
        self.assertEqual([x.dxf.tag for x in b.query('ATTDEF')],list(sheet.TAGS))
        self.assertEqual([tuple(x[:2]) for x in b[0].get_points('xy')],
                         [(0,0),(840,0),(840,594),(0,594)])
        fields={e.dxf.tag:e.dxf.insert for e in b.query('ATTDEF')}
        self.assertGreater(fields['PROJECT'].y,538)
        self.assertTrue(all(0<fields[tag].y<42 for tag in ('PAGE','SCALE','DWGTITLE')))
        self.assertEqual([tuple(p) for p in b[1].get_points('xy')],
                         [(34,42.621),(820,42.621),(820,538),(34,538)])
        self.assertFalse(list(b.query('SOLID')))
        self.assertEqual(len(doc.blocks.get(sheet.NORTH).query('CIRCLE')),1)
        from ezdxf import bbox
        area=bbox.extents(doc.modelspace())
        self.assertEqual(tuple(area.extmin),(0.,0.,0.))
        self.assertEqual(tuple(area.extmax),(840.,594.,0.))

    def test_previous_profile_and_sample_do_not_restore_side_inserts(self):
        path=sheet.sample()
        old=ezdxf.readfile(path)
        sides=[['HEIGHT_'+n,x] for n,x in zip(('050','060','070','080','100'),(-27,-24,-21,-18,-15))]
        for name,x in sides:
            old.blocks.new(name).add_line((0,0),(0,115))
            old.modelspace().add_blockref(name,(x,7.231))
        old.saveas(path)
        before=path.read_bytes()
        sh=self.cfg['sheet']
        sh.update(side_blocks=sides,side_dy=7.231)
        sheet.configure(self.cfg,prefs.defaults())
        self.assertEqual(sh['side_blocks'],[])
        profile=prefs.validate(dict(template=str(path),block=sheet.BUILTIN,north=sheet.NORTH))
        doc=ezdxf.readfile(sheet.proof(profile))
        self.assertFalse(any(name in doc.blocks for name,_ in sides))
        self.assertEqual(len(doc.modelspace().query('INSERT')),3)
        self.assertEqual(before,path.read_bytes())

    def test_sample_can_be_opened_as_custom_dxf(self):
        path=sheet.sample()
        before=path.read_bytes()
        profile=prefs.validate(dict(template=str(path),block=sheet.BUILTIN,north=sheet.NORTH))
        doc=ezdxf.readfile(sheet.proof(profile))
        self.assertEqual(len(doc.modelspace().query('INSERT')),3)
        self.assertEqual(before,path.read_bytes())
        self.assertFalse(doc.audit().has_errors)

    def test_existing_default_settings_keep_print_area(self):
        sh=self.cfg['sheet']
        sh.update(north_at=[23,25],side_blocks=[],side_dy=0)
        sheet.configure(self.cfg,prefs.defaults())
        self.assertEqual(sh['north_at'],[36.,36.])
        self.assertEqual(len(sh['side_blocks']),0)
        self.assertEqual(sh['frame_mm'],[34,42.621,820,538])

    def test_field_replacement_scale_and_clipping(self):
        doc=draw.new_doc(self.cfg)
        sheet.apply(doc,self.cfg)
        doc.blocks.new('JIJEOK_MAP').add_line((-50,0),(50,0))
        values=dict(PROJECT='연습 대지',DWGTITLE='대지 현황',PAGE='12',SCALE='1/500')
        draw.place_sheet(doc,self.cfg,box(-2,-2,2,2),250,12,(0,0),values,[],(0,0))
        path=self.folder/'view.dxf'
        doc.saveas(path)
        current=ezdxf.readfile(path)
        refs={a.dxf.name:a for a in current.modelspace().query('INSERT')}
        self.assertEqual({a.dxf.tag:a.dxf.text for a in refs[sheet.BUILTIN].attribs},values)
        self.assertTrue(XClip(refs['JIJEOK_MAP']).has_clipping_path)
        self.assertAlmostEqual(refs[sheet.NORTH].dxf.rotation,12.)
        self.assertEqual(refs[sheet.NORTH].dxf.insert.xy,(17500,125500))
        self.assertEqual(set(refs),{sheet.BUILTIN,sheet.NORTH,'JIJEOK_MAP'})
        self.assertFalse(current.audit().has_errors)

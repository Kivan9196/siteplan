"""CAD/ODA selection tests. No CAD process or installed converter is launched."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ezdxf
from PIL import Image

from jijeokdo import cad_versions as cad, draw, embed, installed
from jijeokdo.site3d import export_cad, section_draw


class Versions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = []
        for p in [patch.dict(os.environ, SITEPLAN_CAD='', SITEPLAN_DWG='', SITEPLAN_ODA=''),
                  patch.object(installed, 'candidates', return_value=self.paths)]:
            p.start()
            self.addCleanup(p.stop)

    def fake(self, path):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
        self.paths.append(p)
        return p

    def test_release_families(self):
        for name, year, fmt in [
                ('AutoCAD 2009/acad.exe', 2009, ''),
                ('AutoCAD 2010/acad.exe', 2010, 'ACAD2010'),
                ('AutoCAD LT 2012/acadlt.exe', 2012, 'ACAD2010'),
                ('AutoCAD 2013/acad.exe', 2013, 'ACAD2013'),
                ('AutoCAD LT 2017/acadlt.exe', 2017, 'ACAD2013'),
                ('AutoCAD 2018/acad.exe', 2018, 'ACAD2018'),
                ('AutoCAD 2027/acad.exe', 2027, 'ACAD2018'),
                ('GstarCAD2020/gcad.exe', 2020, 'ACAD2018'),
                ('ZWCAD 2018/ZWCAD.exe', 2018, 'ACAD2013'),
                ('ZWCAD 2026/ZWCAD.exe', 2026, 'ACAD2018'),
                ('BricsCAD V18 en_US/bricscad.exe', 18, 'ACAD2013'),
                ('BricsCAD V26 en_US/bricscad.exe', 26, 'ACAD2018'),
                ('Backup 2022/gcad.exe', 0, '')]:
            with self.subTest(name=name):
                self.paths.clear()
                self.fake(name)
                row, = cad.discover()
                self.assertEqual((row['version'], row['format'], row['supported']), (year, fmt, bool(fmt)))

    def test_version_resource_outside_default_folder(self):
        self.fake('Custom CAD/acad.exe')
        with patch.object(installed, 'version', return_value=(24, 1, 123, 0)):
            self.assertEqual(cad.resolve()['version'], 2022)

    def test_no_installation_and_missing_explicit_selection(self):
        self.assertIsNone(cad.resolve())
        self.assertIsNone(cad.oda())
        self.assertEqual(cad.dxf_version(), 'AC1027')
        os.environ['SITEPLAN_DWG'] = 'ACAD2018'
        self.assertEqual(cad.dxf_version(), 'AC1032')
        os.environ['SITEPLAN_DWG'] = 'ACAD2022'
        with self.assertRaises(ValueError):
            cad.target()
        os.environ['SITEPLAN_CAD'] = str(self.root / 'acad.exe')
        with self.assertRaises(ValueError):
            cad.resolve()

    def test_latest_compatible_duplicate_labels_manual_and_stale_version(self):
        self.fake('a/AutoCAD 2018/acad.exe')
        self.fake('b/AutoCAD 2018/acad.exe')
        unsupported = self.fake('AutoCAD 2009/acad.exe')
        self.fake('GstarCAD2020/gcad.exe')
        pick = self.fake('AutoCAD LT 2017/acadlt.exe')
        self.assertEqual(len({r['label'] for r in cad.discover()}), 5)
        self.assertEqual(cad.resolve()['label'], 'GstarCAD 2020')
        self.paths.remove(pick)
        os.environ['SITEPLAN_CAD'] = str(pick)
        self.assertEqual(cad.target(), 'ACAD2013')
        os.environ['SITEPLAN_DWG'] = 'ACAD2010'
        self.assertEqual(cad.target(), 'ACAD2010')
        os.environ['SITEPLAN_DWG'] = 'ACAD2018'
        with self.assertRaises(ValueError):
            cad.target()
        os.environ['SITEPLAN_CAD'] = str(unsupported)
        with self.assertRaises(ValueError):
            cad.resolve()

    def test_open_file_uses_exact_program_or_system_association(self):
        file = self.root / '도면 1.dwg'
        with patch.object(os, 'startfile', create=True) as default, patch.object(subprocess, 'Popen') as run:
            cad.open_file(file)
            default.assert_called_once_with(str(file.resolve()))
            program = self.fake('GstarCAD 2024/gcad.exe')
            cad.open_file(file)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], [str(program), str(file.resolve())])
            self.assertNotIn('VWORLD_API_KEY',run.call_args.kwargs['env'])

    def test_converter_numeric_order(self):
        old = self.fake('ODAFileConverter 9.2.0/ODAFileConverter.exe')
        new = self.fake('ODAFileConverter 27.1.0/ODAFileConverter.exe')
        self.assertEqual(cad.oda(), str(new))
        os.environ['SITEPLAN_ODA'] = str(old)
        self.assertEqual(cad.oda(), str(old))

    def test_sheet_section_and_terrain_same_generation(self):
        data = dict(origin=[0,0,0], cadOrigin=[0,0], grading=dict(inside=[], outside=[]),
                    site=[], contours=[], spots=[[1,2,3]], buildings=[])
        section = {key: [] for key in section_draw.COLORS}
        section.update(name='단면', length=5, level=1, terrain=[[[0,0],[5,1]]])
        for fmt, code in cad.FORMATS.items():
            os.environ['SITEPLAN_DWG'] = fmt
            doc = draw.new_doc(dict(styles={}, layers={}))
            draw.put_meta(doc, dict(org=[123, 456], label='도곽'))
            doc.saveas(self.root / 'sheet.dxf')
            section_draw.dxf([section], self.root / 'section.dxf')
            export_cad.export(self.root, data)
            for name in ('sheet.dxf', 'section.dxf', '대지지형_3D.dxf'):
                saved = ezdxf.readfile(self.root / name)
                self.assertEqual((saved.dxfversion, saved.units), (code, 4))
                self.assertFalse(saved.audit().has_errors)
                if name == 'sheet.dxf':
                    self.assertEqual(draw.get_meta(saved)['label'], '도곽')
                if name == '대지지형_3D.dxf':
                    self.assertEqual(saved.modelspace().query('POINT')[0].dxf.location, (1000,2000,3000))

    def test_converter_wrong_header_preserves_previous_output(self):
        src, dst = self.root / 'test.dxf', self.root / 'test.dwg'
        src.write_bytes(b'input')
        dst.write_bytes(b'previous')

        def wrong(args, **kwargs):
            self.assertEqual(args[3:5], ['ACAD2013', 'DWG'])
            (Path(args[2]) / dst.name).write_bytes(b'AC1032wrong version')

        with patch.object(draw, '_oda', return_value='oda'), patch.object(subprocess, 'run', side_effect=wrong):
            with self.assertRaisesRegex(RuntimeError, '버전'):
                draw.to_dwg(src, self.root)
        self.assertEqual(dst.read_bytes(), b'previous')

    def test_reading_newer_workbook_does_not_downgrade(self):
        path = self.root / 'work.dwg'
        path.write_bytes(b'AC1032input')
        os.environ['SITEPLAN_DWG'] = 'ACAD2010'

        def convert(args, **kwargs):
            self.assertEqual(args[3:5], ['ACAD2018', 'DXF'])
            ezdxf.new('AC1032').saveas(Path(args[2]) / 'work.dxf')

        with patch.object(draw, '_oda', return_value='oda'), patch.object(subprocess, 'run', side_effect=convert):
            output = draw.to_dxf(path, self.root)
        self.assertEqual(ezdxf.readfile(output).dxfversion, 'AC1032')
        self.assertEqual(path.read_bytes(), b'AC1032input')

    def test_embedding_keeps_external_links_on_format_drift(self):
        path = self.root / 'work.dwg'
        pic = self.root / 'tile.png'
        Image.new('RGB', (3,3)).save(pic)

        def save(args, **kwargs):
            self.assertNotIn('-ExecutionPolicy',args)
            self.assertNotIn('Bypass',args)
            self.assertNotIn('VWORLD_API_KEY',kwargs['env'])
            copy = Path(args[args.index('-dwg')+1])
            self.assertNotEqual(copy, path)
            self.assertEqual(copy.parent, path.parent)
            copy.write_bytes(result)
            return subprocess.CompletedProcess(args, 0, '넣음 1\n저장 완료'.encode(), b'')

        original = b'AC1027external'
        for result in (b'AC1032changed', b'AC1027embedded'):
            path.write_bytes(original)
            with patch.object(embed, 'gstarcad_selected', return_value=True), \
                    patch.object(embed, 'gstarcad_running', return_value=False), \
                    patch.object(subprocess, 'run', side_effect=save):
                count = embed.run(path, [dict(path=pic, box=[0,0,3,3])], log=lambda _: None)
            self.assertEqual(count, int(result.startswith(b'AC1027')))
            self.assertEqual(path.read_bytes(), result if count else original)
            self.assertFalse(list(self.root.glob('_ole_*')))

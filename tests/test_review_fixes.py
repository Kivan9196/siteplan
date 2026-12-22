"""0.6.0 review regressions. All drawings and outputs are disposable fixtures."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ezdxf
from shapely.geometry import box, Polygon
from shapely.ops import unary_union
from jijeokdo import core, draw, vworld, eum, app, __version__
from jijeokdo import __main__ as cli


class GeometryTests(unittest.TestCase):
    def test_collapsed_inset_is_empty(self):
        self.assertTrue(core.straight_inset(box(0, 0, 10000, 10000), Polygon(), 6000, 6000).is_empty)

    def test_disconnected_inset_preserves_both_parts(self):
        site = unary_union([box(0, 0, 20000, 20000), box(20000, 9000, 30000, 11000),
                            box(30000, 0, 50000, 20000)])
        result = core.straight_inset(site, Polygon(), 3000, 3000)
        self.assertEqual(result.geom_type, 'MultiPolygon')
        self.assertAlmostEqual(result.area / 1e6, 392)
        self.assertTrue(result.equals(site.buffer(-3000, join_style=2)))

    def test_regular_equal_inset(self):
        result = core.straight_inset(box(0, 0, 20000, 20000), Polygon(), 3000, 3000)
        self.assertTrue(result.equals(box(3000, 3000, 17000, 17000)))

    def test_mixed_inset(self):
        site = box(0, 0, 20000, 20000)
        road = box(-1000, -6000, 21000, 0)
        result = core.straight_inset(site, road, 6000, 3000)
        self.assertTrue(result.equals(box(3000, 6000, 17000, 17000)))

    def test_mixed_inset_can_collapse(self):
        site = box(0, 0, 20000, 8000)
        road = box(-1000, -6000, 21000, 0)
        self.assertTrue(core.straight_inset(site, road, 6000, 3000).is_empty)

    def test_draw_empty_and_disconnected_insets(self):
        doc = ezdxf.new()
        draw.draw_poly(doc.modelspace(), Polygon(), 'xr')
        self.assertEqual(len(doc.modelspace()), 0)
        draw.draw_poly(doc.modelspace(), unary_union([box(0, 0, 1, 1), box(3, 0, 4, 1)]), 'xr')
        self.assertEqual(len(doc.modelspace().query('LWPOLYLINE')), 2)


class BoundaryTests(unittest.TestCase):
    def doc(self, pts=None, closed=True, layer='site'):
        doc = ezdxf.new()
        doc.modelspace().add_lwpolyline(pts or [(0, 0), (20000, 0), (20000, 20000), (0, 20000)],
                                      close=closed, dxfattribs={'layer': layer})
        return doc

    def test_open_site_rejected(self):
        with self.assertRaisesRegex(ValueError, '닫혀'):
            draw.read_sites(self.doc(closed=False))

    def test_open_keep_regions_rejected(self):
        for layer in ('남길도로', '남길지적'):
            with self.subTest(layer=layer), self.assertRaisesRegex(ValueError, layer):
                draw.read_keep(self.doc(closed=False, layer=layer), layer)

    def test_self_crossing_site_rejected(self):
        with self.assertRaisesRegex(ValueError, '유효하지'):
            draw.read_sites(self.doc([(0, 0), (20000, 20000), (0, 20000), (20000, 0)]))

    def test_closed_site_and_keep(self):
        self.assertEqual(draw.read_sites(self.doc())[0][1].area / 1e6, 400)
        for layer in ('남길도로', '남길지적'):
            self.assertEqual(draw.read_keep(self.doc(layer=layer), layer).area / 1e6, 400)

    def test_block_and_bulge_preserved(self):
        doc = ezdxf.new()
        block = doc.blocks.new('BOUNDARY')
        block.add_lwpolyline([(0, 0, 0.5), (20000, 0, 0), (20000, 20000, 0), (0, 20000, 0)],
                             format='xyb', close=True, dxfattribs={'layer': 'site'})
        doc.modelspace().add_blockref('BOUNDARY', (30000, 40000), dxfattribs={'rotation': 30})
        sites = draw.read_sites(doc)
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0][2], 1)
        self.assertGreater(sites[0][1].area / 1e6, 400)

    def test_valid_multi_site(self):
        doc = self.doc()
        doc.modelspace().add_lwpolyline([(40000, 0), (60000, 0), (60000, 20000), (40000, 20000)],
                                      close=True, dxfattribs={'layer': 'site'})
        self.assertEqual(len(draw.read_sites(doc)), 2)


class CollectionTests(unittest.TestCase):
    def test_partial_facilities_fail_closed(self):
        def fetch(kind, *args, **kw):
            if kw.get('layer') == vworld.FACIL_LAYERS[0]:
                raise vworld.VWorldError('timeout')
            return []
        with patch.object(vworld, 'fetch', side_effect=fetch):
            with self.assertRaisesRegex(vworld.VWorldError, vworld.FACIL_LAYERS[0]):
                vworld.fetch_all((0, 0, 1, 1))

    def test_all_facilities_fail_closed(self):
        def fetch(kind, *args, **kw):
            if kind == 'facil':
                raise vworld.VWorldError('timeout')
            return []
        with patch.object(vworld, 'fetch', side_effect=fetch):
            with self.assertRaises(vworld.VWorldError) as cm:
                vworld.fetch_all((0, 0, 1, 1))
        for layer in vworld.FACIL_LAYERS:
            self.assertIn(layer, str(cm.exception))

    def test_successful_empty_facilities_are_allowed(self):
        with patch.object(vworld, 'fetch', return_value=[]):
            self.assertEqual(vworld.fetch_all((0, 0, 1, 1)), {'parcel': [], 'zone': [], 'facil': []})

    def test_successful_facilities_retained(self):
        with patch.object(vworld, 'fetch', return_value=[('record', box(0, 0, 1, 1))]):
            self.assertEqual(len(vworld.fetch_all((0, 0, 1, 1))['facil']), 6)


class ConversionTests(unittest.TestCase):
    def check_conversion(self, direction, outcome):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = 'dxf' if direction == 'dwg' else 'dwg'
            src = root / ('source.' + direction)
            src.write_bytes(b'new input')
            outdir = root / 'output'
            outdir.mkdir()
            old = outdir / ('source.' + target)
            old.write_bytes(b'previous output')
            fixture = (b'AC1027new conversion' if target == 'dwg' else
                       b'0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1027\n0\nENDSEC\n0\nEOF\n')

            def converter(args, **kw):
                self.assertTrue(kw['check'])
                dest = Path(args[2]) / old.name
                self.assertFalse(dest.exists())
                if outcome == 'exit_error':
                    raise subprocess.CalledProcessError(1, args)
                if outcome == 'timeout':
                    raise subprocess.TimeoutExpired(args, 900)
                if outcome in ('success', 'empty'):
                    dest.write_bytes(fixture if outcome == 'success' else b'')
                return subprocess.CompletedProcess(args, 0)

            with patch.object(draw, '_oda', return_value='converter'), patch.object(draw.subprocess, 'run', side_effect=converter):
                convert = draw.to_dxf if direction == 'dwg' else draw.to_dwg
                if outcome == 'success':
                    self.assertEqual(convert(str(src), str(outdir), version='ACAD2013'), str(old))
                    self.assertEqual(old.read_bytes(), fixture)
                else:
                    with self.assertRaises(RuntimeError):
                        convert(str(src), str(outdir))
                    self.assertEqual(old.read_bytes(), b'previous output')
            self.assertEqual(list(outdir.iterdir()), [old])

    def test_both_directions(self):
        for direction in ('dwg', 'dxf'):
            for outcome in ('exit_error', 'timeout', 'missing', 'empty', 'success'):
                with self.subTest(direction=direction, outcome=outcome):
                    self.check_conversion(direction, outcome)

    def test_missing_oda_returns_none(self):
        with patch.object(draw, '_oda', return_value=None):
            self.assertIsNone(draw.to_dxf('absent.dwg', 'unused'))
            self.assertIsNone(draw.to_dwg('absent.dxf', 'unused'))


class RegulationTests(unittest.TestCase):
    def test_unknown_is_not_absent(self):
        for text in ('', '건폐율 60%'):
            p = eum.parse(text)
            self.assertEqual(p['지구단위계획'], '확인 필요')
            self.assertIn('지구단위계획 : 확인 필요', eum.to_cad_lines(p))

    def test_explicit_yes_no_preserved(self):
        self.assertEqual(eum.parse('지구단위계획구역')['지구단위계획'], '해당')
        self.assertEqual(eum.parse('지구단위계획구역 : 해당없음')['지구단위계획'], '해당없음')


class BuildTests(unittest.TestCase):
    def test_rebuild_preserves_manual_edits(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sd = root / 'sample'
            sd.mkdir()
            cfg = cli.load_cfg()
            template = root / 'template.dxf'
            t = ezdxf.new('AC1027')
            for name in cfg['sheet']['import_blocks']:
                t.blocks.new(name).add_line((0, 0), (10, 10))
            t.saveas(template)
            d = draw.new_doc(cfg)
            d.modelspace().add_lwpolyline([(0, 0), (20000, 0), (20000, 20000), (0, 20000)],
                                          close=True, dxfattribs={'layer': 'site'})
            draw.put_meta(d, {'org': [0, 0], 'center': [10, 10], 'bbox': [-590, -590, 610, 610],
                              'source': 'shp', 'shp': {}, 'data_dir': ''})
            d.saveas(sd / cli.SITE_FILE)
            work_bytes = (sd / cli.SITE_FILE).read_bytes()
            raw = {'bbox': (-590, -590, 610, 610), 'parcels': [({'JIBUN': '1-1'}, box(-80, -80, 80, 80))],
                   'zones': [], 'planned': [], 'paved': [], 'overlap': []}
            args = ['build', '--worksdir', str(root), '--pick', 'sample', '--template', str(template),
                    '--topo', str(root / 'absent'), '--setback', '3,3',
                    '--no-aerial', '--no-shot3d']      # 0.7.0: 합성 좌표라 브이월드 영상·3D 는 끈다
            with patch.object(cli, '_fetch_area', return_value=raw), patch.object(draw, 'to_dwg', return_value=None), contextlib.redirect_stdout(io.StringIO()):
                cli.main(args)
                first = next(sd.glob('*/*.dxf'))
                rendered = ezdxf.readfile(first)
                rendered.modelspace().add_text('MANUAL_EDIT_MARKER')
                rendered.saveas(first)
                old_bytes = first.read_bytes()
                html = next(first.parent.glob('*.html'))
                html.write_text('MANUAL REPORT', encoding='utf-8')
                cli.main(args)
            self.assertEqual(first.read_bytes(), old_bytes)
            self.assertEqual(html.read_text(encoding='utf-8'), 'MANUAL REPORT')
            outputs = list(sd.glob('*/*.dxf'))
            self.assertEqual(len(outputs), 2)
            second = next(p for p in outputs if p != first)
            self.assertFalse(ezdxf.readfile(second).audit().errors)
            self.assertEqual((sd / cli.SITE_FILE).read_bytes(), work_bytes)
            self.assertIn('지적도 및 대지 생성', next(second.parent.glob('*.html')).read_text(encoding='utf-8'))

    def test_output_directory_numbering(self):
        with tempfile.TemporaryDirectory() as td:
            base = str(Path(td) / 'result')
            self.assertEqual(cli._new_output_dir(base), base)
            self.assertEqual(cli._new_output_dir(base), base + '_2')
            self.assertEqual(cli._new_output_dir(base), base + '_3')

    def test_app_identity(self):
        self.assertEqual(app.APP, '지적도 및 대지 생성')
        self.assertEqual(__version__, '1.19.0-rc10')

    def test_app_opens_latest_numbered_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i, name in enumerate(('20261014_출력', '20261014_출력_2', '20261014_출력_10'), 1):
                p = root / name
                p.mkdir()
                os.utime(p, (1000 + i, 1000 + i))
            shown = []
            view = SimpleNamespace(pick=SimpleNamespace(get=lambda: 'sample'),
                                   _show=lambda p, msg: shown.append(p))
            with patch.object(app, 'site_dir', return_value=td):
                app.App.open_pick_out(view)
            self.assertEqual(shown, [str(root / '20261014_출력_10')])

    def test_keep_road_and_parcel_remain_separate(self):
        cfg = cli.load_cfg()
        site = box(0, 0, 20000, 20000)
        parcel = box(2000, 2000, 6000, 6000)
        road = box(8000, 0, 12000, 20000)
        data = {'parcels': [({'JIBUN': '1-1'}, parcel)], 'zones': [], 'planned': [],
                'overlap': [], 'paved_u': road, 'water': []}
        for kr, kp in ((None, None), (site, None), (None, site), (site, site)):
            with self.subTest(road=kr is not None, parcel=kp is not None):
                d = draw.new_doc(cfg)
                draw.draw_map(d.modelspace(), data, site, Polygon(), cfg, True, kr, kp)
                def count(kind, layer):
                    return len(d.modelspace().query(f'{kind}[layer=="{layer}"]'))
                self.assertEqual(count('HATCH', cfg['layer_names']['road_hatch']), int(kr is not None))
                self.assertEqual(count('TEXT', cfg['layer_names']['jibun']), int(kp is not None))
                self.assertEqual(count('LWPOLYLINE', cfg['layer_names']['parcel']), int(kp is not None))
                self.assertFalse(d.audit().errors)


if __name__ == '__main__':
    unittest.main(verbosity=2)

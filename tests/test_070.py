"""0.7.0: 수치지형도 도엽 번호·읽기, 도면↔땅 변환, 3D 방향 규칙. 인터넷 없이 돈다."""
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ezdxf
from shapely.geometry import box, LineString
from jijeokdo import ngii, topo, draw, shot3d


class SheetCodeTests(unittest.TestCase):
    # 국토정보플랫폼 공개 색인(findByCode)에서 확인한 도엽과 그 안의 한 점(2026-10-29)
    KNOWN = [('376081665', 126.7725, 37.5675), ('376072505', 126.7225, 37.5475),
             ('376080150', 126.7975, 37.7275), ('376081615', 126.7725, 37.5925)]

    def test_1k_codes_match_platform_index(self):
        for code, lon, lat in self.KNOWN:
            self.assertEqual(ngii.code_1k(lon, lat), code)

    def test_5k_code(self):
        self.assertEqual(ngii.code_5k(126.86, 37.53), '37608085')

    def test_bbox_covers_grid(self):
        # 0.005° 칸 3×2 를 덮는 상자 → 6장
        codes = ngii.codes_for((126.7701, 37.5651, 126.7849, 37.5749))
        self.assertEqual(len(codes), 6)
        self.assertIn('376081665', codes)


class TopoTests(unittest.TestCase):
    def _sheet(self, path, x0, y0):
        d = ezdxf.new('R12')
        m = d.modelspace()
        for k, z in enumerate((10.0, 15.0, 20.0, 25.0)):
            m.add_polyline3d([(x0 + 10 * k, y0, z), (x0 + 10 * k, y0 + 50, z)], dxfattribs={'layer': 'F0017114'})
        d.blocks.new('SPOT')
        m.add_blockref('SPOT', (x0 + 5, y0 + 5, 9.05), dxfattribs={'layer': 'F0027217'})
        m.add_text('9.1', dxfattribs={'layer': 'F0027132', 'insert': (x0 + 6, y0 + 4)})
        d.saveas(path)

    def test_reads_contours_and_spot_z(self):
        with tempfile.TemporaryDirectory() as td:
            self._sheet(os.path.join(td, 'a.dxf'), 186000.0, 549000.0)
            org = (185000.0, 548000.0)
            T = topo.load(td, org, (186000.0, 549000.0), log=lambda *a: None)
            self.assertEqual(T['crs'], '5186')
            self.assertEqual(len(T['contours']), 4)
            self.assertEqual(len(T['spots']), 1)
            x, y, z = T['spots'][0]
            self.assertAlmostEqual(z, 9.05)                         # 기호의 Z(글자 9.1 이 아니라)
            self.assertAlmostEqual(x, (186005.0 - org[0]) * 1000)
            self.assertEqual(topo.contour_interval(T['contours']), 5.0)

    def test_index_contour_every_five_intervals(self):
        d = ezdxf.new()
        with tempfile.TemporaryDirectory() as td:
            self._sheet(os.path.join(td, 'a.dxf'), 0.0, 0.0)
            T = topo.load(td, (0.0, 0.0), (0.0, 0.0), log=lambda *a: None)
        b = d.blocks.new('X')
        topo.draw_contours(b, T['contours'], '등고선', '계곡선')
        lays = sorted(e.dxf.layer for e in b)
        self.assertEqual(lays.count('계곡선'), 1)                  # 25 m 만
        self.assertEqual(lays.count('등고선'), 3)

    def test_y_offset_100km_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            self._sheet(os.path.join(td, 'a.dxf'), 186000.0, 449000.0)       # Y 가 100 km 모자란 파일
            T = topo.load(td, (0.0, 0.0), (186000.0, 549000.0), log=lambda *a: None)
            self.assertEqual(T['crs'], '5186+Y100km')


class PaperTests(unittest.TestCase):
    def test_to_paper_matches_place_sheet_rotation(self):
        fr = (0.0, 0.0, 1000.0, 600.0)
        c = (5000.0, 7000.0)
        # 땅에서 c 의 동쪽 100 → 30° 돌린 도곽에서는 (cos30, sin30)*100 만큼
        x, y = draw.to_paper(5100.0, 7000.0, c, 30.0, fr)
        self.assertAlmostEqual(x - 500.0, 100 * math.cos(math.radians(30)))
        self.assertAlmostEqual(y - 300.0, 100 * math.sin(math.radians(30)))


class SiteFolderTests(unittest.TestCase):
    def test_dwg_workbook_converted_copy_maps_to_site_folder(self):
        from jijeokdo import __main__ as cli
        site = os.path.join('C:' + os.sep, '작업', '가나동 1')
        self.assertEqual(cli.site_folder(os.path.join(site, '_변환', '작업본.dxf')), os.path.abspath(site))
        self.assertEqual(cli.site_folder(os.path.join(site, '작업본.dxf')), os.path.abspath(site))


class Shot3dTests(unittest.TestCase):
    def test_diagonal_headings_are_45_off_long_edge(self):
        hs = shot3d.headings(0.0, 'diagonal')         # 긴 변이 동서
        self.assertEqual([round(h) for h in hs], [45, 315, 225, 135])
        self.assertEqual(shot3d.wind(45 + 180), '남서')

    def test_cardinal_mode(self):
        self.assertEqual([round(h) for h in shot3d.headings(0.0, 'cardinal')], [90, 0, 270, 180])


if __name__ == '__main__':
    unittest.main()


class LogoTests(unittest.TestCase):
    """공식 로고 파일(.ai = PDF 호환)의 채움 도형 읽기와 LOGO 블록 바꾸기."""

    def _pdf(self, path):
        # 빨간 사각형 하나 + 검정 삼각형 하나 + 건너뛸 주황 사각형(압축하지 않은 내용 흐름)
        stream = (b"q 0 1 1 0.1 k 0 0 10 20 re f Q\n"
                  b"q 0 0 0 1 k 12 0 m 18 0 l 15 6 l h f Q\n"
                  b"q 0 0.65 1 0 k 30 0 2 2 re f Q\n")
        objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
                b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 40 20]/Contents 4 0 R>>",
                b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream"]
        out = b"%PDF-1.6\n" + b"".join(b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n" for i, o in enumerate(objs))
        open(path, 'wb').write(out)

    def test_read_and_replace(self):
        from jijeokdo import logo
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, 'logo.ai')
            self._pdf(p)
            shapes = logo.read_shapes(p)
            self.assertEqual([c for c, _ in shapes], [(230, 0, 0), (0, 0, 0), (255, 89, 0)])
            d = ezdxf.new()
            b = d.blocks.new('LOGO')
            b.add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True)
            self.assertTrue(logo.replace_block(d, 'LOGO', p, skip_rgb=[[255, 89, 0]], log=lambda *a: None))
            hs = list(d.blocks.get('LOGO'))
            self.assertEqual([h.dxftype() for h in hs], ['HATCH', 'HATCH'])
            self.assertEqual(hs[0].rgb, (230, 0, 0))            # 색은 그대로
            self.assertEqual(hs[1].dxf.color, 7)                 # 검정은 흰/검정 자동
            from ezdxf import bbox
            e = bbox.extents(d.blocks.get('LOGO'))
            self.assertAlmostEqual(e.size.y, 50, delta=0.01)     # 원래 상자 높이에 맞춤(비율 유지)
            self.assertAlmostEqual(e.center.x, 50, delta=0.01)


class IconTests(unittest.TestCase):
    def test_icon_files_have_small_sizes(self):
        from PIL import Image
        here = Path(__file__).resolve().parents[1] / 'jijeokdo'
        ico = Image.open(here / 'icon.ico')
        sizes = ico.info.get('sizes') or ico.ico.sizes()
        self.assertIn((16, 16), sizes)
        self.assertIn((256, 256), sizes)
        self.assertEqual(Image.open(here / 'icon.png').size, (1024, 1024))


class LandUseSiteTests(unittest.TestCase):
    """0.8.1: 대지 안 모든 필지의 토지이용계획 → 토지이음 양식 개요."""

    def _fake(self, rows_by_pnu):
        from jijeokdo import vworld
        old = vworld._ned
        vworld._ned = lambda op, pnu, domain=None, rows=100: {'landUses': {'field': rows_by_pnu[pnu]}}
        self.addCleanup(setattr, vworld, '_ned', old)
        return vworld

    def test_collect_and_classify(self):
        r = lambda c, n, k: {'prposAreaDstrcCode': c, 'prposAreaDstrcCodeNm': n, 'cnflcAtNm': k}
        vw = self._fake({
            'A': [r('UQA01X', '도시지역', '포함'), r('UQA121', '제1종일반주거지역', '포함'),
                  r('UQA122', '제2종일반주거지역', '접함'), r('UOA120', '상대보호구역', '저촉'),
                  r('UQQ600', '토지거래계약에관한허가구역', '포함'), r('UQS118', '소로2류(폭 8m~10m)', '접함')],
            'B': [r('UQA01X', '도시지역', '포함'), r('UQA121', '제1종일반주거지역', '포함'),
                  r('UQQ600', '토지거래계약에관한허가구역', '포함'), r('UQT100', '지구단위계획구역', '포함')]})
        lus, ok, bad = vw.land_use_many(['A', 'B', 'A'])
        self.assertEqual((ok, bad), (2, 0))
        self.assertEqual(lus['제2종일반주거지역']['접함'], 1)
        L = vw.site_lines(lus, ok, bad, 1234.5, '예시시 예시구 예시동 321-1',
                          zone_area={'제1종일반주거지역': 900.0, '제2종일반주거지역': 10.0})
        t = '\n'.join(L)
        self.assertIn('소재지 : 예시시 예시구 예시동 일원 (대지 안 2필지)', t)
        self.assertIn('용도지역 : 제1종일반주거지역', t)
        self.assertNotIn('제2종일반주거지역', t)               # 접하기만 한 용도지역은 뺀다
        self.assertIn('「국토계획법」 지역·지구등 : 도시지역', t)
        self.assertIn('소로2류(폭 8m~10m)(접함)', t)
        self.assertIn('지구단위계획구역(일부)', t)
        self.assertIn('다른 법령 지역·지구등 : 상대보호구역(일부) / 토지거래계약에관한허가구역', t)
        self.assertIn('지구단위계획 : 해당', t)
        self.assertIn('조례 확인 필요 (시행령 상한 60%)', t)
        self.assertIn('조례 확인 필요 (시행령 100~200%)', t)

    def test_ordinance_and_wrap(self):
        from jijeokdo import vworld as vw
        lus = {f'구역{i}': {'code': 'UOA1', '포함': 1, '저촉': 0, '접함': 0} for i in range(12)}
        lus['제2종일반주거지역'] = {'code': 'UQA122', '포함': 1, '저촉': 0, '접함': 0}
        o = {'제2종일반주거지역': {'건폐율': 60, '용적률': 200, '근거': '시 도시계획 조례'}}
        L = vw.site_lines(lus, 1, 0, 100.0, '어느시 어느동 1', ordn=o)
        self.assertIn('건폐율 : 60%', L)
        self.assertIn('용적률 : 200%', L)
        self.assertTrue(all(len(x) <= 60 for x in L if '출처' not in x), L)
        self.assertTrue(any(x.startswith('    구역') for x in L))   # 넘치면 들여 쓴 다음 줄

    def test_rep_parcel_skips_road(self):
        from jijeokdo import __main__ as M
        site = box(0, 0, 100, 100)
        parcels = [({'JIBUN': '1도', 'PNU': 'R'}, box(0, 0, 100, 60)),
                   ({'JIBUN': '2대', 'PNU': 'L'}, box(0, 60, 100, 100))]
        self.assertEqual(M._rep_parcel(site, parcels)['PNU'], 'L')


class EumGyTests(unittest.TestCase):
    """0.8.2: 토지이음 건폐율·용적률 응답 해석(가상 응답)."""

    def test_parse_sample(self):
        from jijeokdo import eum
        t = (Path(__file__).parent / 'eum_gy_sample.html').read_text(encoding='utf8')
        g = eum.parse_gy(t)['제1종일반주거지역']
        self.assertEqual((g['건폐율'], g['용적률']), (60.0, 150.0))
        self.assertEqual(g['근거'], '서울특별시 도시계획 조례 제44조·제48조')
        self.assertEqual(g['기준일'], '2026.07.13')

    def test_empty_or_zero(self):
        from jijeokdo import eum
        self.assertEqual(eum.parse_gy('<html></html>'), {})
        t = '<input id="car_ucode" value="UQA122"/><input id="car_uname_UQA122" value="제2종일반주거지역"/>' \
            '<input id="gun_basic_UQA122" value=" 0"/><input id="yong_basic_UQA122" value=""/>'
        self.assertEqual(eum.parse_gy(t), {})


class RoadCenterlineTests(unittest.TestCase):
    """0.8.3: 대지경계에 닿는 도로의 중앙선."""
    S = 1000.0

    def test_frontage_road_centerline(self):
        from jijeokdo import core
        S = self.S
        site = box(0, 0, 30 * S, 20 * S)
        road = box(-50 * S, 20.3 * S, 80 * S, 28.3 * S)     # 북쪽 8 m 도로(대지에서 0.3 m 떨어짐)
        far = box(-50 * S, -40 * S, 80 * S, -32 * S)        # 닿지 않는 도로 → 중앙선 없음
        ls = core.road_centerlines(road.union(far), site, extend_m=10)
        self.assertEqual(len(ls), 1)
        ys = [y for _, y in ls[0].coords]
        self.assertTrue(all(abs(y - 24.3 * S) < 0.2 * S for y in ys), ys)
        xs = [x for x, _ in ls[0].coords]
        self.assertAlmostEqual(min(xs), -10 * S, delta=1.5 * S)   # 변 끝에서 10 m 더
        self.assertAlmostEqual(max(xs), 40 * S, delta=1.5 * S)

    def test_breaks_at_crossing_road(self):
        from jijeokdo import core
        S = self.S
        site = box(0, 0, 60 * S, 20 * S)
        road = box(-20 * S, 20.3 * S, 80 * S, 26.3 * S).union(box(25 * S, 20.3 * S, 35 * S, 90 * S))
        ls = core.road_centerlines(road, site, extend_m=5, join=False)
        self.assertEqual(len(ls), 2)                          # 재는 단계에서는 교차로에서 끊긴다
        for ln in ls:
            self.assertTrue(all(abs(y - 23.3 * S) < 0.2 * S for _, y in ln.coords))
        self.assertFalse(any(25.5 * S < x < 34.5 * S for ln in ls for x, _ in ln.coords))
        # 0.8.4: 같은 도로는 교차로를 관통하는 한 줄로 잇는다
        ls = core.road_centerlines(road, site, extend_m=5)
        self.assertEqual(len(ls), 1)
        self.assertTrue(all(abs(y - 23.3 * S) < 0.2 * S for _, y in ls[0].coords))
        self.assertGreater(ls[0].length, 60 * S)

    def test_corner_site_two_roads(self):
        from jijeokdo import core
        S = self.S
        site = box(0, 0, 30 * S, 30 * S)
        road = box(-30 * S, 30.3 * S, 60 * S, 36.3 * S).union(box(30.3 * S, -30 * S, 34.3 * S, 30.3 * S))
        ls = core.road_centerlines(road, site, extend_m=5, join=False)
        self.assertEqual(len(ls), 2)

    def test_corner_fillet_through_intersection_center(self):
        """0.8.4: 코너 대지 — 두 도로 중앙선을 반지름 0 으로 이어 교차로 중앙에서 꺾인다."""
        from jijeokdo import core
        from shapely.geometry import Point
        S = self.S
        site = box(0, 0, 30 * S, 30 * S)
        # 북쪽 8 m 도로(중앙 y=34.3), 동쪽 6 m 도로(중앙 x=33.3) — 사거리
        road = box(-30 * S, 30.3 * S, 80 * S, 38.3 * S).union(box(30.3 * S, -30 * S, 36.3 * S, 80 * S))
        ls = core.road_centerlines(road, site, extend_m=10)
        self.assertEqual(len(ls), 1)
        cs = list(ls[0].coords)
        self.assertTrue(any(Point(c).distance(Point(33.3 * S, 34.3 * S)) < 0.3 * S for c in cs), cs)
        # 꼭짓점 하나로 꺾인다: 모서리를 따라 둥글게 돌지 않는다
        self.assertLessEqual(len(cs), 4)

    def test_staggered_parallel_not_joined(self):
        """나란히 엇갈린 다른 도로 끼리는 잇지 않는다."""
        from jijeokdo import core
        S = self.S
        a = LineString([(0, 0), (20 * S, 0)])
        b = LineString([(25 * S, 6 * S), (45 * S, 6 * S)])
        road = box(-5 * S, -4 * S, 50 * S, 10 * S)
        self.assertEqual(len(core.join_centerlines([a, b], road)), 2)

    def test_drawn_on_layer(self):
        from jijeokdo import core
        S = self.S
        doc = ezdxf.new()
        ls = core.road_centerlines(box(-20 * S, 20.3 * S, 50 * S, 26.3 * S), box(0, 0, 30 * S, 20 * S))
        n = draw.draw_centerlines(doc.modelspace(), ls, {'layer_names': {}})
        self.assertEqual(n, 1)
        self.assertEqual(doc.layers.get('도로중심선').dxf.linetype, 'CENTER1')
        self.assertEqual(len(doc.modelspace().query('LWPOLYLINE[layer=="도로중심선"]')), 1)

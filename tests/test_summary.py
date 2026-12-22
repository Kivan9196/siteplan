import unittest
import ezdxf
from jijeokdo import summary, vworld, draw, eum
from jijeokdo.__main__ import load_cfg


class SummaryTest(unittest.TestCase):
    def test_missing(self):
        rows = vworld.site_lines({}, 26, 10, 100, '어느시 어느동 123')
        groups, notes = summary.sections(rows)
        site, plan, rules = [dict(items) for _, items in groups]
        self.assertIn('36필지', site['필지 조회'])
        self.assertIn('미조회 10필지', site['필지 조회'])
        self.assertEqual(plan['지구단위계획'], '확인 필요')
        self.assertEqual(rules['건폐율·용적률'], '조례 확인 필요')
        self.assertTrue(notes)

    def test_small_zone(self):
        self.assertEqual(vworld._share(1, 10000), '0.1% 미만')
        self.assertEqual(vworld._share(9999, 10000), '99.9% 초과')

    def test_other_designation(self):
        rec = dict(code='UOA', 포함=1, 저촉=0, 접함=0)
        rows = vworld.site_lines({'지구단위계획구역': rec}, 1, 0, 10, '위치')
        self.assertIn('지구단위계획 : 해당', rows)
        groups, _ = summary.sections(rows)
        self.assertNotIn('해당없음', str(groups))

    def test_full_details_retained(self):
        lines = ['다른 법령 지역·지구등 : 갑 / 을 / 병', '    정 / 무', '지목 : 대 1필지']
        self.assertEqual(summary.fields(lines)[0][1], '갑 / 을 / 병 / 정 / 무')
        self.assertIn('외 2건', str(summary.sections(lines)))
        self.assertNotIn('지목', str(summary.sections(lines)))

    def test_paste_and_multi(self):
        lines = eum.to_cad_lines(eum.parse(eum.SAMPLE), 500) + ['A-1 면적 : 300 ㎡ (CAD 실측)']
        groups, _ = summary.sections(lines)
        self.assertEqual(dict(groups[0][1])['A-1 면적'], '300 ㎡')
        self.assertIn('대지안의 공지', dict(groups[2][1]))

    def test_layout(self):
        cfg = load_cfg()
        for s in (250, 400, 1000):
            d = ezdxf.new()
            draw.add_summary(d, cfg, (0, 0), s, ['소재지 : 위치', '용도지역 : ' + '가'*105, '건폐율 : 50%', '용적률 : 200%'])
            texts = list(d.modelspace().query('TEXT'))
            self.assertEqual([e.dxf.text for e in texts if e.dxf.color == 4], ['대지 개요', '토지이용계획', '건축 기준'])
            self.assertTrue(all(e.dxf.insert.y > 0 and e.dxf.insert.x > 840*s for e in texts))
            self.assertIn('50% / 200%', [e.dxf.text for e in texts])

import unittest
from unittest.mock import patch
from jijeokdo import eum, vworld, summary


class Rates(unittest.TestCase):
    zone = '제2종일반주거지역'
    pnu = '51170' + '0' * 14
    page = """<input id="car_ucode" value="UQA122">
    <input id="car_uname_UQA122" value="제2종일반주거지역">
    <input id="yong_basic_UQA122" value="250">
    <p><a onclick="show_detail(this, '51170130000130', '005100', '0', '20150508',
      '0', 'UQA122', 'CAR', 'G' );">동해시 도시계획 조례 제51조</a>
    <span>(용도지역안에서의 건폐율)</span></p>"""
    article = '제51조(용도지역안에서의 건폐율) 4. 제2종일반주거지역 : 60퍼센트 이하'

    def fetch(self, page, article):
        with patch.object(eum, '_read', side_effect=[page, article]):
            return eum.fetch_gy(self.pnu, ['UQA122', 'UQA122'])[self.zone]

    def test_partial_and_supplement(self):
        self.assertEqual(eum.parse_gy(self.page)[self.zone]['용적률'], 250)
        row = self.fetch(self.page, self.article)
        self.assertEqual((row['건폐율'], row['용적률']), (60, 250))
        self.assertIn('조문 보완', row['근거'])

    def test_timeout_preserves_value(self):
        row = self.fetch(self.page, TimeoutError())
        self.assertIsNone(row['건폐율'])
        self.assertEqual(row['용적률'], 250)
        out = eum.combine_rates(row, {'건폐율': 60, '용적률': 200})
        self.assertEqual((out['건폐율'], out['용적률']), (60, 250))

    def test_different_zone_and_article(self):
        for raw in [self.article.replace('제2종', '제1종'), self.article.replace('51조', '52조'),
                    self.article.replace('건폐율', '용적률'), self.article + ' 5. 제2종일반주거지역 : 55퍼센트']:
            self.assertIsNone(self.fetch(self.page, raw)['건폐율'])

    def test_other_jurisdiction(self):
        row = self.fetch(self.page.replace('51170', '41200'), self.article)
        self.assertIsNone(row['건폐율'])

    def test_conflict_blocked_even_with_local(self):
        page = self.page + '<input id="gun_basic_UQA122" value="55">'
        out = eum.combine_rates(self.fetch(page, self.article), {'건폐율': 60})
        self.assertIsNone(out['건폐율'])
        rows = vworld.rate_lines([self.zone], {self.zone: out})
        self.assertIn('건폐율 : 자료 불일치', rows)
        self.assertIn('용적률 : 250%', rows)

    def test_partial_in_mixed_site(self):
        other = '준주거지역'
        rows = vworld.rate_lines([self.zone, other], {self.zone: {'건폐율': 60.5}, other: {'용적률': 500}})
        groups, _ = summary.sections(rows)
        rules = dict(groups[2][1])
        self.assertIn('제2종일반주거지역 60.5%', rules['건폐율'])
        self.assertIn('준주거지역 500%', rules['용적률'])

    def test_no_land_use_rows(self):
        rows = vworld.regulation_lines({'용도지역': {self.zone: 200}}, 200,
                                       zone_rates={self.zone: {'용적률': 250}})
        self.assertIn('용적률 : 250%', rows)

    def test_retry_only_missed_parcel(self):
        data = {'landUses': {'field': [{'prposAreaDstrcCodeNm': self.zone, 'cnflcAtNm': '포함'}]}}
        with patch.object(vworld, '_ned', side_effect=[data, TimeoutError(), data]) as get:
            rows, ok, bad = vworld.land_use_many(['A', 'B'], workers=1)
        self.assertEqual((ok, bad, rows[self.zone]['포함']), (2, 0, 2))
        self.assertEqual([c.args[1] for c in get.call_args_list], ['A', 'B', 'B'])

    def test_partial_parcels_include_spatial_zone(self):
        lus = {self.zone: dict(code='UQA122', 포함=1, 저촉=0, 접함=0)}
        rows = vworld.site_lines(lus, 1, 1, 100, '현장', zone_area={self.zone: 75, '준주거지역': 25},
                                 ordn={'준주거지역': {'건폐율': 70, '용적률': 500}})
        self.assertIn('준주거지역 500%', ' '.join(rows))

import unittest
from unittest.mock import patch
from jijeokdo import eum, vworld, summary


class Setbacks(unittest.TestCase):
    pnu='99011'+'0'*14
    addr='예시도 예시시'
    link="""<p><a onclick="show_detail(this,'99011140010033','000300','1','20221230','0','UQA122','CAR','K2')">예시시 건축 조례 별표3</a> (대지 안의 공지 기준)</p>"""
    row="""<div><PRE>┌──┬──┐
│가. 공장│ 4미터 │
├──┼──┤
││ㆍ아파트 : 6미터 이상│
│마. 공동주택│ㆍ연립주택 : 3미터 이상│
││ㆍ다세대주택 : 1미터 이상│
└──┴──┘</PRE></div></p>"""
    text=('[별표 3] 대지 안의 공지 기준<p>1. 건축선으로부터 거리'+row+
          '<p>2. 인접 대지경계선으로부터 거리'+row.replace('공동주택','공동주택(상업지역에서 건축하는 공동주택을 제외한다)'))

    def test_two_distances_for_each_use(self):
        for use,d in zip(eum.HOUSING,(6,3,1)):
            self.assertEqual(eum.parse_setback(self.text,3,use),(d,d))
        text=self.text.replace('3미터','1.5미터',1)
        self.assertEqual(eum.parse_setback(text,3,'연립주택'),(1.5,3))

    def test_no_partial_or_unrelated_amounts(self):
        for text in (self.text.replace('별표 3','별표 4'),self.text.replace('아파트','기숙사',1),
                     self.text.replace('6미터','6미터 또는 3미터'),self.text.replace('6미터','60미터'),
                     self.text.split('2. 인접')[0],self.text.replace('인접 대지경계선','도로')):
            self.assertIsNone(eum.parse_setback(text,3,'아파트'))

    def test_only_matching_municipal_annex(self):
        for changed in ('예시시','99011','UQA122','K2','대지 안의 공지'):
            with patch.object(eum,'_read',return_value=self.link.replace(changed,'다른값')) as get:
                self.assertIsNone(eum.fetch_setback(self.pnu,self.addr,'UQA122','아파트'))
                get.assert_called_once()

    def test_only_most_recent_version_of_same_annex(self):
        with patch.object(eum,'_read',side_effect=[self.link+self.link.replace('20221230','20200101'),self.text]) as get:
            pair,source=eum.fetch_setback(self.pnu,self.addr,'UQA122','아파트')
            self.assertEqual(pair,(6,6))
            self.assertIn('exec_dt=20221230',get.call_args.args[0])
            self.assertIn('예시시 건축 조례 별표 3',source)

    def setUp(self):
        from shapely.geometry import box
        self.site=box(0,0,100000,100000)
        self.data=dict(parcels=[({'PNU':self.pnu},self.site)],zones=[({'code':'UQA122'},self.site)])

    def resolve(self,**kw):
        from jijeokdo import ordinance
        return ordinance.resolve_setback(self.addr,self.pnu,self.site,self.data,use='아파트',**kw)[0]

    def test_manual_or_explicit_registration_wins(self):
        with patch.object(eum,'fetch_setback') as lookup, patch('jijeokdo.ordinance.lookup_setback',
             return_value={'건축선':4,'인접대지경계선':2}):
            self.assertEqual(self.resolve(manual='5,2.5'),(5,2.5))
            self.assertEqual(self.resolve(force='가시'),(4,2))
            lookup.assert_not_called()
            for bad in ('-1,2','1,nan','3,4,5','3,','inf'):
                with self.assertRaises(ValueError):
                    self.resolve(manual=bad)

    def test_multiple_zones_and_commercial_use_no_default(self):
        from shapely.geometry import box
        with patch.object(eum,'fetch_setback') as lookup:
            original=self.data['zones']
            for zones in [[],[({'code':'UQA220'},self.site)],original+[({'code':'UQA123'},self.site)],
                          [({'code':'UQA122'},box(0,0,100,100))]]:
                self.data['zones']=zones
                self.assertIsNone(self.resolve())
            lookup.assert_not_called()

    def test_unavailable_service_omits_line_and_numbers(self):
        with patch.object(eum,'fetch_setback',side_effect=TimeoutError):
            self.assertIsNone(self.resolve())
        for lines in (vworld.site_lines({},0,0,50,'시'),eum.to_cad_lines(eum.parse(eum.SAMPLE),50)):
            rules=dict(summary.sections(lines)[0][2][1])
            self.assertIn('공지선 생략',rules['대지안의 공지'])
            self.assertNotIn('3m',str(lines))


class Rates(unittest.TestCase):
    zone = '제2종일반주거지역'
    pnu = '99012' + '0' * 14
    page = """<input id="car_ucode" value="UQA122">
    <input id="car_uname_UQA122" value="제2종일반주거지역">
    <input id="yong_basic_UQA122" value="250">
    <p><a onclick="show_detail(this, '99012130000130', '005100', '0', '20150508',
      '0', 'UQA122', 'CAR', 'G' );">가상시 도시계획 조례 제51조</a>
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
        row = self.fetch(self.page.replace('99012', '41200'), self.article)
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

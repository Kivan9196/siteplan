"""Registration must use independent records, never an address or a nearby lot alone."""
import csv
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from shapely.affinity import translate
from shapely.geometry import Point, box, mapping

from jijeokdo.site3d import registered_heights as registry


class RegisterHeights(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.csv = self.folder / '표제부.csv'
        self.fields = dict(zip(registry.COLUMNS, (
            '서울특별시 중구', '가상동', '대지', '0217', '0001', '도시로', '100', '4',
            '123456789', '주건축물', '100', '3', '11.25', '2025-03-01')))
        self.write()
        self.address = '1114010100102170001000001'
        self.origin = [200000., 545000., 20.]
        self.g = box(200000, 545000, 200010, 545010)
        self.features = [('sample.1', dict(grnd_flr='3', height='0'), self.g)]
        self.names = [('sample.addr', dict(bd_mgt_sn=self.address, sido='서울특별시',
                                           sigungu='중구', gu='가상동', gro_flo_co='3',
                                           rd_nm='도시로', buld_no='100-4'), self.g)]
        self.b = dict(id='sample.1', estimated=True, floors=3, height=9.9, addr=self.address,
                      base=-1.5, loops=[list(box(0, 0, 10, 10).exterior.coords)])
        self.model = dict(origin=self.origin, layers=[1, 1, 1], buildings=[self.b], omitted=[],
                          parcels=[[self.address[:19], False, list(box(-1, -1, 16, 12).exterior.coords)]])

    def write(self, *, encoding='utf-8-sig', **edits):
        with self.csv.open('w', encoding=encoding, newline='') as stream:
            out = csv.DictWriter(stream, registry.COLUMNS)
            out.writeheader()
            out.writerow({**self.fields, **edits})

    def apply(self, path=None):
        return registry.apply(self.model, path or self.csv, footprints=self.features,
                              addresses=self.names)

    def expanded(self, area='144', basement='1', *, secondary=False):
        self.features[0][1]['ugrnd_flr'] = '1'
        fields = dict(self.fields, 대지면적=area, 지하층수=basement)
        with self.csv.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            writer.writerow(fields)
            if secondary:
                writer.writerow(dict(fields, 부지번='0002', 높이='0'))

    def paired(self):
        self.expanded()
        self.model['parcels'] = [
            [self.address[:19], False, list(box(-1, -1, 5, 11).exterior.coords)],
            [self.address[:18] + '2', False, list(box(5, -1, 11, 11).exterior.coords)]]

    def clipped(self):
        self.expanded()
        self.features[0][1]['bld_nm'] = self.names[0][1]['buld_nm'] = '가상우체국'
        self.model['radius'] = 10
        cut = box(0, 0, 10, 10).intersection(Point(0, 0).buffer(10, quad_segs=360))
        self.b.update(name='가상우체국', clipped=True, loops=[list(cut.exterior.coords)])
        self.model['parcels'][0][2] = list(cut.exterior.coords)

    def unchanged(self):
        before = deepcopy(self.model)
        report = self.apply()
        self.assertEqual(report['applied'], 0)
        self.assertEqual(report['candidates'], sum(report['held'].values()))
        self.assertEqual(self.model, before)
        return report

    def overlapping(self):
        self.features[0][1].update(ugrnd_flr='1')
        self.features.append(('second',dict(ugrnd_flr=1,grnd_flr=3,height=11.25,useapr_day='20230101',
                                            archarea=100,totalarea=280),translate(self.g,1,0)))
        self.model['layers'][1]=2
        self.model['buildings'].append(dict(self.b,id='second',height=11.25,estimated=False,
                                             loops=[list(box(1,0,11,10).exterior.coords)]))
        fields=dict(self.fields,대지면적='221',지하층수='1',연면적='280',사용승인일자='20230101')
        with self.csv.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fields)
            writer.writeheader()
            writer.writerow(fields)

    def test_overlap_requires_fresh_geometry_and_matching_title(self):
        self.overlapping()
        self.assertEqual(self.apply()['applied'],0)
        report=registry.apply(self.model,self.csv,footprints=self.features,addresses=self.names,
                              resolve_overlaps=True)
        self.assertEqual(report['applied'],1,report)
        self.assertEqual(report['changes'][0]['previousOutline'],'second')
        self.assertEqual(self.model['buildings'],[self.b])
        self.assertEqual(self.b['height'],11.25)
        self.assertEqual(self.model['omitted'][0][0],'second')

    def test_keep_both_on_conflict(self):
        self.overlapping()
        old=self.features[1][1]
        for key,value in [('useapr_day','20220101'),('ugrnd_flr',2),('totalarea',282),
                          ('archarea',101),('height',13),('grnd_flr',4)]:
            copy=deepcopy(self.model)
            features=[self.features[0],('second',{**old,key:value},self.features[1][2])]
            result=registry.apply(copy,self.csv,footprints=features,addresses=self.names,resolve_overlaps=True)
            self.assertEqual(result['applied'],0,key)
            self.assertEqual(copy,self.model)

    def test_match_once_keep_base_and_geometry(self):
        before = deepcopy(self.b)
        report = self.apply(self.folder)
        self.assertEqual(report['candidates'], 1)
        self.assertEqual(report['applied'], 1)
        self.assertEqual(report['held'], {})
        self.assertFalse(self.b['estimated'])
        self.assertEqual(self.b['height'], 11.25)
        self.assertEqual(self.b['heightSource'], registry.SOURCE)
        self.assertEqual(self.b['heightEvidence']['ledgerId'], self.fields['건축물대장일련번호'])
        self.assertEqual(self.b['heightEvidence']['matchMethod'], 'single_lot')
        self.assertEqual(report['changes'][0], self.b['heightEvidence'])
        self.assertNotIn(str(self.folder), json.dumps(report, ensure_ascii=False))
        for key in ('base', 'loops', 'id', 'addr', 'floors'):
            self.assertEqual(before[key], self.b[key])
        self.assertEqual(self.unchanged()['candidates'], 0)

    def test_adjacent_parcels_require_site_area_and_basement(self):
        self.paired()
        self.write()
        self.unchanged()
        self.expanded(area='143')
        self.unchanged()
        self.expanded(basement='2')
        self.unchanged()
        self.expanded()
        self.model['parcels'].reverse()
        evidence = self.apply()['changes'][0]
        self.assertEqual(evidence['matchMethod'], 'paired_lots')
        self.assertEqual(evidence['parcelIds'], [self.address[:19], self.address[:18] + '2'])
        self.assertEqual(evidence['ledgerSiteAreaM2'], 144)
        self.assertEqual(evidence['parcelAreaM2'], 144)
        self.assertEqual(evidence, self.b['heightEvidence'])

    def test_adjacent_parcels_reject_competing_records(self):
        self.paired()
        self.expanded(secondary=True)
        self.unchanged()
        self.expanded()
        prop = dict(self.names[0][1], bd_mgt_sn=self.address[:18] + '2' + self.address[19:])
        self.names.append(('alt', prop, translate(self.g, 15)))
        self.unchanged()
        self.names.pop()
        self.features.append(('other', {}, box(200000, 545010, 200010, 545011)))
        self.unchanged()
        self.features[-1][1].update(platarea='72', archarea='100')
        self.unchanged()
        self.features[-1][1].update(archarea='10')
        self.assertEqual(self.apply()['applied'], 1)

    def test_adjacent_parcels_reject_duplicate_gap_overlap_or_road(self):
        for coords in [box(4.999, -1, 11, 11), box(5.001, -1, 11, 11)]:
            self.paired()
            self.model['parcels'][1][2] = list(coords.exterior.coords)
            self.unchanged()
        self.paired()
        self.model['parcels'][1][1] = True
        self.unchanged()
        self.paired()
        self.model['parcels'][1][0] = self.address[:19]
        self.unchanged()
        self.paired()
        self.model['radius'] = 15
        self.unchanged()

    def test_radius_clip_full_footprint_for_register_and_visible_part_for_model(self):
        self.clipped()
        before = deepcopy(self.b)
        proof = self.apply()['changes'][0]
        self.assertEqual(proof['matchMethod'], 'radius_clip')
        self.assertEqual(proof['footprintM2'], 100)
        self.assertAlmostEqual(proof['visibleAreaM2'], 78.54, places=2)
        self.assertEqual(proof['visibleIoU'], 1)
        self.assertEqual(proof['visibleParcelFraction'], 1)
        self.assertAlmostEqual(proof['parcelFraction'], .7854, places=4)
        for key in ('loops', 'clipped', 'id', 'base'):
            self.assertEqual(before[key], self.b[key])

    def test_radius_clip_reject_modified_radius_name_geometry_or_hidden_overlap(self):
        self.clipped()
        self.model['radius'] = 11
        self.unchanged()
        self.clipped()
        self.names[0][1]['buld_nm'] = '다른 건물'
        self.unchanged()
        self.clipped()
        self.b['loops'] = [list(box(0, 0, 8, 10).exterior.coords)]
        self.unchanged()
        self.clipped()
        self.features.append(('hidden', {}, box(200009, 545009, 200010, 545010)))
        self.model['omitted'] = [['hidden', 'omitted']]
        self.assertEqual(self.unchanged()['held'], {'누락 윤곽 겹침': 1})

    def test_saved_query_arrays_and_district_folder(self):
        self.write(encoding='cp949')
        file = self.folder / 'LT_C_BLDGINFO.json'
        def feature(item):
            fid, prop, geom = item
            return dict(type='Feature', id=fid, properties=prop, geometry=mapping(geom))
        file.write_text(json.dumps([feature(self.features[0])]), encoding='utf-8')
        file.with_name('LT_C_SPBD.json').write_text(json.dumps(dict(
            type='FeatureCollection', features=[feature(self.names[0])])), encoding='utf-8')
        self.assertEqual(registry.apply(self.model, self.folder, footprints=file)['applied'], 1)

    def test_csv_guards(self):
        for key, value in [('시군구코드명', '서울특별시 강북구'), ('법정동코드명', '다른동'),
                           ('주지번', '2171'), ('부지번', '7'), ('대지구분코드명', '산'),
                           ('새주소주지번', '101'), ('새주소부지번', '3'), ('새주소도로코드명', '다른길'),
                           ('높이', '-3'), ('높이', 'nan'), ('높이', 'inf'), ('높이', '0'),
                           ('높이', '11250'), ('건축면적', '90'), ('지상층수', '4'), ('주부속구분코드명', '부속건축물')]:
            with self.subTest(key=key, value=value):
                self.write(**{key: value})
                self.unchanged()

    def test_duplicate_registry_and_address(self):
        (self.folder / 'copy.csv').write_bytes(self.csv.read_bytes())
        self.assertEqual(self.apply(self.folder)['held'], {'표제부 중복': 1})
        self.names += self.names
        self.unchanged()

    def test_duplicate_address_geometry(self):
        alternate = dict(self.names[0][1], bd_mgt_sn=self.address[:-1] + '2')
        self.names.append(('second.addr', alternate, self.g))
        self.assertEqual(self.unchanged()['held'], {'주소 윤곽 중복': 1})

    def test_incomplete_and_changed_address_layers(self):
        self.model['layers'][2] = 2
        self.assertEqual(self.unchanged()['held'], {'주소 원본 윤곽 불충분': 1})
        self.model['layers'][2] = 1
        self.b.update(iou=.94, offset_m=.3)
        self.assertEqual(self.unchanged()['held'], {'기존 주소 대조 기록 불일치': 1})
        self.names = []
        self.assertEqual(self.unchanged()['held'], {'주소 원본 윤곽 불충분': 1})

    def test_cp949_corruption_never_drops_a_record(self):
        self.write(encoding='cp949')
        h, row = self.csv.read_bytes().splitlines()
        h += b',note'
        row += b',bad\x82'
        self.csv.write_bytes(b'\n'.join([h, row, row]))
        self.assertEqual(self.unchanged()['held'], {'표제부 중복': 1})
        for token in (b'0217', b'11.25'):
            self.csv.write_bytes(b'\n'.join([h, row, row.replace(token, b'\x82')]))
            before = deepcopy(self.model)
            with self.assertRaises(ValueError):
                self.apply()
            self.assertEqual(self.model, before)
        self.csv.write_bytes(b'\n'.join([h, row]))
        self.assertEqual(self.apply()['applied'], 1)

    def test_source_alignment_and_origin(self):
        self.names[0][1]['gro_flo_co'] = '1'
        self.unchanged()
        self.names[0][1]['gro_flo_co'] = '3'
        self.names[0] = (*self.names[0][:2], translate(self.g, 1.6))
        self.unchanged()
        self.names[0] = (*self.names[0][:2], self.g)
        self.model['origin'][0] += 1
        self.unchanged()
        self.model['origin'][0] -= 1
        self.model['parcels'][0][0] = self.address[:18] + '2'
        self.unchanged()

    def test_omitted_and_existing_overlap_guard(self):
        self.model['layers'][1] += 1
        self.model['omitted'].append(['sample.2', '높이·층수 없음'])
        self.assertEqual(self.unchanged()['held'], {'생략 건물 포함 원본 윤곽 불충분': 1})
        self.features.append(('sample.2', {}, translate(self.g, 9)))
        self.assertEqual(self.unchanged()['held'], {'누락 윤곽 겹침': 1})
        self.features[1] = ('sample.2', {}, translate(self.g, 10))
        self.assertEqual(self.apply()['applied'], 1)

    def test_multiple_buildings_even_without_overlap(self):
        self.model['layers'][1] = 2
        self.model['buildings'].append(dict(id='sample.2', estimated=False))
        self.features.append(('sample.2', {}, box(200011,545002,200013,545004)))
        self.assertEqual(self.unchanged()['held'], {'동일 필지 여러 동': 1})

    def test_hold_detailed_clipped_modified_and_registered(self):
        self.b['clipped'] = True
        self.unchanged()
        self.b['clipped'] = False
        self.features[0][1]['height'] = '9'
        self.unchanged()
        self.features[0][1]['height'] = '0'
        self.b['height'] = 9.95
        self.unchanged()
        self.b['height'] = 9.9
        self.model['glbBuildings'] = {'status': 'applied', 'items': [{'index': 0}]}
        self.unchanged()
        self.b['estimated'] = False
        self.assertEqual(self.unchanged()['candidates'], 0)

    def test_missing_originals_and_malformed_register(self):
        self.assertEqual(registry.apply(self.model, self.csv)['held'], {'건물·주소 원본 윤곽 없음': 1})
        before = deepcopy(self.model)
        self.csv.write_text('주소,높이\n임의,12\n', encoding='utf8')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(self.model, before)

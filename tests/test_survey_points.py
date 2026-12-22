"""Survey joins use modeled coordinates only, with no network dependency."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pyproj import Transformer
from jijeokdo.site3d import survey_points as sp


def fixture():
    walk = [[0,0,.2],[12,0,.2],[12,4,.2],[0,4,.2]]
    streets = dict(walk_rule=[walk[:3],[walk[0],walk[2],walk[3]]],
                   furniture=dict(lights=[[2,2,.2,127.,8.]], trees=[]))
    building = dict(id='B1', loops=[[[1,6],[4,6],[4,9],[1,9]]],
                    base=.2, foot=0, height=21., estimated=False)
    return dict(origin=[200000,540000,25.], radius=50, elements=['lights','walk'],
                source='보관 표고', regional=False, flat=False, streets=streets,
                buildings=[building], nodes=[[0,0,0],[20,0,0],[0,20,0]],
                triangles=[[0,1,2]])


LIGHT = 'light,L1,200004,540002,EPSG:5186,현장 확인,,'
BASE = 'building_base,B1,200002,540008,EPSG:5186,현장 확인,25.4,MODEL_EL'


class SurveyTests(TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory()))/'points.csv'
        self.model = fixture()

    def run_rows(self, *rows):
        self.file.write_text('\n'.join([','.join(sp.FIELDS), *rows]), encoding='utf-8-sig')
        return sp.apply(self.model, self.file)

    def test_survey_only_changes_target_attributes(self):
        expected = deepcopy(self.model)
        result = self.run_rows(LIGHT, BASE)
        self.assertEqual((result['status'], result['applied']), ('applied', 2))
        expected['streets']['furniture']['lights'][0] = [4.,2.,.2,127.,8.]
        expected['streets']['registered_lights'] = [dict(index=0, id='L1', source='현장 확인')]
        expected['buildings'][0].update(base=25.4-25, baseSource='현장 확인')
        self.assertEqual(self.model, expected)
        self.assertEqual(self.run_rows(LIGHT, BASE)['applied'], 0)
        self.assertEqual(self.model, expected)

    def test_seoul_and_grade_separation(self):
        x,y = Transformer.from_crs(5186,4326,always_xy=True).transform(200004,540002)
        self.file.write_text(f'관리번호,위도,경도\n\n서울지하차도-1,{y},{x}\nA-1,{y},{x}\nB-2,37,127',
                             encoding='cp949')
        result = sp.apply(self.model, self.file)
        self.assertEqual((result['rows'], result['applied'], result['outside']), (3,1,1))
        self.assertEqual(result['records'][0]['source'], sp.SEOUL)
        self.assertAlmostEqual(self.model['streets']['furniture']['lights'][0][0], 4., places=4)
        self.assertEqual(result['held'], {'지하차도·고가·교량 등 입체 구간':1})

    def test_invalid_ambiguous_and_wrong_support_hold(self):
        cases = [(LIGHT,LIGHT), (LIGHT,LIGHT.replace('L1','L2')),
                 (LIGHT.replace('5186','5179'),), (LIGHT.replace('200004','nan'),),
                 (LIGHT.replace('540002','540005'),), (LIGHT.replace('현장 확인',''),),
                 (BASE.replace('MODEL_EL','GNSS'),), (BASE.replace('B1','B2'),),
                 (BASE.replace('25.4','24.95'),), (BASE.replace('25.4','27.7'),),
                 (BASE.replace('25.4','nan'),), (BASE.replace('540008','540009.5'),)]
        for rows in cases:
            with self.subTest(rows=rows):
                result = self.run_rows(*rows)
                self.assertEqual(result['status'], 'held')
                self.assertEqual(sum(result['held'].values()),len(rows))
                self.assertEqual(self.model, fixture())

    def test_vertical_basis_and_detailed_building(self):
        for extra in [dict(flat=True),dict(regional=True),dict(source=''),dict(triangles=[]),
                      dict(glbBuildings=dict(items=[dict(index=0)]))]:
            with self.subTest(extra=extra):
                self.model = fixture()
                self.model.update(extra)
                self.assertEqual(self.run_rows(BASE)['bases_applied'], 0)
        for key in ('target','clipped'):
            self.model = fixture()
            self.model['buildings'][0][key] = True
            self.assertEqual(self.run_rows(BASE)['bases_applied'], 0)

    def test_light_layer_and_collision_checks(self):
        for key in ('lights','walk'):
            self.model = fixture()
            self.model['elements'].remove(key)
            self.assertEqual(self.run_rows(LIGHT)['lights_applied'], 0)
        self.model = fixture()
        self.model['streets']['furniture']['trees'] = [[5.,2.,.2]]
        self.assertEqual(self.run_rows(LIGHT)['lights_applied'], 0)
        self.model = fixture()
        self.model['streets']['walk_hd'] = self.model['streets'].pop('walk_rule')
        self.model['streets']['supported_outputs'] = [dict(role='walk_hd',support='deck:A',start=0,count=2)]
        self.assertEqual(self.run_rows(LIGHT)['lights_applied'], 0)
        self.model = fixture()
        self.model['detail'] = dict(water=[[2.,100.,0]])
        self.model['linework'] = dict(water=[[[3,1],[5,1],[5,3],[3,3]]])
        self.assertEqual(self.run_rows(LIGHT)['lights_applied'], 0)

    def test_no_partial_apply_on_corrupt_file(self):
        result = self.run_rows(LIGHT, 'bad,line')
        self.assertEqual(result['status'],'held')
        self.assertEqual(self.model, fixture())

    def test_empty_rule_layout_accepts_ground_point_at_exact_xy_once(self):
        street = self.model['streets']
        street['furniture']['lights'] = []
        street['stats'] = {'lights':0, 'trees':3}
        row = LIGHT.replace('540002', '540001')
        result = self.run_rows(row)
        self.assertEqual((result['lights_added'],result['lights_replaced']), (1,0))
        self.assertIn('추정', result['light_assumptions'])
        self.assertIsNone(result['records'][0]['before'])
        self.assertEqual(street['furniture']['lights'], [[4.,1.,.2,-90.,8.]])
        self.assertEqual(street['registered_lights'], [dict(index=0,id='L1',source='현장 확인')])
        self.assertEqual(street['stats'], {'lights':1, 'trees':3})
        self.assertEqual(self.run_rows(row)['applied'], 0)
        self.assertEqual(len(street['furniture']['lights']),1)

    def test_new_and_replacement_indices_do_not_overlap(self):
        street = self.model['streets']
        for face in street['walk_rule']:
            for point in face:
                if point[0] == 12:
                    point[0] = 50
        new = LIGHT.replace('L1','L2').replace('200004','200030')
        shift = LIGHT.replace('200004','200011')
        result = self.run_rows(new, shift)
        self.assertEqual((result['lights_added'],result['lights_replaced']), (1,1))
        self.assertEqual([(r['index'],r['id']) for r in street['registered_lights']], [(1,'L2'),(0,'L1')])
        self.assertEqual([p[0] for p in street['furniture']['lights']], [11.,30.])
        self.assertEqual(street['stats']['lights'],2)
        self.assertEqual(street['furniture']['lights'][0][3:], [127.,8.])

    def test_new_poles_obey_disabled_layers_footprint_and_arm(self):
        for case in ('lights','walk','missing','edge','arm','duplicate','deck'):
            with self.subTest(case=case):
                self.model = fixture()
                street = self.model['streets']
                street['furniture']['lights'] = []
                rows = [LIGHT.replace('540002', '540001')]
                if case in ('lights','walk'):
                    self.model['elements'].remove(case)
                elif case == 'missing':
                    self.model.pop('elements')
                elif case == 'edge':
                    rows = [LIGHT.replace('540002', '540000.04')]
                elif case == 'arm':
                    street['furniture']['guards'] = [[[3.,-.5],[5.,-.5]]]
                elif case == 'duplicate':
                    rows.append(LIGHT.replace('L1','L2').replace('200004','200009'))
                elif case == 'deck':
                    street['walk_hd'] = street['walk_rule']
                    street['supported_outputs'] = [dict(role='walk_hd',support='deck:A',start=0,count=2)]
                before = deepcopy(self.model)
                result = self.run_rows(*rows)
                self.assertEqual(result['lights_applied'], 0)
                self.assertEqual(self.model,before)

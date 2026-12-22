import csv
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from jijeokdo.site3d import actual, measured


class Measured(TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.tmp/'field.csv'
        self.model = dict(origin=[200000,540000,0],buildings=[
            dict(id='B1',loops=[[[0,0],[4,0],[4,3],[0,3]]],height=9.9,estimated=True)],
            streets=dict(registered_lights=[dict(index=0,id='L1',source='inventory')],
                         furniture=dict(lights=[[12,12,0,0,8]])))
        self.rows = [
            ['building','B1',200001,540001,'EPSG:5186',11.5,'','2025-05-14','testing'],
            ['light','L1',200012,540012,'EPSG:5186',8.124,90,'2025-05-14','testing']]

    def apply(self, rows):
        with self.path.open('w',encoding='utf-8-sig',newline='') as f:
            w = csv.writer(f)
            w.writerow(measured.COLUMNS)
            w.writerows(rows)
        return actual.apply(self.model, SimpleNamespace(actual_measured=self.path))['measured']

    def test_measured_and_registered_sources_remain_distinct(self):
        result = self.apply(self.rows)
        self.assertEqual((result['buildings'],result['lights']),(1,1))
        self.assertEqual(self.model['buildings'][0]['height'],11.5)
        self.assertFalse(self.model['buildings'][0]['estimated'])
        self.assertEqual(self.model['streets']['furniture']['lights'],[[12,12,0,90,8.124]])
        self.assertEqual(self.model['streets']['registered_lights'][0]['source'],'inventory')
        self.assertEqual(measured.apply(self.model,self.path)['applied'],0)

    def test_reject_duplicate_wrong_units_and_geometry(self):
        for i,col,bad in ((0,2,200030),(0,5,'nan'),(0,7,'2050-01-01'),(1,2,200013),
                          (1,5,12345),(1,5,8.8888),(1,6,360),(1,7,''),(0,6,45)):
            row = self.rows[i].copy()
            row[col] = bad
            self.assertEqual(self.apply([row])['applied'],0)
        self.assertEqual(self.apply(self.rows*2)['applied'],0)
        self.model['site'] = [[[11,13],[13,13],[13,14],[11,14]]]
        self.assertEqual(self.apply([self.rows[1]])['applied'],0)

    def test_protect_known_building_target_or_detail(self):
        for key,value in [('estimated',False),('target',True),('clipped',True),('heightSource','GIS')]:
            old = deepcopy(self.model)
            self.model['buildings'][0][key] = value
            self.assertEqual(self.apply(self.rows[:1])['applied'],0)
            self.model = old
        self.model['glbBuildings'] = dict(items=[dict(index=0)])
        self.assertEqual(self.apply(self.rows[:1])['applied'],0)

    def test_templates_do_not_count_as_measurements_and_are_not_overwritten(self):
        actual._templates(self.tmp,self.model)
        p = self.tmp/'실측양식'/actual.DEFAULTS['measured']
        self.assertEqual(measured.apply(self.model,p)['applied'],0)
        with p.open('r',encoding='utf-8-sig') as f:
            rows = list(csv.reader(f))
        self.assertEqual([r[1] for r in rows[1:]],['B1','L1'])
        p.write_text('changed',encoding='utf-8')
        actual._templates(self.tmp,self.model)
        self.assertEqual(p.read_text(encoding='utf-8'),'changed')

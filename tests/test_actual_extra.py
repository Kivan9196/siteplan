"""Integration cases for real source precedence, survey units and incremental replay."""
from copy import deepcopy
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from jijeokdo import app
from jijeokdo.site3d import actual, tree_sizes, registered_trees, registered_heights


class Measurements(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))/'field.csv'
        self.model = dict(origin=[200000,540000,19], buildings=[], streets=dict(
            registered_trees=[dict(xyz=[1,2,3], species='은행나무', sheet=1, row=2)],
            furniture=dict(trees=[[1,2,3]], lights=[])))
        self.row = dict(id='T1', x=200001, y=540002, crs='EPSG:5186', species='은행나무',
                        height_m=11, crown_m=5.1, observed_at='2026-01-01', source='test')
        self.args = SimpleNamespace(actual_sizes=self.path)

    def rows(self, *rows):
        with self.path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=tree_sizes.COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def test_exact_height_without_moving_or_editing_prior_rows(self):
        self.rows(dict(self.row, source='=test'))
        old = self.model['streets']['registered_trees'][0]
        result = actual.apply(self.model,self.args)
        self.assertEqual(result['sizes']['applied'],1)
        self.assertNotIn('heightM',old)
        tree = self.model['streets']['registered_trees'][0]
        self.assertEqual((tree['heightM'],tree['crownM'],tree['xyz']), (11,5.1,[1,2,3]))
        self.assertEqual(actual.apply(self.model,self.args),{})
        actual.record(self.path.parent,self.model,{})
        self.assertIn("'=test",(self.path.parent/'가로수_대조.csv').read_text(encoding='utf-8-sig'))
        self.assertNotIn(self.path.name,json.dumps(result,ensure_ascii=False))

    def test_hold_bad_data(self):
        for change in [dict(x=200002.1),dict(species='팽나무'),dict(height_m='nan'),
                       dict(crown_m=-5),dict(observed_at='2999-01-01'),dict(observed_at=''),
                       dict(source=''),dict(crs='EPSG:3857'),dict(id='')]:
            self.rows(dict(self.row,**change))
            self.assertEqual(tree_sizes.apply(self.model,self.path)['applied'],0,change)

    def test_hold_neighbors_and_duplicates(self):
        for extra in [dict(x=200009),dict(id='T2',x=200002.7)]:
            self.rows(self.row,dict(self.row,**extra))
            self.assertEqual(tree_sizes.apply(self.model,self.path)['applied'],0)
        self.rows(self.row)
        self.model['streets']['registered_trees'].append(dict(xyz=[0,1,2],species='버드나무'))
        self.assertEqual(tree_sizes.apply(self.model,self.path)['applied'],0)

    def test_without_registry(self):
        self.rows(self.row)
        self.model['streets'].pop('registered_trees')
        self.assertEqual(actual.apply(self.model,self.args)['sizes']['applied'],0)

    def test_observed_water_terrain_boundary_and_logs(self):
        args = SimpleNamespace(actual_water=self.path)
        self.model['detail'] = dict(observedWater=dict(applied=1, records=[dict(
            stationId='Gauge',observedAt='2025-03-04T01:00:00+09:00',heightEl=11.05)]))
        self.assertEqual(actual.apply(self.model,args)['water']['applied'],0)
        self.assertEqual(actual.apply(self.model,args,new_terrain=True)['water']['applied'],1)
        self.assertIn('EL 11.050',' '.join(actual.describe(self.model)))
        self.assertNotIn('field.csv',app._log_args(['model','--actual-water',str(self.path),
                                                     '--actual-sizes='+str(self.path)]))

    def test_replay_existing_ledger_preserves_history_and_rejects_duplicate(self):
        self.rows(self.row)
        args = SimpleNamespace(actual_heights=self.path)
        self.model['realSources'] = dict(heights=dict(applied=1,sha256='first',changes=[dict(ledgerId='1')]))
        report = dict(applied=1,candidates=2,changes=[dict(ledgerId='1')])
        with patch.object(registered_heights,'apply',return_value=report):
            self.assertEqual(actual.apply(self.model,args),{})
            report['changes'][0]['ledgerId']='2'
            row = actual.apply(self.model,args)['heights']
        self.assertEqual((row['applied'],row['candidates'],row['changes'][0]['sha256']),(2,3,'first'))

    def test_priority_only_displaces_rule_lights_and_preserves_vacancies(self):
        self.model.update(radius=30)
        street = self.model['streets']
        street.pop('registered_trees')
        a,b,c,d = [-15,-10,1],[15,-10,1],[15,10,1],[-15,10,1]
        street.update(walk_edge=[[a,b,c],[a,c,d]])
        street['furniture'].update(trees=[],lights=[[1,0,1,0,8],[-9,0,1,0,8]])
        from pyproj import Transformer
        gps = Transformer.from_crs(5186,4326,always_xy=True)
        with self.path.open('w',encoding='utf-8',newline='') as stream:
            out = csv.writer(stream)
            out.writerow(registered_trees._FIELDS)
            for x, species in [(0,'팽나무'),(7,'단풍나무'),(-8,'공분')]:
                out.writerow(['시험구','거리',species,*gps.transform(200000+x,540000)])
        locked = deepcopy(self.model)
        locked['streets']['registered_lights']=[dict(index=0)]
        self.assertEqual(registered_trees.apply(locked,self.path,priority=True)['applied'],1)
        self.assertEqual(len(locked['streets']['furniture']['lights']),2)
        args = SimpleNamespace(actual_trees=self.path,registered_trees_only=True)
        self.assertEqual(actual.apply(self.model,args)['trees']['applied'],1)
        args.tree_priority=True
        report = actual.apply(self.model,args)['trees']
        self.assertEqual((report['applied'],report['expandedFrom']), (2,1))
        self.assertEqual(report['held']['빈자리·수종 미확인'],1)
        self.assertEqual(self.model['streets']['furniture']['lights'],[[-9,0,1,0,8]])
        self.assertEqual(actual.apply(self.model,args),{})

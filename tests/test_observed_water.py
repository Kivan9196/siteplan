import csv
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from pyproj import Transformer
from shapely.geometry import box, Polygon

from jijeokdo.site3d import detail, hydro
from jijeokdo.site3d.observed_water import COLUMNS


class Observations(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / '관측.csv'
        self.p = box(199980, 539980, 200020, 540020)
        self.site = box(200030, 540030, 200040, 540040)
        self.area = self.p.buffer(100)
        self.center = (200000, 540000)
        self.face = hydro.WaterFace('river-a', 'river', self.p, 'river', ('a',), self.p.boundary, Polygon())
        self.row = dict(water_id='river-a', station_id='station', x=200000, y=540000,
                        observed_at='2020-01-01T09:00:00+09:00', crs='EPSG:5186', level_m='1.23',
                        zero_el_m='5.284', datum='MODEL_EL', source='시험 표본', coverage_m=30)
        self.fn = lambda xy: np.full(len(xy), 7.5)

    def save(self, *rows, encoding='utf-8-sig'):
        with self.path.open('w', encoding=encoding, newline='') as out:
            writer = csv.DictWriter(out, fieldnames=COLUMNS)
            writer.writeheader()
            for row in rows or [{}]:
                writer.writerow({**self.row, **row})

    def render(self, flat=False, regional=False, observe=True):
        info, _ = detail.constraints([], [self.p], self.fn, self.site, self.area, self.center,
                                     flat, [self.face], regional=regional,
                                     water_observations=self.path if observe else None)
        return info

    def test_gauge_el_tin_and_surface(self):
        self.save()
        info = self.render()
        observed = info['observedWater']
        self.assertEqual(observed['applied'], 1)
        self.assertEqual(observed['sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertAlmostEqual(info['water'][0][0], 6.514)
        surface = self.face.model_data(lambda x, y: (x, y), info['water_sources'][self.face.id])
        self.assertAlmostEqual(surface['heightEl'], 6.514)
        self.assertIn('station', surface['heightBasis'])
        nodes = [[0, 0, 1.], [36, 36, 1.]]
        detail.flatten(nodes, [self.p], info['water'], self.center, 7., self.site)
        self.assertEqual(nodes, [[0, 0, -.486], [36, 36, 1.]])
        self.assertNotIn('observedWater', self.render(observe=False))

    def test_direct_el_lon_lat(self):
        lon, lat = Transformer.from_crs(5186, 4326, always_xy=True).transform(*self.center)
        self.save(dict(x=lon, y=lat, crs='EPSG:4326', level_m=6.3, zero_el_m=''), encoding='cp949')
        record = self.render()['observedWater']['records'][0]
        self.assertEqual(record['heightEl'], 6.3)
        self.assertIsNone(record['zeroElM'])
        self.assertEqual(record['source'], '시험 표본')

    def test_rejections_preserve_previous_stage(self):
        baseline = self.render(observe=False)['water']
        for k, v in (('source', ''), ('water_id', 'river-other'), ('station_id', ''),
                     ('x', 200020), ('y', 540030), ('coverage_m', 28), ('coverage_m', 251),
                     ('coverage_m', 'NaN'), ('crs', 'EPSG:5179'), ('x', 'inf'),
                     ('level_m', 'NaN'), ('level_m', -9999), ('level_m', 12), ('level_m', -5),
                     ('zero_el_m', 'inf'), ('datum', 'MSL'), ('observed_at', '2020-01-01'),
                     ('observed_at', '2900-01-01T00:00:00Z')):
            with self.subTest(k=k, v=v):
                self.save({k: v})
                info = self.render()
                self.assertEqual(info['observedWater']['applied'], 0)
                self.assertEqual(info['water'], baseline)

    def test_priority_and_scope(self):
        self.save()
        for args in ({'regional': True}, {'flat': True}):
            self.assertEqual(self.render(**args)['observedWater']['applied'], 0)
        self.face.height_el = 7.1
        self.assertEqual(self.render()['water'][0][0], 7.1)
        self.assertEqual(self.render()['observedWater']['applied'], 0)
        self.face.height_el = None
        self.face.kind = 'sea'
        self.assertEqual(self.render()['observedWater']['applied'], 0)
        self.face.kind = 'river'
        self.site = self.p
        self.assertFalse(self.render()['water'])
        self.assertEqual(self.render()['observedWater']['applied'], 0)

    def test_inadequate_shore(self):
        self.save()
        self.fn = lambda xy: np.full(len(xy), np.nan)
        self.assertFalse(self.render()['water'])
        self.fn = lambda xy: np.arange(len(xy))
        self.assertEqual(self.render()['observedWater']['applied'], 0)

    def test_duplicates_or_mixed_snapshots(self):
        for row in (dict(station_id='other'), dict(water_id='other'),
                    dict(water_id='other', station_id='other', observed_at='2020-01-01T00:10:00Z')):
            self.save({}, row)
            report = self.render()['observedWater']
            self.assertEqual(report['applied'], 0)
            self.assertEqual(sum(report['held'].values()), 2)
        self.save({}, dict(water_id='other', station_id='other', observed_at='2020-01-01T00:00:00Z'))
        self.assertEqual(self.render()['observedWater']['applied'], 1)

    def test_invalid_file(self):
        self.assertEqual(self.render()['observedWater']['status'], 'held')
        self.path.write_text('water_id,station_id,source\nfoo,2,test', encoding='utf-8')
        self.assertEqual(self.render()['observedWater']['status'], 'held')

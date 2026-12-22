import json
import tempfile
import unittest
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box, mapping

from jijeokdo.site3d import city, hydro
from jijeokdo.site3d.hydro_data import RIVER, fetch_coastline


def no_rivers(layer, *, area):
    return []


def evidence(area, waters=(), land=(), wet=()):
    return dict(coverage=area, water=waters, land=land, wet=wet, tiles=['test'], pixels=10000)


class HydroTests(unittest.TestCase):
    def setUp(self):
        self.area = box(0, 0, 100, 100)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.controls = Path(self.directory.name) / hydro.CONTROL

    def confirm(self, *entries):
        self.controls.write_text(json.dumps(dict(type='FeatureCollection', crs='EPSG:5186', features=[
            dict(type='Feature', id=ident, geometry=mapping(geometry), properties=dict(kind=kind, **props))
            for ident, geometry, kind, props in entries])), encoding='utf-8')

    def solve(self, query=no_rivers, coastline=None, satellite=None, area=None):
        return hydro.resolve(self.area if area is None else area, query, coastline=coastline or (lambda _area: []),
                             controls_path=self.controls, satellite=satellite)

    def test_coastline_closed_only_with_evidence_and_island(self):
        def coastline(_area):
            island = box(64, 30, 78, 55)
            coast = MultiLineString([[(40, -200), (40, 200)], list(island.exterior.coords)])
            return [('a', {}, coast)]

        self.assertEqual(self.solve(coastline=coastline).faces, [])
        self.confirm(('sea-test', Point(90, 80), 'sea', {}))
        h = self.solve(coastline=coastline)
        self.assertEqual(len(h.faces), 1)
        self.assertEqual(h.faces[0].kind, 'sea')
        self.assertAlmostEqual(h.faces[0].polygon.area, 5650)
        self.assertEqual(len(h.faces[0].polygon.interiors), 1)
        self.assertGreater(h.faces[0].clip.length, 200)
        self.assertGreater(h.faces[0].shore.length, 160)
        self.assertTrue(h.faces[0].clip.intersection(h.faces[0].shore).length < .01)
        self.assertEqual(h.terrain_polygons, [])
        self.assertEqual(h.faces[0].source_key, self.solve(coastline=coastline, area=box(0, 0, 110, 110)).faces[0].source_key)

    def test_coast_open_inside_extent_is_held_after_bounded_retry(self):
        calls = []

        def coastline(area):
            calls.append(area.bounds)
            return [('broken', {}, LineString([(20, 20), (80, 80)]))]

        self.confirm(('sea-test', Point(90, 80), 'sea', {}))
        result = self.solve(coastline=coastline)
        self.assertEqual(calls, [(-50., -50., 150., 150.), (-150., -150., 250., 250.)])
        self.assertEqual(result.faces, [])
        model = result.model_data(lambda x, y: (x, y, 0))
        self.assertTrue(any(row['status'] == 'held' and row.get('paths') for row in model['review']))

    def test_conflicting_manual_sea_and_land_evidence_is_held(self):
        self.confirm(('offshore', Point(90, 80), 'sea', {}), ('land', Point(90, 40), 'land', {}))
        shore = lambda _area: [('source', {}, LineString([(40, -200), (40, 200)]))]
        result = self.solve(coastline=shore)
        self.assertFalse(result.faces)
        self.assertTrue(any(row['status'] == 'held' and '충돌' in row['reason'] for row in result.review))

    def test_manual_lake_displaces_lower_source_with_hole_and_preserves_level(self):
        lake = box(15, 15, 65, 65).difference(box(25, 25, 32, 32))
        self.confirm(('lake-test', lake, 'lake', dict(heightEl=18.6, verticalDatum='model-el')))
        h = self.solve(query=lambda _layer, area: [('r', {}, box(10, 10, 80, 80))])
        lake_face = next(face for face in h.faces if face.kind == 'lake')
        river = next(face for face in h.faces if face.kind == 'river')
        self.assertEqual(h.terrain_ids, [river.id])
        self.assertAlmostEqual(lake_face.height_el, 18.6)
        self.assertEqual(len(lake_face.polygon.interiors), 1)
        self.assertFalse(river.polygon.covers(Point(29, 29)))
        self.assertEqual(lake_face.polygon.intersection(river.polygon).area, 0)
        model = h.model_data(lambda x, y: (x, y, 100), {lake_face.id: {'height': 5, 'heightEl': 18.6}})
        self.assertEqual(next(item for item in model['surfaces'] if item['kind'] == 'lake')['height'], 5)

    def test_worldcover_requires_closed_inland_shape_and_keeps_it_a_candidate(self):
        water = box(-45, -20, 80, 75).difference(box(0, 0, 12, 12))
        source = lambda area: evidence(area, [water])
        h = self.solve(satellite=source)
        self.assertEqual(h.faces, [])
        self.assertEqual(len(h.candidates), 1)
        self.assertEqual(h.candidates[0].status, 'candidate')
        self.assertIsNone(h.candidates[0].height_el)
        self.assertTrue(all(row['height'] is None for row in h.model_data(lambda x, y: (x, y, 1))['candidates']))
        close_river = lambda _layer, area: [('r', {}, box(82, 0, 90, 100))]
        self.assertFalse(self.solve(query=close_river, satellite=source).candidates)
        no_coverage = lambda area: evidence(box(0, 0, 100, 100), [water])
        self.assertFalse(self.solve(satellite=no_coverage).candidates)

    def test_missing_or_unusable_river_does_not_turn_into_a_satellite_lake(self):
        water = box(5, 5, 50, 60)

        def missing(_layer, area):
            raise RuntimeError('some upstream data is unavailable')

        invalid = Polygon([(0, 0), (50, 50), (0, 50), (50, 0)])
        source = lambda area: evidence(area, [water])
        for query in (missing, lambda _layer, area: [('invalid-river', {}, invalid)]):
            with self.subTest(query=query):
                report = self.solve(query=query, satellite=source)
                self.assertFalse(report.candidates)
                self.assertFalse(report.faces)
                self.assertTrue(any(row['source'] == RIVER for row in report.review))

    def test_consistent_river_repair_records_source_and_preserves_hole(self):
        ring = [(-10, 0), (20, 0), (20, -10), (20, 0), (90, 0), (90, 90), (-10, 90), (-10, 0)]
        river = Polygon(ring, [box(40, 40, 50, 60).exterior.coords])
        self.assertFalse(river.is_valid)
        result = self.solve(query=lambda _layer, area: [('original', {}, river)])
        self.assertEqual(len(result.faces), 1)
        self.assertEqual(len(result.faces[0].polygon.interiors), 1)
        self.assertEqual(result.faces[0].source_ids, ('original',))
        self.assertTrue(any(record['id'] == 'original' and record['status'] == 'substituted'
                            for record in result.review))

    def test_landuse_is_never_water_and_satellite_failure_retains_official_layers(self):
        def query(layer, *, area=None):
            return [('pk', {'lcl_nam': '공원'}, self.area)] if layer.endswith('153') else []

        def fail(_area):
            raise TimeoutError

        layers, _, hydrology = city.context_with_hydro(query, self.area, coastline=lambda _area: [], satellite=fail)
        self.assertEqual(len(layers['parks']), 1)
        self.assertEqual(layers['water'], [])
        self.assertNotEqual(city.land_code('1유'), 2)
        self.assertNotEqual(city.land_code('2구'), 2)
        self.assertTrue(any(row['status'] == 'failed' for row in hydrology.sources))

    def test_wfs_transforms_lines_and_detects_wrong_crs(self):
        area = box(200000, 500000, 200100, 500100)
        web = Transformer.from_crs(5186, 3857, always_xy=True)
        a, b = web.transform(200020, 499800), web.transform(200040, 500200)

        def reader(params):
            self.assertEqual(params['srsname'], 'EPSG:3857')
            return dict(type='FeatureCollection', numberMatched=1, crs={'properties': {'name': 'EPSG:3857'}},
                        features=[dict(id='ref', geometry=mapping(LineString([a, b])), properties={})])

        result = fetch_coastline(area, web, 'test-key', 'http://localhost', reader=reader)
        self.assertEqual(result[0][0], 'ref')
        self.assertAlmostEqual(result[0][2].coords[0][0], 200020, places=5)

        def bad(params):
            payload = reader(params)
            payload['crs']['properties']['name'] = 'EPSG:4326'
            return payload

        with self.assertRaisesRegex(ValueError, '좌표계'):
            fetch_coastline(area, web, 'test-key', 'http://localhost', reader=bad)


if __name__ == '__main__':
    unittest.main()

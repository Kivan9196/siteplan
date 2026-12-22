import json
import tempfile
import unittest
from pathlib import Path

import ezdxf
from shapely import Polygon, box
from shapely.ops import unary_union

from jijeokdo.site3d import diagnostics, elements, export_cad, grading, water_output


class CityOutputTests(unittest.TestCase):
    def setUp(self):
        self.site = box(.2, .2, .8, .8)
        self.data = {
            'origin': [0, 0, 100], 'cadOrigin': [0, 0], 'elements': elements.enabled(),
            'nodes': [[x, y, x * .25 + 1, x / 10, y / 10] for x, y in [(0,0),(10,0),(10,10),(0,10)]],
            'triangles': [[0,1,2],[0,2,3]], 'site': [],
            'siteArea': self.site.area, 'contours': [], 'spots': [], 'buildings': [],
            'supports': {'surfaces': [], 'decisions': [], 'counts': {}},
        }
        grading.clip_terrain(self.data, self.site)
        self.polygon = box(2, 2, 8, 8).difference(box(4, 4, 6, 6))
        self.row = dict(id='lake-qa', source='QA', kind='lake', status='accepted', height=.8, heightEl=100.8,
                        heightBasis='QA', area=self.polygon.area, loops=self.loops(self.polygon),
                        shore=self.loops(self.polygon), clip=[])
        self.hydro = dict(surfaces=[self.row], review=[], sources=[dict(source='QA',status='ok',count=1)],
                         candidates=[dict(id='candidate-qa', source='WorldCover 2021', kind='lake', status='candidate',
                                          loops=self.loops(box(1,4,2,5)))])

    @staticmethod
    def loops(geometry):
        return [list(ring.coords) for ring in (geometry.exterior, *geometry.interiors)]

    @staticmethod
    def uv(x, y):
        return x / 10, y / 10

    def init_geometry(self):
        wet = water_output.prepare(self.data, self.hydro, self.site, lambda x,y:[x,y,x * .25 + 1])
        water_output.separate_terrain(self.data, wet, self.uv)

    def test_land_water_and_island_geometry_stay_separate(self):
        self.init_geometry()
        faces = [Polygon([self.data['nodes'][i][:2] for i in ids]) for ids in self.data['triangles']]
        land = unary_union(faces)
        self.assertTrue(land.equals(box(0,0,10,10).difference(self.polygon)))
        self.assertAlmostEqual(land.intersection(self.polygon).area, 0)
        self.assertTrue(land.covers(box(4,4,6,6)))
        self.assertAlmostEqual(sum(Polygon(face).area for face in self.row['triangles']), 32)
        self.assertTrue(self.row['bankFaces'])
        self.assertAlmostEqual(self.data['grading']['area'], self.site.area)

    def test_water_options_and_legacy_markings_keep_independent_choices(self):
        self.data['elements'] = elements.enabled(elements.parse('crosswalk,water_surface,water_candidate'))
        self.init_geometry()
        self.assertEqual(len(self.data['triangles']), 2)
        self.assertFalse(self.row['surfaceOutput'])
        self.assertTrue(self.row['shoreOutput'])
        self.assertFalse(self.hydro['candidates'][0]['reviewLines'])
        self.assertNotIn('crosswalk', self.data['elements'])
        self.assertIn('walk', self.data['elements'])

    def test_dxf_uses_shared_water_elevation_and_support_ids(self):
        self.init_geometry()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export_cad.export(root,self.data)
            (root/'model.json').write_text(json.dumps(self.data),encoding='utf8')
            report = diagnostics._report(root)
            document = ezdxf.readfile(root/'대지지형_3D.dxf')
        items = document.modelspace()
        water = items.query('3DFACE[layer=="WATER_SURFACE"]')
        shores = items.query('POLYLINE[layer=="WATER_SHORE"]')
        self.assertEqual(len(water), len(self.row['triangles']))
        self.assertEqual(len(shores), 2)
        self.assertTrue(all(item.get_xdata('SITEPLAN_SITE')[0].value == 'lake-qa' for item in [*water, *shores]))
        self.assertTrue(all(abs(item.dxf.vtx0.z - 100800) < 1e-6 for item in water))
        self.assertEqual(len(items.query('POLYLINE[layer=="WATER_CANDIDATE_WORLDCOVER"]')), 1)
        self.assertTrue(report['hydro']['surfaces'][0]['surfaceOutput'])
        self.assertNotIn('triangles',report['hydro']['surfaces'][0])
        self.assertIn('lake-qa', diagnostics._review_csv(report))

    def test_weld_shore_intersections_at_original_tin_vertex(self):
        welded = water_output._WeldedGround(self.data['nodes'], self.uv)
        self.assertEqual(welded.weld(10.00000001, 10.00000002, 3.5), 2)
        a = welded.weld(7.01, 3.01, 3.5)
        self.assertEqual(welded.weld(7.01000001, 3.01000002, 3.5), a)
        self.assertFalse(water_output._usable([[0,0,0], [1,0,0], [.5,.0000001,0]]))

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Polygon, box

from jijeokdo.site3d import detail, streets, supports, supports_bridge, underpass


def at_elevation(polygon, el):
    return sh.force_3d(polygon, el)


def fixture(elements=('walk', 'lane_lines', 'decks', 'guards')):
    area = box(-40, -40, 40, 40)
    site = box(24, -5, 29, 5)
    water = box(-2, -16, 2, 16)
    deck = box(-12, -3, 12, 3)
    record = SimpleNamespace(id='river:source-1', kind='river', source='공급자', height_el=99.)
    roads = [('차도', 'low', at_elevation(deck, 105.), 3),
             ('차도', 'high', at_elevation(deck, 110.), '3'),
             ('차도', 'held', box(-4, 9, 4, 13), '3'),
             ('보도', 'upper-walk', at_elevation(box(-9, 1.25, 9, 2.1), 110.), ''),
             ('차도', 'under-deck', at_elevation(box(-12, -2, -3, -.9), 100.), '1')]
    flat = lambda xy: np.full(len(xy), 100.)
    info, _ = detail.constraints(roads, [water], flat, site, area, (0,0), False, [record])
    for group in info['decks']:
        for point in group:
            point[2] -= 100.
    data = dict(origin=[0.,0.,100.], elements=list(elements), detail=info, flat=False, regional=False,
                mapWarnings=[], nodes=[[-40,-40,0],[40,-40,0],[40,40,0],[-40,40,0]], triangles=[[0,1,2],[0,2,3]])
    model = supports.Model(data, [water], roads, area, [record])
    return data, model, roads, site, area, water


class SupportTests(unittest.TestCase):
    def test_full_surface_resolution_requires_compatible_height(self):
        data, model, _, _, _, water = fixture()
        low = LineString([(-10, 0, 105), (10, 0, 105)])
        high = LineString([(-10, 0, 110), (10, 0, 110)])
        ground_below = LineString([(-10, -1, 100), (-4, -1, 100)])
        unknown = sh.force_2d(low)
        wrong = LineString([(-10, 0, 105), (0, 0, 102), (10, 0, 105)])
        self.assertEqual([model.resolves(g)[0] for g in (low, high, ground_below, unknown, wrong)],
                         ['deck:low','deck:high','ground',None,None])
        self.assertEqual(model.deck_rows['deck:held']['status'], 'held')
        self.assertTrue(model.water.equals(water))
        sources = model.report()['surfaces']
        self.assertEqual([r['id'] for r in sources], ['ground','river:source-1','deck:low','deck:high','deck:held'])
        self.assertEqual([r['minEl'] for r in sources if 'minEl' in r], [105.,110.])
        self.assertTrue(all(len(tri)==3 for tri in data['detail']['decks']))

    def test_water_projection_keeps_holes_and_narrow_banks(self):
        polygon = box(0, 0, 50, 2).difference(box(10, .7, 11, 1.3))
        area, site = box(-10, -10, 55, 15), box(-5, -5, -3, -3)
        info, anchors = detail.constraints([], [polygon], lambda xy: np.full(len(xy), 10.), site, area, (0,0), False)
        self.assertEqual(info['water'][0][0],10.)
        self.assertTrue(anchors)
        nodes=[[8.,1.,8.], [10.5,1.,8.], [5.,2.2,8.], [12.,.02,8.]]
        detail.flatten(nodes,[polygon],info['water'],(0,0),7.,site,area=area)
        self.assertAlmostEqual(nodes[0][2],3.)
        self.assertEqual(nodes[1][2],8.)
        self.assertEqual(nodes[2][2],8.)
        self.assertGreater(nodes[3][2],3.)

    def test_intersecting_water_with_impossible_deck_is_held(self):
        area, site = box(-20,-20,20,20),box(13,13,15,15)
        river = box(-2,-10,2,10)
        record = SimpleNamespace(id='water:high',kind='river',source='source',height_el=12.)
        bad = ('차도','bad',at_elevation(box(-8,-2,8,2),10.),'3')
        info, _ = detail.constraints([bad],[river],lambda xy:np.full(len(xy),5.),site,area,(0,0),False,[record])
        self.assertFalse(info['decks'])
        model = supports.Model(dict(origin=[0,0,0],detail=info),[river],[bad],area,[record])
        self.assertEqual(model.deck_rows['deck:bad']['status'],'held')
        self.assertTrue(model.water.equals(river))

    def test_low_preflattening_clearance_keeps_surveyed_deck_over_water(self):
        area,site = box(-20,-20,20,20),box(13,13,15,15)
        river = box(-4,-10,8,10)
        record = SimpleNamespace(id='river:defined',kind='river',source='source',height_el=3.)
        halves = [('차도','north',at_elevation(box(-8,-2,0,2),11.),'3'),
                  ('차도','south',at_elevation(box(0,-2,9,2),10.95),'3')]
        info,_ = detail.constraints(halves,[river],lambda xy:np.full(len(xy),10.),site,area,(0,0),False,[record])
        self.assertEqual([row['id'] for row in info['deck_sources']], ['deck:north','deck:south'])
        self.assertAlmostEqual(info['deck_sources'][1]['waterClearance'],7.95)
        self.assertEqual(sh.union_all(sh.polygons(np.array(info['decks'])[:,:,:2])).geom_type,'Polygon')
        unsupported,_ = detail.constraints(halves,[],lambda xy:np.full(len(xy),10.),site,area,(0,0),False)
        self.assertFalse(unsupported['decks'])

    def test_approach_requires_both_measured_edges_and_connected_road_lanes(self):
        data, support, _, site, _, _ = fixture()
        rails = [(dict(id=f'edge-{s}',type='4'),LineString([(12.,s*3,110.),(30.,s*3,110.)])) for s in (-1,1)]
        network = []
        for k,y in (('near',-1.4),('far',1.4)):
            network.extend([(dict(roadtype='3',sectionid='high',tonodeid=k),LineString([(5.,y,110.),(12.,y,110.)])),
                            (dict(roadtype='1',fromnodeid=k),LineString([(12.,y,110.),(30.,y,110.)]))])
        road = box(18,-4,24,4)
        heights = lambda xy: np.where(xy[:,0]>=18.,10.,0.)
        count = len(data['detail']['decks'])
        supports_bridge.attach(support,rails[:1],network,road,site,[],heights)
        self.assertEqual(len(data['detail']['decks']),count)
        supports_bridge.attach(support,rails,network[:2],road,site,[],heights)
        self.assertEqual(len(data['detail']['decks']),count)
        supports_bridge.attach(support,rails,network,road,site,[box(14,-1,15,1)],heights)
        self.assertEqual(len(data['detail']['decks']),count)
        supports_bridge.attach(support,rails,network,road,site,[],heights)
        result = data['detail']['deck_sources'][-1]
        self.assertEqual(result['nodeIds'],['far','near'])
        self.assertEqual(result['railIds'],['edge--1','edge-1'])
        self.assertGreater(result['count'],0)
        self.assertEqual(support.decks['deck:high'].footprint.bounds[2],18.)
        self.assertEqual(support.decks['deck:low'].footprint.bounds[2],12.)

    def test_approach_transition_matches_ground_crease_without_moving_a3(self):
        _, support, _, _, _, _ = fixture()
        deck = support.decks['deck:high']
        copy = deck.triangles.copy()
        rails = np.array([[(x,-3.,10.),(x,3.,10.)] for x in range(12,23,2)])
        ground = sh.STRtree([box(12,-4,24,0),box(12,0,24,4)])

        def heights(xy):
            return 9.45 + np.abs(xy[:,1])*.05

        mesh, quality = supports_bridge._connection_mesh(rails,deck,ground,heights)
        self.assertEqual(quality['endGap'],0.)
        self.assertAlmostEqual(quality['maxAdjustment'],.55)
        self.assertLessEqual(quality['maxGradePct'],12.)
        np.testing.assert_allclose(mesh[-1,:,2],heights(mesh[-1,:,:2]))
        np.testing.assert_allclose(mesh[0,:,2],10.)
        np.testing.assert_array_equal(deck.triangles,copy)
        self.assertIsNone(supports_bridge._connection_mesh(rails[:2],deck,ground,heights))

    def test_regional_sea_uses_reproducible_offshore_height_only(self):
        sea = box(0,0,260,220)
        area,site = box(-20,-20,300,220),box(270,-10,290,10)
        record = SimpleNamespace(id='sea:survey',kind='sea',source='coast',height_el=None)
        def grid(xy):
            return 3.125 + .0001*(xy[:,0]-150)
        params = ([],[sea],grid,site,area,(0,0),True,[record])
        refused,_ = detail.constraints(*params)
        accepted,_ = detail.constraints(*params,regional=True)
        source = accepted['water_sources']['sea:survey']
        self.assertGreater(source['samples'],12)
        self.assertAlmostEqual(source['heightEl'],3.125,places=2)
        self.assertNotEqual(source['heightEl'],0.)
        self.assertEqual(source['offshoreDistance'],30.)
        self.assertFalse(refused['water'])
        rough = lambda xy: 3.125 + .02*(xy[:,0]-150)
        uncertain,_ = detail.constraints([], [sea], rough,site,area,(0,0),True,[record],regional=True)
        self.assertFalse(uncertain['water'])
        def mixed_coast(xy):
            return np.where(xy[:,0]<60.,4.,3.125)
        shifted,_ = detail.constraints([], [sea], mixed_coast,site,area,(0,0),True,[record],regional=True)
        offshore = shifted['water_sources']['sea:survey']
        self.assertEqual((offshore['heightEl'],offshore['offshoreDistance']),(3.125,60.))

    def test_streets_places_selected_deck_geometry_and_keeps_ground_separate(self):
        data, model, roads, site, area, water = fixture()
        def mark(name,z,y):
            geometry = LineString([(-10,y),(10,y)])
            return dict(id=name,kind='503',type='211'), geometry if z is None else at_elevation(geometry,z)
        line_features = [mark('lower-paint',105.,-.65),mark('upper-paint',110.,.65),mark('uncertain',None,0.)]
        line_features.append((dict(id='ground-paint',kind='503',type='211'),LineString([(-10,-1.5,100),(-4,-1.5,100)])))
        boundaries = [(dict(id='upper-rail',type='3'),LineString([(-10,2.7,110),(10,2.7,110)]))]
        fixtures = {'lt_l_b2surfacelinemark':line_features,'lt_l_c3vehicleprotectionsafety':boundaries}
        parcels = [('road',dict(jibun='1도'),box(-30,-5,30,5))]
        with patch.object(streets,'wfs',side_effect=lambda layer,*args:fixtures.get(layer,[])):
            streets.generate(data,area,site,parcels,roads,[],lambda xy:np.zeros(len(xy)),None,'','',
                             on=data['elements'],support_model=model)
        output = data['streets']
        items = output['supported_outputs']
        self.assertEqual({(item['support'],item['role']) for item in items},
                         {('deck:low','mark_hd'),('deck:high','mark_hd'),('deck:high','walk_hd'),('deck:high','guards')})
        for item in items:
            role = item['role']
            group = (output[role][item['color']] if role=='mark_hd' else
                     output['furniture'][role] if role=='guards' else output[role])
            assigned = group[item['start']:item['start']+item['count']]
            level = 5. if item['support']=='deck:low' else 10.
            lift = dict(mark_hd=streets.MARK_LIFT,walk_hd=streets.WALK_LIFT,guards=0.)[role]
            self.assertTrue(assigned)
            self.assertTrue(all(abs(p[2] - level - lift) < 1.e-6 for part in assigned for p in part))
        ground = [face for face in output['mark_hd']['white'] if min(p[2] for p in face) < 1.]
        self.assertTrue(ground)
        self.assertTrue(all(Polygon([p[:2] for p in face]).intersection(water).area < 1.e-8 for face in ground))
        self.assertTrue(any(r['id']=='uncertain' and r['status']=='held' for r in model.report()['decisions']))
        json.dumps(model.report(),allow_nan=False)

    def test_disabled_deck_does_not_drop_supported_ground(self):
        data, model, roads, site, area, water = fixture(elements=('lane_lines',))
        self.assertEqual(model.deck_rows['deck:low']['status'],'disabled')
        self.assertIsNone(model.resolves(LineString([(-10,0,105),(10,0,105)]))[0])
        self.assertEqual(model.resolves(LineString([(-10,0,100),(-4,0,100)]))[0],'ground')
        mark = dict(kind='503',type='211')
        features = [(dict(mark,id='deck'),LineString([(-10,0,105),(10,0,105)])),
                    (dict(mark,id='dry'),LineString([(-10,-1,100),(-4,-1,100)])),
                    (dict(mark,id='wet'),LineString([(-1.5,-8,100),(1.5,-8,100)]))]
        with patch.object(streets,'wfs',side_effect=lambda layer,*args:features if 'b2' in layer else []):
            streets.generate(data,area,site,[],roads,[],lambda xy:np.zeros(len(xy)),None,'','',
                             on=data['elements'],support_model=model)
        actual = data['streets']['mark_hd']['white']
        self.assertTrue(actual)
        self.assertFalse(data['streets']['supported_outputs'])
        self.assertTrue(all(max(p[2] for p in face)<1 and not Polygon([p[:2] for p in face]).intersects(water) for face in actual))
        self.assertTrue(any(row['id']=='wet' and row['status']=='held' for row in model.report()['decisions']))
        model.register_underpasses({'t'},[{'key':'t'}],True)
        self.assertEqual(model.report()['surfaces'][-1]['id'],'underpass:t')

    def test_known_water_protects_opening_but_preserves_lower_link_evidence(self):
        area, site = box(-50,-40,150,40), box(-45,30,-40,35)
        axis = LineString([(0,0,10),(38,0,6),(68,0,6),(106,0,10)])
        rails = [(dict(type='3'),LineString([(0,y,10),(35,y,10)])) for y in (-5,5)]
        network = [(dict(id='under',roadtype='4'),axis)]
        dry = underpass.scan(network,rails,area,site,[])
        wet = underpass.scan(network,rails,area,site,[],box(5,-7,10,7))
        self.assertTrue(dry[2])
        self.assertFalse(wet[2])
        self.assertEqual(wet[0],{'under'})


if __name__ == '__main__':
    unittest.main()

"""Synthetic surveyed profiles. No location, height or section represents a built bridge."""
import copy
import json
import unittest

import numpy as np

from jijeokdo.site3d import bodies, civil21, confidence


def plane(x0,y0,x1,y1,z):
    a,b,c,d=([x0,y0,z],[x1,y0,z],[x1,y1,z],[x0,y1,z])
    return [[a,b,c],[c,d,a]]


def model():
    deck=plane(-10,-3,10,3,8.)
    # One crease along the diagonal. Both sections should be cut at the crease.
    deck[1][1][2]=8.25
    return dict(cityDetail={'enabled':True},origin=[200000,500000,30],site=[],
                nodes=[[-30,-30,0,0,1],[30,-30,0,1,1],[30,30,0,1,0],[-30,30,0,0,0]],
                triangles=[[0,1,2],[0,2,3]],elements=['decks','guards','underpass'],
                detail=dict(decks=deck,deck_sources=[dict(id='deck:one',source='one',start=0,count=2)]))


def row():
    return dict(id='deck:one',source='합성 검증 단면',thickness=.55,
                piers=[dict(xy=[200000,500000],width=1.,length=2.,azimuth=30.,baseEl=29.)],
                rails=[dict(path=[[199991,500002.25],[200009,500002.25]],height=1.,width=.25)])


class SurveySections(unittest.TestCase):
    def test_two_exporters_share_crease_aligned_solids(self):
        from jijeokdo.site3d.rhino_geometry import slab_mesh
        data=model()
        original=copy.deepcopy(data)
        status=civil21.prepare(data,[row()])
        self.assertEqual((status['applied'],status['held'],status['piers'],status['rails']),(1,0,1,1))
        self.assertEqual(status['decks'][0]['minTerrainGapM'],7.45)
        self.assertEqual({k:data[k] for k in original},original)
        for mode in ['projection','geometry']:
            data['scene_mode']=mode
            solids=list(bodies.features(json.loads(json.dumps(data,allow_nan=False))))
            self.assertEqual([r['layer'] for r in solids],[bodies.DECK,bodies.PIER,bodies.PARAPET])
            self.assertEqual([r['support'] for r in solids],['deck:one']*3)
            self.assertEqual(solids[0]['depth'],.55)
            for obj in solids:
                self.assertEqual(confidence.civil(obj,data),'derived')
                geo=slab_mesh(obj,sharp=mode=='geometry')
                self.assertTrue(geo.IsSolid and geo.IsClosed and geo.IsValid)
            pier,rail=solids[1:]
            deck=civil21.Deck(data['detail']['decks'],[0,0])
            for body in [pier,rail]:
                self.assertGreater(body['n'],2)
                points=np.array(body['p'])
                top,bottom=np.split(points,2)
                for upper,lower in zip(top,bottom):
                    p=upper[:2]
                    ids=deck.tree.query(civil21.sh.Point(p),predicate='dwithin',distance=1.e-6)
                    ground=deck.height(p[None,:],ids)[0]
                    if body is pier:
                        self.assertAlmostEqual(lower[2],-1.)
                        self.assertAlmostEqual(upper[2],ground-.55,places=5)
                    else:
                        self.assertAlmostEqual(lower[2],ground,places=5)
                        self.assertAlmostEqual(upper[2],ground+1.,places=5)

    def test_untouched_default_and_disabled(self):
        data=model()
        legacy=list(bodies.features(data))
        self.assertEqual(legacy[0]['depth'],.35)
        self.assertEqual(confidence.civil(legacy[0],data),'estimate')
        self.assertEqual(civil21.prepare(data)['requested'],0)
        self.assertEqual(legacy,list(bodies.features(data)))
        civil21.prepare(data,[row()])
        data['cityDetail']['enabled']=False
        self.assertEqual(legacy,list(bodies.features(data)))
        data['elements']=[]
        self.assertFalse(civil21.prepare(data,[row()])['enabled'])
        self.assertEqual([],list(bodies.features(data)))

    def test_bad_section_keeps_entire_original(self):
        for change in (dict(id='deck:missing'),dict(thickness=8),dict(thickness=float('nan')),
                       dict(rails='bad'),dict(source=''),dict(source='private/file'),dict(unknown=3),
                       dict(piers=[dict(row()['piers'][0],baseEl=31)]),
                       dict(piers=[dict(row()['piers'][0],xy=[0,0])]),
                       dict(piers=row()['piers']*2),dict(rails=row()['rails']*2),
                       dict(rails=[dict(row()['rails'][0],path=[[200000,500000],[200001,500000]])])):
            data=model()
            old=list(bodies.features(data))
            result=civil21.prepare(data,[dict(row(),**change)])
            self.assertEqual((result['applied'],result['held']),(0,1),change)
            self.assertEqual(old,list(bodies.features(data)))
            json.dumps(result,allow_nan=False)

    def test_duplicate_sources_not_resolved_by_order(self):
        data=model()
        self.assertEqual(civil21.prepare(data,[row(),row()])['held'],2)
        self.assertEqual(len(list(bodies.features(data))),1)

    def test_overlaps_and_missing_ground_hold(self):
        footprint=[[[-2,-2],[2,-2],[2,2],[-2,2]]]
        for conflict in [dict(roadFootprint=[footprint]),dict(site=footprint),
                         dict(underpasses=[{'floor':plane(-1,-1,1,1,-4)}]),
                         dict(buildings=[{'loops':footprint}]),dict(flat=True),dict(regional=True),
                         dict(triangles=[[0,1,2]])]:
            data=model()
            data.update(conflict)
            self.assertEqual(civil21.prepare(data,[row()])['held'],1,conflict)
        data=model()
        data['detail']['deck_sources'][0]['waterClearance']=.5
        self.assertEqual(civil21.prepare(data,[row()])['held'],1)

    def test_changed_source_cannot_leave_stale_geometry(self):
        data=model()
        civil21.prepare(data,[row()])
        data['detail']['deck_sources'][0]['id']='deck:gone'
        with self.assertRaisesRegex(ValueError,'조건 변경'):
            list(bodies.features(data))

    def test_crossing_clearance_detects_lower_deck(self):
        data=model()
        data['detail']['decks']+=plane(-2,-10,2,10,7.)
        data['detail']['deck_sources'].append(dict(id='deck:two',start=2,count=2))
        status=civil21.prepare(data,[dict(id='deck:one',source='단면',thickness=1.25)])
        self.assertEqual(status['held'],1)
        pair=status['crossings'][0]
        self.assertEqual(pair['upper'],'deck:one')
        self.assertEqual(pair['lower'],'deck:two')
        self.assertEqual(pair['areaM2'],24.)
        self.assertEqual(pair['minGapM'],.65)
        self.assertEqual(civil21.prepare(data,[row()])['held'],1)  # pier clashes
        status=civil21.prepare(data,[dict(id='deck:one',source='단면',thickness=.8)])
        self.assertEqual(status['crossings'][0]['minGapM'],.2)

    def test_road_under_low_edge_needs_review_without_autofill(self):
        data=model()
        data['roadFootprint']=[[[[-10,-3],[10,-3],[10,3],[-10,3]]]]
        for face in data['detail']['decks']:
            for pt in face:
                pt[2]=.45
        result=civil21.prepare(data,[dict(id='deck:one',source='검사',thickness=.4)])
        self.assertEqual(result['held'],1)
        deck=result['decks'][0]
        self.assertEqual(deck['roadBelowM2'],120.)
        self.assertEqual(deck['status'],'review')
        self.assertAlmostEqual(deck['minTerrainGapM'],.1)
        self.assertEqual(len(list(bodies.features(data))),1)

    def test_underpasses_do_not_connect_if_vertical_order_changes(self):
        data=model()
        new=plane(-2,-10,2,10,8)
        for face in new:
            for p in face:
                p[2]=8+p[1]*.5
        data['detail']['decks']+=new
        data['detail']['deck_sources'].append(dict(id='deck:two',start=2,count=2))
        pair=civil21.prepare(data)['crossings'][0]
        self.assertEqual(pair['status'],'review')
        self.assertIsNone(pair['minGapM'])
        self.assertIsNone(pair['upper'])

    def test_real_lower_connection_requires_both_floor_seams(self):
        data=model()
        a,b=[dict(supportId='underpass:one',floor=face,through=True)
             for face in (plane(-6,-2,-4,2,-4),plane(4,-2,6,2,-4))]
        a['tunnel']=plane(-4,-2,4,2,-4)
        data['underpasses']=[a,b]
        self.assertTrue(civil21.prepare(data)['underpasses'][0]['connected'])
        b['floor']=plane(4,-2,6,2,-4.5)
        result=civil21.prepare(data)['underpasses'][0]
        self.assertFalse(result['connected'])
        self.assertEqual(result['matchedMouths'],1)

import unittest
import numpy as np
from shapely.geometry import box,Polygon
from jijeokdo.site3d import detail,grading


class Precision(unittest.TestCase):
    def setUp(self):
        self.data=dict(origin=[0,0,10],nodes=[[0,0,0],[10,0,1],[10,10,2],[0,10,1]],
                       triangles=[[0,1,2],[0,2,3]])

    def test_transition(self):
        site=box(0,0,10,10)
        grading.clip_terrain(self.data,site)
        grading.transition(self.data,site)
        grade=self.data['grading']
        self.assertAlmostEqual(grade['core_area'],16)
        self.assertAlmostEqual(sum(Polygon([v[:2] for v in t]).area for t in grade['transition']),100)
        for tri in grade['transition']:
            for x,y,z,w in tri:
                self.assertAlmostEqual(z,(x+y)/10)
                self.assertTrue(0<=w<=1)
                if min(x,y,10-x,10-y)<1e-6:
                    self.assertAlmostEqual(w,0)

    def test_narrow(self):
        site=box(2,2,7,9)
        grading.clip_terrain(self.data,site)
        grading.transition(self.data,site)
        self.assertNotIn('transition',self.data['grading'])

    def test_water_bank(self):
        # Shore node keeps its bank height, the band eases down, the interior is water.
        ns=[[0.0001,25,25.0],[7.5,25,20.0],[25,25,15.0],[25,24,-3.0],[57,3,1.0]]
        detail.flatten(ns,[box(0,0,50,50)],[[10,2500,0]],(0,0),10,box(70,70,71,71))
        self.assertAlmostEqual(ns[0][2],25.0,delta=.01)
        self.assertAlmostEqual(ns[1][2],10.0,delta=.01)
        self.assertEqual([p[2] for p in ns[2:]],[0,0,1])

    def test_water_never_above_land_interior(self):
        # A river whose interpolated middle bulges above the banks must lie flat.
        ns=[[x,y,30.0] for x in range(20,181,20) for y in range(20,81,20)]
        detail.flatten(ns,[box(0,0,200,100)],[[5,20000,0]],(0,0),0,box(500,500,501,501))
        self.assertTrue(all(p[2]==5 for p in ns))

    def test_water_level_matches_its_polygon(self):
        # A skipped small polygon must not shift levels onto the wrong river.
        small,river=box(0,0,60,60),box(100,0,300,100)
        fn=lambda pts: np.where(np.asarray(pts)[:,0]<80,np.nan,7.0)
        info,_=detail.constraints([],[small,river],fn,box(900,900,901,901),box(-50,-50,400,200),(0,0),False)
        self.assertEqual([w[2] for w in info['water']],[1])
        ns=[[200,50,40.0]]
        detail.flatten(ns,[small,river],info['water'],(0,0),0,box(900,900,901,901))
        self.assertAlmostEqual(ns[0][2],7.0,places=3)

    def test_clip_arc_is_not_shore(self):
        # Where the model circle cuts the river, the cut edge is open water, not a bank.
        area=box(0,0,100,100)
        river=box(-50,20,100,80).intersection(area)
        ns=[[99.5,50,30.0],[100,50,30.0],[50,20.2,30.0]]
        detail.flatten(ns,[river],[[5,river.area,0]],(0,0),0,box(500,500,501,501),area=area)
        # Inside and exactly on the arc: water. On the real shore: bank height kept.
        self.assertEqual([p[2] for p in ns[:2]],[5,5])
        self.assertGreater(ns[2][2],28)

    def test_deck(self):
        deck=Polygon([(0,0,20),(0,5,21),(5,5,20),(5,0,20)])
        details,samples=detail.constraints([('차도','a',deck,'3')],[],lambda pts: np.zeros(len(pts)),
                                            box(8,8,9,9),box(-10,-10,10,10),(0,0),False)
        self.assertEqual(len(details['decks']),2)
        self.assertFalse(samples)

    def test_road_filter(self):
        p=Polygon([(0,0,1),(0,5,1),(5,5,20),(5,0,1)])
        _,anchors=detail.constraints([('차도','a',p,'')],[],lambda pts: np.zeros(len(pts)),
                                      box(-1,-1,1,1),box(-10,-10,10,10),(0,0),False)
        self.assertTrue(anchors)
        self.assertTrue(all(z==1 and (x or y) for x,y,z in anchors))

    def test_sidewalk_takes_carriageway_z(self):
        # 1.0.1: surveyed sidewalk Z made a step at the curb. Sidewalk and cycle path edges
        # anchor the ground at the carriageway height beside them, carriageway points last.
        road=Polygon([(0,0,0.0),(0,5,0.0),(5,5,0.0),(5,0,0.0)])
        walk=Polygon([(5,0,1.3),(5,5,1.3),(8,5,1.3),(8,0,1.3)])
        details,anchors=detail.constraints([('보도','a',walk,''),('차도','r',road,''),('자전거도로','b',walk,'')],[],
                                            lambda pts: np.zeros(len(pts)),box(-30,-30,-29,-29),box(-50,-50,50,50),(0,0),False)
        self.assertEqual(len(anchors),15)
        self.assertTrue(all(abs(z)<1e-9 for x,y,z in anchors))
        self.assertTrue(all(x<=5 for x,y,z in anchors[-5:]))
        self.assertEqual([r[0] for r in details['profiles']],['보도','차도','자전거도로'])

    def test_sidewalk_far_from_carriageway_adds_nothing(self):
        walk=Polygon([(0,0,1.3),(0,5,1.3),(3,5,1.3),(3,0,1.3)])
        far=Polygon([(40,0,0.0),(40,5,0.0),(45,5,0.0),(45,0,0.0)])
        _,anchors=detail.constraints([('보도','a',walk,''),('차도','r',far,'')],[],
                                      lambda pts: np.zeros(len(pts)),box(-30,-30,-29,-29),box(-50,-50,50,50),(0,0),False)
        self.assertEqual(len(anchors),5)
        self.assertTrue(all(x>=40 for x,y,z in anchors))



    def test_cross_section(self):
        road=Polygon([(0,0,10),(40,0,10),(40,6,10.12),(0,6,10.12)])
        sections=detail.road_sections([('차도','a',road,'1')])
        slopes=[abs(r[-1]) for r in sections if abs(r[-2]-6)<.001]
        self.assertTrue(slopes)
        self.assertTrue(all(abs(v-2)<.001 for v in slopes))

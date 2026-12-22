"""Geometry regressions for multi-level roads, forks and incomplete evidence."""
import unittest
from unittest import mock
from collections import Counter
import numpy as np
import shapely as sh
from shapely.geometry import Point, LineString, Polygon, box
from shapely.affinity import rotate, translate

from jijeokdo.site3d import streets, underpass, paint_guard, junctions, elements


class Underpass(unittest.TestCase):
    site=box(-4,32,3,37)
    area=box(-125,-75,125,75)

    def fixtures(self, depth=5., rev=False):
        road=LineString([(-98,0,10),(-42,0,10-depth),(42,0,10-depth),(98,0,10)])
        protections=[LineString([(a*98,b*7,10),(a*42,b*7,10)]) for b in (-1,1) for a in (1,-1)]
        def path(g):
            return sh.reverse(g) if rev else g
        return [({'id':'low','roadtype':4},path(road))],[({'type':3},path(g)) for g in protections]

    def test_two_ends_in_both_directions_and_rotated(self):
        for rev in (False,True):
            network,rails=self.fixtures(rev=rev)
            rot=lambda rows:[(p,rotate(line,17,origin=(0,0))) for p,line in rows]
            ids,_,a=underpass.scan(rot(network),rot(rails),self.area,self.site,[])
            self.assertEqual(ids,{'low'})
            self.assertEqual(len(a),2)
            self.assertAlmostEqual(a[0].depth,5.)

    def test_skip_ambiguous_rail_and_no_height(self):
        links,rails=self.fixtures()
        for lines in [rails[:1],rails*2,[(p,sh.force_2d(g)) for p,g in rails]]:
            ids,masks,a=underpass.scan(links,lines,self.area,self.site,[])
            self.assertFalse(a)
            self.assertTrue(ids and masks)
        for depth in (0,1,25):
            self.assertFalse(underpass.scan(*self.fixtures(depth),self.area,self.site,[])[2])

    def test_never_cut_through_site_or_building(self):
        _,_,a=underpass.scan(*self.fixtures(),self.area,box(-82,0,-77,3),[box(75,-3,80,3)])
        self.assertEqual(a,[])

    def test_never_infer_a_depression_for_ordinary_road(self):
        links,rails=self.fixtures()
        links[0][0]['roadtype']=1
        self.assertEqual(underpass.scan(links,rails,self.area,self.site,[]),(set(),[],[]))

    def test_keep_mixed_links(self):
        self.assertTrue(underpass.underground(dict(linkid='low'),{'low'}))
        self.assertFalse(underpass.underground(dict(l_linkid='low',r_linkid='up'),{'low'}))
        self.assertFalse(underpass.underground({}, {'low'}))

    def model(self):
        pts=[[-125,-75,0,0,0],[125,-75,0,1,0],[125,75,0,1,1],[-125,75,0,0,1]]
        return dict(nodes=pts,triangles=[[0,1,2],[2,3,0]],origin=[0,0,10],grading={'area':self.site.area})

    def test_3d_floor_has_matching_rim_and_site_area_is_unchanged(self):
        _,_,a=underpass.scan(*self.fixtures(),self.area,self.site,[])
        m=self.model()
        ramps=underpass.build(m,a,self.site)
        self.assertEqual(len(ramps),2)
        self.assertTrue(ramps[0]['tunnel'])
        self.assertTrue(all(r['through'] for r in ramps))
        self.assertAlmostEqual(min(v[2] for q in ramps[0]['tunnel'] for v in q),-5)
        terrain=sh.polygons(np.array(m['nodes'])[m['triangles'],:2])
        total=sh.area(terrain).sum()
        for r in ramps:
            self.assertAlmostEqual(sum(Polygon(p).area for p in r['floor']),Polygon(r['rim']).area,places=4)
            total+=Polygon(r['rim']).area
            edges=Counter(tuple(sorted((tuple(tri[i-1][:2]),tuple(p[:2]))))
                          for tri in r['floor'] for i,p in enumerate(tri))
            ring=r['rim']
            self.assertEqual({k for k,n in edges.items() if n==1},
                             {tuple(sorted((tuple(ring[i-1][:2]),tuple(p[:2])))) for i,p in enumerate(ring)})
        self.assertAlmostEqual(total,self.area.area,places=4)
        self.assertAlmostEqual(sum(Polygon(t).area for t in m['grading']['outside'])+self.site.area,
                               sh.area(terrain).sum(),places=4)

    def test_no_unverified_tunnel_under_site(self):
        _,_,a=underpass.scan(*self.fixtures(),self.area,self.site,[])
        r=underpass.build(self.model(),a,box(-10,-3,10,4))
        self.assertEqual(len(r),2)
        self.assertTrue(all(v['portal'] and 'through' not in v for v in r))


class Guard(unittest.TestCase):
    area=box(-100,-100,100,100)

    def reject(self,links=(),marks=(),centre=(),barriers=(),lower=(),at=0):
        masks=paint_guard.restrictions(links,marks,centre,barriers,lower,[])
        def stripe(x):
            return ('lane_lines',True,streets.ribbon([(x,at),(x+3,at)],.15))
        audit=[]
        self.assertEqual(paint_guard.guarded([stripe(-1),stripe(65)],masks,self.area,audit),[stripe(65)])
        self.assertEqual(len(audit),1)
        return audit[0][-1]

    def test_hairpin_and_uturn_zone(self):
        self.reject(links=[({'roadtype':1},LineString([(-9,-3),(1,-3),(3,0),(1,3),(-9,3)]))])
        self.reject(marks=[({'kind':502},LineString([(-6,3),(6,3)]))])

    def test_fork_merge_and_cadastral_junction(self):
        for sign in (0,-1):
            def line(y):
                p=[(0,0),(15,y)]
                return LineString(p[::-1] if sign else p)
            self.reject(links=[({},line(-4)),({},line(4))])
        self.reject(centre=[({},LineString([(-40,0),(40,0)])),({},LineString([(0,0),(15,25)]))])

    def test_check_lateral_paint_at_physical_edge_and_disabled_markings(self):
        edge=LineString([(0,6),(0,9)])
        self.reject(barriers=[({'type':3},edge)],at=7)
        self.reject(marks=[({'kind':505},edge)],at=7)
        self.reject(lower=[box(-2,-2,20,8)],at=7)

    def test_reject_partly_off_road(self):
        q=streets.ribbon([(0,0),(3,0)],.15)
        self.assertFalse(paint_guard.guarded([('lane_lines',True,q)],[],box(-2,-1,5,.05),[]))

    def test_minimum_is_applied_after_clipping_not_to_internal_segments(self):
        def filtered(xs,mask=()):
            group=streets.ribbon([(x,0) for x in xs],.15)
            return paint_guard.finish([('lane_lines',True,group)],sh.STRtree(mask),self.area,.15,[],junctions.clip)[0]
        for size in (.4,.75,1.49):
            self.assertFalse(filtered([0,size]))
        self.assertTrue(filtered([0,.5,1,1.5,2.5,3]))
        self.assertFalse(filtered([0,3],[box(1,-1,2,1)]))
        self.assertAlmostEqual(sum(g.area for g in filtered([0,3],[box(2,-1,4,1)])['lane_lines']),.30)

    def test_lower_paint_removed_but_surface_crossing_retained(self):
        g=LineString([(-80,0),(80,0)])
        marks=[(dict(kind='503',type='211',l_linkid='low',id='bad'),g),
               (dict(kind='503',type='211',l_linkid='upper',id='good'),LineString([(0,-5),(0,5)]))]
        layers={'lt_l_a2link':[(dict(roadtype=4,id='low'),g)],'lt_l_b2surfacelinemark':marks,
                'lt_l_sprd':[({'road_bt':'20'},g)]}
        data=dict(origin=[0,0,0],mapWarnings=[])
        with mock.patch.object(streets,'wfs',side_effect=lambda name,*args:layers.get(name,[])):
            streets.generate(data,self.area,box(0,40,5,50),[(1,{'jibun':'도'},box(-100,-10,100,10))],
                             [],[],lambda xy:np.zeros(len(xy)),None,'','',on=['lane_lines'])
        s=data['streets']
        self.assertEqual(s['stats']['lower_marks'],1)
        self.assertFalse(s['mark_rule']['white'])
        self.assertTrue(s['mark_hd']['white'])
        self.assertLess(np.abs(np.array(s['mark_hd']['white'])[:,:,0]).max(),.08)
        self.assertNotIn('underpass',elements.enabled(['underpass']))

    def test_incomplete_network_does_not_trigger_fallback_paint(self):
        data=dict(origin=[0,0,0],mapWarnings=[])
        def get(name,*args):
            if name=='lt_l_sprd':
                return [({'road_bt':'20'},LineString([(-80,0),(80,0)]))]
            if name=='lt_l_a2link':
                args[-1].append(name+' 조회 미완료')
            return []
        with mock.patch.object(streets,'wfs',side_effect=get):
            streets.generate(data,self.area,box(0,40,5,50),[(1,{'jibun':'도'},box(-100,-10,100,10))],
                             [],[],lambda xy:np.zeros(len(xy)),None,'','',on=['lane_lines','centre'])
        self.assertFalse(any(data['streets']['mark_rule'].values()))
        self.assertIn('추정 도색 생략',data['mapWarnings'][-1])

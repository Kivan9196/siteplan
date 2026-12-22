"""Road/block partition and a shared closed body contract for both exporters."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from shapely.geometry import Polygon, box
from jijeokdo.site3d import bodies as b


def ground():
    return dict(nodes=[[x,y,x*.1+y*.2,x/10,y/10] for x,y in [(0,0),(10,0),(10,10),(0,10)]],
                triangles=[[0,1,2],[0,2,3]],
                roadFootprint=b.footprint([box(104,199,106,211)],(100,200)))


class Bodies(unittest.TestCase):
    def closed(self,row):
        edges = Counter((u,v) for t in row['f'] for u,v in zip(t,t[1:]+t[:1]))
        for (u,v),n in edges.items():
            self.assertNotEqual(u,v)
            self.assertEqual(n,1)
            self.assertEqual(edges[v,u],1)
        p = np.array(row['p'])[:,:3]
        volume = sum(np.dot(p[t[0]],np.cross(p[t[i]],p[t[i+1]])) for t in row['f']
                     for i in range(1,len(t)-1))/6
        self.assertGreater(volume,0)
        if 'area' in row:
            self.assertAlmostEqual(row['area']*row['depth'],volume)

    def test_cuts_keep_plane_and_uv_and_make_two_independent_blocks(self):
        rows = list(b.terrain(ground()))
        self.assertEqual(Counter(r['layer'] for r in rows),{b.BLOCK:2,b.ROAD:1})
        for row in rows:
            self.closed(row)
            road = row['layer']==b.ROAD
            self.assertEqual(row['area'],20 if road else 40)
            self.assertEqual(row['depth'],.2 if road else .3)
            for x,y,z,u,v in row['p'][:len(row['p'])//2]:
                self.assertAlmostEqual(z,x*.1+y*.2)
                self.assertAlmostEqual(u,x/10)
                self.assertAlmostEqual(v,y/10)

    def test_site_first_and_road_hole(self):
        data = ground()
        data['site'] = [[[0,0,0],[10,0,1],[10,2,1.4],[0,2,.4],[0,0,0]]]
        shape = Polygon(box(0,0,10,10).exterior,[box(3,3,7,7).exterior])
        data['roadFootprint'] = b.footprint([shape],(0,0))
        totals = Counter()
        for row in b.terrain(data):
            self.closed(row)
            totals[row['layer']]+=row['area']
        self.assertEqual(totals,{b.SITE:20,b.ROAD:64,b.BLOCK:16})

    def test_old_parcels_with_holes_and_ortho_tiles(self):
        d = ground()
        del d['roadFootprint']
        d['parcels'] = [['r',True,list(box(2,2,8,8).exterior.coords)],
                        ['r',True,list(box(3,3,7,7).exterior.coords)],
                        ['land',False,list(box(0,0,10,10).exterior.coords)]]
        rows = list(b.terrain(d,[{'ids':[0]},{'ids':[1]}]))
        self.assertEqual(sum(r['area'] for r in rows if r['layer']==b.ROAD),20)
        for r in rows:
            self.closed(r)
            self.assertEqual(set(r['ids']),{r['tile']})

    def test_tapered_sloping_median_guard_and_post(self):
        line = [[0,0,0],[5,0,.5],[5,5,1]]
        d = dict(detail=dict(median=[line]),streets=dict(furniture=dict(guards=[line])))
        rows = list(b.features(d))
        self.assertEqual([r['layer'] for r in rows],[b.MEDIAN]+[b.FENCE]*4)
        for row in rows:
            self.closed(row)
        p = rows[0]['p']
        self.assertAlmostEqual(p[1][1]-p[0][1],.30)
        self.assertAlmostEqual(p[2][1]-p[3][1],.16)
        self.assertAlmostEqual(p[-1][2],1.80)
        d['elements']=[]
        self.assertEqual(list(b.features(d)),[])

    def test_open_surfaces_are_capped_with_no_internal_bulkhead(self):
        tris = [[[0,0,.2],[5,0,.2],[5,5,.2]],[[0,0,.2],[5,5,.2],[0,5,.2]]]
        upright = [[[0,0,0],[0,2,0],[0,2,1],[0,0,1]]]
        d = dict(detail=dict(decks=tris),streets=dict(walk_rule=tris,mark_hd={'white':tris},
                 furniture=dict(bumps=tris)),underpasses=[dict(walls=upright,floor=tris,supportId='lower')],
                 hydro={'surfaces':[dict(id='lake',surfaceOutput=True,triangles=tris,bankFaces=upright)]})
        rows = list(b.features(d))
        self.assertEqual(Counter(r['layer'] for r in rows),
                         {b.DECK:1,b.PAINT:1,b.WALK:1,b.BUMP:1,b.UNDER:2,b.WATER:2})
        for row in rows:
            self.closed(row)
            self.assertEqual(len(row['f']),8)
            if row['layer']==b.WALK:
                self.assertAlmostEqual(min(p[2] for p in row['p']),0.)

    def test_disconnected_supports_and_streaming_plan(self):
        d = ground()
        tri = [[1,1,1],[2,1,1],[2,2,1]]
        d['detail'] = dict(decks=[tri,tri],deck_sources=[dict(id='A',start=0,count=1),
                                                          dict(id='B',start=1,count=1)])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'civil.jsonl'
            b.write_plan(d,path)
            rows = [json.loads(line) for line in path.read_text(encoding='utf8').splitlines()]
        self.assertEqual([r['support'] for r in rows if r['layer']==b.DECK],['A','B'])
        for r in rows:
            self.closed(r)

    def test_matching_opposite_median_returns_one_body_and_keeps_other_side_of_street(self):
        a = [[0,0,0],[3,0,.1],[6,0,.2]]
        other = [[x,.24,z] for x,y,z in reversed(a)]
        far = [[x,4.,z] for x,y,z in reversed(a)]
        pieces = list(b.features({'detail':{'median':[a,other,far]}}))
        self.assertEqual(len(pieces),2)
        self.assertAlmostEqual(pieces[0]['depth'],.24)
        self.assertAlmostEqual(pieces[1]['depth'],.30)
        for piece in pieces:
            self.closed(piece)

    def test_small_paint_fan_and_extraction_are_solid(self):
        d = ground()
        tri = [[0,0,0],[.00011,.00001,0],[.00022,.00003,0]]
        d['streets']={'mark_hd':{'white':[tri]}}
        d['grading']={'inside':[[[0,0,0],[3,0,1],[1,1,1]]]}
        pieces = [r for r in b.generate(d) if r['layer'] in (b.EXTRACT,b.PAINT)]
        self.assertEqual([p['layer'] for p in pieces],[b.EXTRACT,b.PAINT])
        for p in pieces:
            self.closed(p)

    def test_bad_triangle_indices_are_rejected(self):
        d = ground()
        d['triangles'][0][0] = -1
        with self.assertRaises(ValueError):
            list(b.terrain(d))

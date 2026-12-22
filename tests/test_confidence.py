import unittest
from jijeokdo.site3d import confidence as c
from jijeokdo.site3d import bodies as b


class SourceTest(unittest.TestCase):
    def test_height(self):
        row=dict(height=10)
        self.assertEqual(c.building(row),'record')
        row['estimated']=True
        self.assertEqual(c.building(row),'estimate')
        row['review']=True
        self.assertEqual(c.metadata(c.building(row),row['estimated']),dict(confidence='review',inferred='1'))

    def test_civil(self):
        self.assertEqual(c.civil(dict(layer=b.WALK,name='폭원 규칙'),{}),'estimate')
        self.assertEqual(c.civil(dict(layer=b.WATER,support='s'),{}),'review')
        self.assertEqual(c.civil(dict(layer=b.PAINT,role='mark_hd'),{}),'derived')

    def test_saved_triangles(self):
        d=dict(nodes=[[0,0,0],[1,0,2],[0,1,0]],triangles=[[0,1,2]],origin=[0,0,10],
               spots=[[.5,.2,1],[.1,.3,0],[1,1,0],[.05,.01,5]],
               hydro=dict(surfaces=[dict(loops=[[[0,0],[.2,0],[0,.2]]],heightEl=12)]))
        rows=c.spot_check(d)
        self.assertEqual([r['status'] for r in rows],['일치','확인 필요','지형 밖','수면 제외'])
        self.assertAlmostEqual(rows[1]['differenceM'],.2)
        self.assertIsNone(rows[-1]['differenceM'])

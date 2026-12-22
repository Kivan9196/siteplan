import unittest
from jijeokdo.site3d import alternatives as a, rhino_grade as g


def sample():
    pts=[[0,0,0],[2,0,2],[0,2,0],[2,2,2]]
    return dict(origin=[0,0,10],nodes=pts,triangles=[[0,1,2],[2,1,3]],site=[pts[:2]+[pts[3],pts[2]]],
                grading=dict(inside=[pts[:3],[pts[2],pts[1],pts[3]]],area=4,edges=[[0,0,2,0,2,.5,'도로','x']]))


class CompareTest(unittest.TestCase):
    def test_exact_quantities(self):
        d=sample()
        x=a.compare(d,run=5,rates=[10,20,100])
        self.assertEqual(x['recommended'],11)
        for row in x['rows']:
            result=g.plan(d,row['level'])
            for k in ('cut','fill'):
                self.assertAlmostEqual(row[k],result[k])
        r=x['rows'][5]
        self.assertEqual([r[k] for k in ['wall','walk','access','cost']],[6.,10.,.5,630])

    def test_priority(self):
        self.assertEqual(a.compare(sample(),priority='access')['recommended'],10.5)
        self.assertEqual(a.compare(sample(),priority='cost',rates=[1,0,0])['recommended'],11.5)

    def test_gaps(self):
        d=sample()
        d['grading']['edges']=[]
        self.assertIsNone(a.compare(d)['rows'][0]['walk'])
        for kw in [dict(run=-1),dict(priority='cost'),dict(priority='access'),dict(step='nan'),dict(vehicle=1)]:
            with self.assertRaises(ValueError):
                a.compare(d,**kw)
        with self.assertRaises(ValueError):
            a.compare(dict(d,regional=True))

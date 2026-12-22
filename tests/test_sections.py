import unittest
import tempfile
from pathlib import Path
from jijeokdo.site3d import sections as s


def data():
    return dict(origin=[0,0,10],nodes=[[0,0,0],[2,0,2],[0,2,0],[2,2,2]],
                triangles=[[0,1,2],[2,1,3]],site=[[[.5,0],[1.5,0],[1.5,2],[.5,2]]],
                roadFootprint=[[[[0,0],[.2,0],[.2,2],[0,2]]]],
                buildings=[dict(id='B',loops=[[[1.8,0],[2,0],[2,2],[1.8,2]]],height=6,base=1)])


class Sections(unittest.TestCase):
    def test_exact(self):
        d=data()
        p=s.section(d,s.Tin(d),'C',[[0,1],[2,1]],11)
        self.assertEqual(p['wall'],[[[.5,10.5],[.5,11]],[[1.5,11.5],[1.5,11]]])
        self.assertEqual(p['road'][0][-1],[.2,10.2])
        self.assertEqual(p['building'][0]['xy'][2],[2,17])
        self.assertEqual(len(p['cut']),1)
        self.assertEqual(len(p['fill']),1)

    def test_no_bridge(self):
        d=data()
        d['triangles'].pop()
        p=s.section(d,s.Tin(d),'C',[[2,1],[0,1]])
        self.assertEqual(p['terrain'],[[[1,11],[2,10]]])
        self.assertFalse(p['wall'])

    def test_export(self):
        d=data()
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp)
            s.export(d,t,extra=[[[0,1],[2,1]]],defaults=False)
            self.assertTrue((t/'대지단면.pdf').read_bytes().startswith(b'%PDF'))
            self.assertTrue((t/'대지단면.dxf').is_file())
            with self.assertRaises(ValueError):
                s.export(d,t,extra=[[[0,1],[0,1]]],defaults=False)

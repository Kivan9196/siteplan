import unittest
from pathlib import Path
import tempfile
from jijeokdo.site3d import refresh as r


def b(key,x=0,**kw):
    return dict(id=key,loops=[[[x,0],[x+1,0],[x,1]]],height=2,**kw)


class Refresh(unittest.TestCase):
    def test_protect(self):
        old=dict(buildings=[b('A',target=True),b('B',2),b('C',4),b('D',6,heightSource='survey')])
        new=dict(buildings=[b('A',9),b('B',10),b('D',8),b('T'),b('E',5)])
        rows,stats=r.merge_buildings(old,new,['B'])
        self.assertEqual(rows[:4],old['buildings'])
        self.assertEqual(stats['신규 겹침 보류'],['T'])
        self.assertEqual(stats['응답 누락 유지'],['C'])
        self.assertEqual(stats['추가'],['E'])

    def test_missing(self):
        with self.assertRaises(ValueError):
            r.merge_buildings(dict(buildings=[b('A')]),dict(buildings=[]),[])
        with self.assertRaises(ValueError):
            r.merge_buildings(dict(buildings=[b('A')]),dict(buildings=[b('B')]),['typo'])

    def test_separate_source(self):
        old=dict(buildings=[b('B')])
        new=dict(buildings=[b('B',5)])
        out,report=r.combine(old,new,'buildings')
        self.assertNotEqual(old,out)
        self.assertEqual(report['building']['변경'],['B'])
        with self.assertRaises(ValueError):
            r.combine(old,dict(new,origin=[1,0,0]),'roads')

    def test_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)
            p=src/'비교'
            p.mkdir()
            r.history.store(src,'model.json',{'version':1})
            r.history.store(p,'변경예고.json',dict(source=r.hashes(src)))
            self.assertEqual(r.hashes(r.rollback(src,p)),r.hashes(src))
            r.history.store(src,'model.json',{'version':2})
            with self.assertRaises(ValueError):
                r.rollback(src,p)

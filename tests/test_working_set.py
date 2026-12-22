from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from jijeokdo.site3d import working_set as w


def sample():
    def house(x):
        return dict(id=str(x),loops=[[[x,0],[x+1,0],[x+1,1],[x,1]]])
    return dict(buildings=[house(-250),house(65),house(260)],site=[[[0,0],[2,0],[2,2],[0,2]]],
                streets=dict(furniture=dict(lights=[[-403,0,1],[20,1,2],[280,0,1]],trees=[[270,10,2]]),
                             registered_lights=[dict(index=1)],registered_trees=[dict(xyz=[270,10,2])]),
                detail=dict(trees=[]))


class WorkingSet(unittest.TestCase):
    def test_whole_tiles(self):
        data=sample()
        plan=dict(repetitions=dict(lights=[0,2],street_trees=[0],park_trees=[]))
        with patch.object(w.cost_plan,'plan',return_value=plan):
            view,r=w.prepare(data,[(1,0)])
        self.assertEqual(r['placements'],[4,3])
        self.assertEqual(r['buildings'],[3,2])
        self.assertEqual(view['viewPlan']['repetitions']['lights'],[1])
        self.assertEqual(view['streets']['registered_lights'][0]['index'],0)
        self.assertEqual(data,sample())

    def test_bad_tile(self):
        with patch.object(w.cost_plan,'plan',return_value={}):
            with self.assertRaises(ValueError):
                w.prepare(sample(),[(99,99)])

    def test_cache_rechecks(self):
        with tempfile.TemporaryDirectory() as temp:
            src=Path(temp)
            dest=src/'대지검토/001_비교'
            folder=dest/'후보'
            folder.mkdir(parents=True)
            w.history.store(folder,'model.json',sample())
            info=dict(queryKey='A',queried=5,report=dict(warnings=[]),candidate=w.refresh.hashes(folder))
            w.history.store(dest,'변경예고.json',info)
            self.assertIsNotNone(w.refresh.recent(src,'A',6))
            self.assertIsNone(w.refresh.recent(src,'B',6))
            self.assertIsNone(w.refresh.recent(src,'A',3610))
            w.history.store(folder,'model.json',{})
            self.assertIsNone(w.refresh.recent(src,'A',6))

import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PIL import Image

from jijeokdo.site3d import auto_history as ah, corrections, rhino_auto as auto


@skipUnless(importlib.util.find_spec('rhino3dm'),'rhino3dm required')
class RhinoAutoTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.project = Path(temp.name)
        self.folder = self.project/'대지모델링'/'20261221_000000_000000'
        self.folder.mkdir(parents=True)
        tri = [[0,0,.01],[1,0,.01],[0,1,.01]]
        ring = [[0,0,0],[6,0,1],[6,6,1],[0,6,0],[0,0,0]]
        self.data = dict(origin=[200000.,500000.,12.],elements=['centre','street_trees'],
                         nodes=[[0,0,0,0,1],[6,0,1,.75,1],[6,6,1,.75,0],[0,6,0,0,0],[8,0,1,1,1]],
                         triangles=[[0,1,2],[0,2,3],[1,4,2]],site=[ring],siteArea=36,
                         grading=dict(area=36,inside=[ring[:3],[ring[0],ring[2],ring[3]]],
                                      outside=[[[6,0,1,.75,1],[8,0,1,1,1],[6,6,1,.75,0]]]),
                         buildings=[dict(id='a',name='건물',base=.5,height=7,target=False,
                                         loops=[[[1,1],[2,1],[2,2],[1,2]]])],
                         streets=dict(mark_rule={'yellow':[tri,tri[1:]+tri[:1],tri]},
                                      furniture=dict(trees=[[4,4,1]])))
        ah.store(self.folder,'model.json',self.data)
        ah.store(self.folder,'input.json',dict(name='자동 보정'))
        Image.new('RGB',(8,8),'green').save(self.folder/'ground.png')

    def run_case(self,rules=(ah.RULE,),**kwargs):
        path = auto.generate(self.folder,self.project,rules,**kwargs)
        self.assertTrue(path.is_file())
        self.assertTrue((self.folder/auto.MARKER).exists())
        self.assertFalse(list(self.project.rglob('*.skp')))
        return json.loads((self.folder/auto.HISTORY).read_bytes())

    def test_observe_only_and_no_overwrite(self):
        record = self.run_case([])
        self.assertEqual(record['status'],'observed')
        self.assertEqual(record['counts']['proposed'],2)
        self.assertFalse(record['rollbackAvailable'])
        self.assertEqual(record['sourceHash'],record['modelHash'])
        self.assertRaises(ValueError,auto.rollback,self.folder)
        self.assertRaises(ValueError,self.run_case)

    def test_grade_and_reverse_native_mesh(self):
        record = self.run_case(level=12.6)
        self.assertEqual(record['status'],'applied',record['checks'])
        self.assertTrue(record['rollbackAvailable'])
        self.assertEqual(record['counts']['applied'],2)
        self.assertEqual(record['baseline']['paintFaces'],3)
        self.assertEqual(record['result']['paintFaces'],1)
        self.assertEqual(json.loads(record['result']['grade'])['level'],12.6)
        before = {path.name:ah.file_hash(path) for path in self.folder.iterdir()}
        new = auto.rollback(self.folder)
        self.assertNotEqual(new,self.folder)
        self.assertEqual(json.loads((new/'model.json').read_bytes()),self.data)
        self.assertEqual(json.loads((new/auto.HISTORY).read_bytes())['status'],'rolled_back')
        self.assertEqual(before,{path.name:ah.file_hash(path) for path in self.folder.iterdir()})
        self.assertRaises(ValueError,auto.rollback,new)

    def test_manual_lock_blocks_auto(self):
        lock = dict(hash='0'*64,dx=0,dy=0,angle=0,hide=False,
                    ends=[200000,500000,200003,500000],width=2.)
        ah.store(self.project,corrections.FILE,{'locked':lock})
        record = self.run_case()
        self.assertEqual(record['counts']['held'],2)
        self.assertEqual(record['counts']['applied'],0)
        self.assertEqual(record['lockCount'],1)

    def test_failed_candidate_keeps_original_and_demotes_rule(self):
        with patch.object(auto,'_compare',side_effect=ValueError('검증 거부')):
            record = self.run_case()
        self.assertEqual(record['status'],'fell_back')
        self.assertFalse(record['rollbackAvailable'])
        self.assertEqual(record['counts']['applied'],0)
        self.assertEqual(json.loads((self.folder/'model.json').read_bytes()),self.data)
        self.assertEqual(auto._proof(self.folder/auto.MODEL,self.data)['paintFaces'],3)
        self.assertEqual(auto.demoted_rules(self.project),[ah.RULE])
        self.assertEqual(list(self.project.rglob('*.3dm')),[self.folder/auto.MODEL])

    def test_source_and_lock_tamper_prevent_rollback(self):
        self.assertEqual(self.run_case()['status'],'applied')
        for name in ('model.json','input.json','ground.png',auto.HISTORY,auto.MODEL):
            with self.subTest(name=name):
                path = self.folder/name
                original = path.read_bytes()
                path.write_bytes(original+b' ')
                self.assertRaises(ValueError,auto.rollback,self.folder)
                path.write_bytes(original)
        ah.store(self.project,corrections.FILE,{})
        self.assertRaisesRegex(ValueError,'수동 보정',auto.rollback,self.folder)
        self.assertEqual(list(self.folder.parent.iterdir()),[self.folder])

    def test_unsupported_and_corrupt_history(self):
        self.assertRaises(ValueError,auto.generate,self.folder,self.project,['unsupported'])
        (self.folder/auto.HISTORY).write_text('{')
        self.assertEqual(auto.demoted_rules(self.project),[ah.RULE])

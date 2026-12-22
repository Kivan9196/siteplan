import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jijeokdo.site3d import auto_history, auto_verify, cost_plan, run


def report(reduced=False):
    points = [[0,reduced,[1.,0.,0.],'ground',[14,20,25,255],[-.09,-.15,0.,1.95,.15,6.],8 if reduced else 22]]
    return dict(origin=[200000.,550000.,10.],buildings=1,solid=1,triangles=101,site_area_m2=100.,groups=['01','25'],
                costGeometry=dict(definitionFaces=34,definitionEdges=40,expandedFaces=120 if reduced else 142,
                                  expandedEdges=200 if reduced else 220,protected=[['01',None,False,None,[3,2]]],
                                  placed={'lights':{'count':1,'rows':points}},surfaces=[]),
                costTimes=dict(buildSeconds=3.2,reopenSeconds=2.1,pack=None))


class CostRender(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parent = Path(tmp.name)/'project'/'대지모델링'
        self.folder = parent/'20261219_000000_000000'
        self.folder.mkdir(parents=True)
        self.base = report()
        self.proposed = report(reduced=True)
        self.plan = dict(version=1,mode='balanced',repetitions={'lights':[0]},merges=[],summary={},
                         tiles=[{'id':'0,0','x':100,'y':100}],tileSize=200,
                         distanceBands=[{'label':'150–500m','beforeFaces':22,'afterFaces':8}],
                         checks={'wholeTileOnly':True},placements=[{'id':'lights:0','x':200,'y':50}],warnings=[])
        self.write_fixture(self.folder,self.base)
        (self.folder/'model.json').write_bytes(b'{"immutable":true}')
        (self.folder/'대지지형_3D.dxf').write_bytes(b'CAD-original')
        (self.folder/'ground.png').write_bytes(b'ground')

    def write_fixture(self,folder,data):
        for name in ('built.json','reopened.json'):
            auto_history.store(folder,name,data)
        (folder/'대지모델.skp').write_bytes(b'new' if data is self.proposed else b'original')

    def staged(self,folder,*args,**kwargs):
        self.assertTrue(kwargs['skp_only'])
        self.write_fixture(folder,self.proposed)
        self.assertTrue((folder/'cost_plan.json').exists())
        self.assertFalse((folder/'대지지형_3D.dxf').exists())
        return self.proposed,None

    def test_adopt_only_skp_and_compact_validation_artifacts(self):
        hashes = [auto_history.file_hash(self.folder/name) for name in ('model.json','대지지형_3D.dxf')]
        with patch.object(cost_plan,'plan',return_value=self.plan),patch.object(run,'_render',side_effect=self.staged):
            result = run._cost_mode(self.folder,{},dict(detailMode='balanced'),None,None,self.base)
        self.assertEqual(result,self.proposed)
        self.assertEqual([auto_history.file_hash(self.folder/name) for name in ('model.json','대지지형_3D.dxf')],hashes)
        self.assertFalse((self.folder/'cost_plan.json').exists())
        record = json.loads((self.folder/'비용검증.json').read_bytes())
        self.assertEqual((record['status'],record['usedMode']),('verified','balanced'))
        self.assertEqual(record['metrics']['result']['expandedFaces'],120)
        for key in ('tiles','tileSize','distanceBands','checks'):
            self.assertEqual(record['planning'][key],self.plan[key])
        self.assertNotIn('placements',record['planning'])
        placed = json.loads((self.folder/'reopened.json').read_bytes())['costGeometry']['placed']['lights']
        self.assertEqual((placed['count'],placed['reduced']),(1,1))
        self.assertNotIn('rows',placed)

    def test_moved_candidate_falls_back_to_full_file(self):
        self.proposed['costGeometry']['placed']['lights']['rows'][0][2] = [9.,0.,0.]
        with patch.object(cost_plan,'plan',return_value=self.plan),patch.object(run,'_render',side_effect=self.staged):
            result = run._cost_mode(self.folder,{},dict(detailMode='balanced'),None,None,self.base)
        self.assertEqual(result,self.base)
        self.assertEqual((self.folder/'대지모델.skp').read_bytes(),b'original')
        record = json.loads((self.folder/'비용검증.json').read_bytes())
        self.assertEqual(record['status'],'fell_back')
        self.assertEqual(record['planning']['distanceBands'],self.plan['distanceBands'])
        self.assertIn('배치 전개 면 감소 0.0% · 기획 15% 목표 미달',record['warnings'])
        self.assertIn('SKP 저장 용량 감소 0.0% · 기획 10% 목표 미달',record['warnings'])

    def test_balanced_requires_identical_glb_native_output(self):
        self.base['glbBuildings'] = {'applied':1,'faces':24}
        self.proposed['glbBuildings'] = {'applied':1,'faces':23}
        with patch.object(cost_plan,'plan',return_value=self.plan), patch.object(run,'_render',side_effect=self.staged):
            actual = run._cost_mode(self.folder,{},dict(detailMode='balanced'),None,None,self.base)
        record = json.loads((self.folder/'비용검증.json').read_bytes())
        self.assertEqual(actual,self.base)
        self.assertEqual(record['status'],'fell_back')
        self.assertIn('건별 출력 증거가 다릅니다',record['checks'][-1]['detail'])

    def test_full_explicit_skips_balanced_candidate(self):
        with patch.object(run,'_render') as render,patch.object(cost_plan,'plan') as planner:
            run._cost_mode(self.folder,{},dict(detailMode='full'),None,None,self.base)
        render.assert_not_called()
        planner.assert_not_called()
        record = json.loads((self.folder/'비용검증.json').read_bytes())
        self.assertEqual(record['usedMode'],'full')
        self.assertEqual(record['planning']['tileSize'],cost_plan.TILE)
        self.assertTrue(record['planning']['checks']['wholeTileOnly'])
        self.assertFalse(record['warnings'])

    def test_target_warnings_use_verified_size_instead_of_packing_saving(self):
        result = dict(mode='balanced',warnings=[],metrics=dict(full={'bytes':200,'expandedFaces':200},
                      result={'bytes':182,'expandedFaces':175,'pack':{'saved':50}}))
        run._write_cost_evidence(self.folder,result)
        warnings = json.loads((self.folder/'비용검증.json').read_bytes())['warnings']
        self.assertEqual(warnings,['배치 전개 면 감소 12.5% · 기획 15% 목표 미달',
                                  'SKP 저장 용량 감소 9.0% · 기획 10% 목표 미달'])

    def test_face_area_and_exterior_change_are_detected_separately(self):
        rough = [20,10.,0.,0.,10.,15.,12.,-10.,.2,100.,80.,10.]
        self.base['costGeometry']['surfaces'] = [[['22','walk','ground'],rough]]
        self.proposed['costGeometry']['surfaces'] = copy.deepcopy(self.base['costGeometry']['surfaces'])
        changed = self.proposed['costGeometry']['surfaces'][0][1]
        changed[0] -= 1
        self.plan['merges'] = [{}]
        auto_verify.cost(self.base,self.proposed,self.plan)
        changed[5] -= .10
        with self.assertRaisesRegex(ValueError,'외곽 경계'):
            auto_verify.cost(self.base,self.proposed,self.plan)
        self.assertRaises(ValueError,auto_verify.cost_reopen,self.base,self.proposed)


if __name__=='__main__':
    unittest.main()

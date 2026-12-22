from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from jijeokdo.site3d import field_audit as audit, field_report, bodies
from jijeokdo.site3d.extent import ParcelCoverageError


class FieldRecovery(unittest.TestCase):
    def test_nearest_returned_outside_circle_no_implicit_resize(self):
        error=ParcelCoverageError(225,[300,236.9158,245])
        self.assertEqual(error.suggested,240)
        self.assertEqual(error.nearest,236.92)
        self.assertIsNone(ParcelCoverageError(3000,[3000.2]).suggested)
        self.assertIsNone(ParcelCoverageError(225,[]).suggested)
        self.assertIsNone(ParcelCoverageError(0,[235]).nearest)

    def test_missing_parcels_not_conflated_with_success(self):
        first=dict(audit._roster()[0],state='failed',queries=[dict(source='LP_PA_CBND_BUBUN',state='empty')])
        report=dict(samples=[first],radiusComparisons=[])
        args=SimpleNamespace(compare_radius=320,sample=None,limit=1,timeout=4)
        with TemporaryDirectory() as tmp, patch.object(audit,'_execute_sample',
                side_effect=lambda row,*a:row.update(state='generated')):
            audit._compare_samples(args,Path(tmp),report,lambda:None,{})
            self.assertEqual(first['state'],'failed')
            self.assertEqual(report['radiusComparisons'][0]['comparisonStatus'],'recovered')
            args.compare_radius=200
            audit._compare_samples(args,Path(tmp),report,lambda:None,{})
            self.assertEqual(len(report['radiusComparisons']),1)

    def test_empty_layer_not_transport_failure(self):
        warning=['횡단보도 · 자료 없음 또는 조회 미완료']
        self.assertEqual(audit._coverage('해안',{},[],warning)['dataStatus'],'sparse')
        self.assertEqual(audit._coverage('도심',{},[dict(source='b3',state='failed')],warning)['dataStatus'],'partial-source')
        self.assertEqual(audit._coverage('도심',{},[],['a4 일부 누락 가능'])['dataStatus'],'partial-source')

    def test_narrow_paint_coordinate_roundtrip(self):
        tri=[[117.590736,179.898427,-4.72852],[117.066554,179.374244,-4.738689],
             [117.590736,179.898426,-4.72852]]
        body=next(bodies.slabs(bodies.PAINT,'표시',[(0,tri)],'FFFFFF',.012))
        original=np.array(body['p'])
        bodies._paint_frame(body)
        x,y,z,u,v,factor=body['frame']
        q=np.asarray(body['p'])
        q[:,1]/=factor
        q[:,:2]=q[:,:2]@np.array([[u,v],[-v,u]])
        np.testing.assert_allclose(q+[x,y,z],original,rtol=0,atol=1e-10)
        self.assertEqual(body['n'],1)
        self.assertGreater(factor,1)

    def test_rhino_evidence_needs_matching_inputs_and_counts(self):
        hashes={k:'a'*64 for k in ['model.json','input.json','ground.png']}
        sample=dict(id='urban-01',state='generated',metrics=dict(buildings=0),
                    files=[dict(name=k,sha256=v,bytes=10) for k,v in hashes.items()])
        rec=dict(status='verified',modelSha256='a'*64,inputHashes=dict(hashes),solid=0,
                 meshes=2,fileBytes=122,fileSha256='b'*64)
        def count():
            report=field_report.normalize(dict(samples=[sample]),'c'*64,rhino=dict(version=1,results={'urban-01':rec}))
            return report['summary']['rhinoVerified']
        self.assertEqual(count(),1)
        rec['solid']=1
        self.assertEqual(count(),0)
        rec['solid']=0
        rec['inputHashes']['ground.png']='d'*64
        self.assertEqual(count(),0)

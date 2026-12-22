import copy
import json
import unittest

from jijeokdo.site3d import diagnostic_crossings, drive_review, pedestrian


def rectangle(x0,y0,x1,y1):
    return [[x0,y0],[x1,y0],[x1,y1],[x0,y1]]


def faces(x0,y0,x1,y1,z=.2):
    a,b,c,d = [[*p,z] for p in rectangle(x0,y0,x1,y1)]
    return [[a,b,c],[a,c,d]]


def model():
    return dict(origin=[200000.,550000.,10.],elements=['crosswalk','walk','stop','centre','lane_lines'],
                nodes=[[-20,-20,0],[20,-20,0],[20,20,0],[-20,20,0]],triangles=[[0,1,2],[0,2,3]],
                parcels=[['road',True,rectangle(-1,-2.5,11,2.5)]],
                detail=dict(markings=[['501',[[-2,-1,0],[12,-1,0]]]],lines={}),
                streets=dict(bars_xy={'zebra':[rectangle(-.2,-1.8,.2,1.8),rectangle(9.8,-1.8,10.2,1.8)]},
                             walk_rule=faces(-6,-2,-1,2),walk_hd=faces(11.5,-.35,16,1.1),walk_edge=[],
                             approaches=[['zebra','A',None,None,1.,'접속 후보'],['zebra','B',None,None,1.5,'접속 후보']],
                             lane_audit=[['A','B',200005.,550000.,1.8,2.8,'좁은 부분 단축']],
                             paint_audit=[['lane_lines',200005.,550000.,'짧은 점선']],
                             mark_hd={'white':faces(2,-1.7,8,-1.25)},mark_rule={},references={}))


def review(data):
    c = diagnostic_crossings.analyze(data)
    inspector = pedestrian.Reviewer(data)
    p = pedestrian.analyze(data,c,reviewer=inspector)
    return drive_review.analyze(data,c,p,reviewer=inspector)


class DriveReview(unittest.TestCase):
    def test_remeasure_both_ends_and_keep_original_model(self):
        data = model()
        before = copy.deepcopy(data)
        result = review(data)
        row = result['rows'][0]
        alternate = row['candidate']
        self.assertEqual(data,before)
        self.assertEqual(json.loads(json.dumps(result,allow_nan=False)),result)
        self.assertEqual(row['status'],'held')
        self.assertTrue(alternate['improved'])
        self.assertEqual(row['original']['metrics']['landingByEnd'],[3,2])
        self.assertEqual(alternate['metrics']['landingByEnd'],[3,3])
        self.assertEqual(alternate['metrics']['fullBandByEnd'],[True,True])
        self.assertEqual(alternate['shift'],[0.,.3])
        self.assertEqual(alternate['ends'][0]['y'],.3)
        self.assertIn('평면 개선',alternate['reason'])
        self.assertTrue(row['layers']['walk'])
        self.assertIn('정지선 유사 형상 · ID 미확인',row['sourceFindings'])

    def test_protected_crossing_has_no_proposed_edit(self):
        data = model()
        data['streets']['references']['zebra'] = {'edit':{'dx':.5,'dy':0,'hide':False}}
        row = review(data)['rows'][0]
        self.assertEqual(row['status'],'locked')
        self.assertIsNone(row['candidate'])
        data['streets']['references'].clear()
        data['mobilityCorrections'] = [{'id':'zebra','values':{'hide':True}}]
        self.assertEqual(review(data)['rows'][0]['status'],'locked')

    def test_added_ground_conflict_and_loss_of_full_band_are_rejected(self):
        baseline = dict(landingHits=5,landingByEnd=[3,2],offRoadArea=0.,hardOverlapArea=0.,crossingOverlapArea=0.,
                        markOverlapArea=0.,stopGap=None,uturnGap=None,widths=[1.20,1.0],fullBandByEnd=[True,False],
                        heightKnown=False,pedestrianObstacles=[[],[]],supportByEnd=['ground','ground'])
        improved = dict(baseline,landingHits=6,landingByEnd=[3,3],widths=[1.2,1.2],fullBandByEnd=[True,True])
        self.assertTrue(drive_review._comparison(baseline,improved)[0])
        bad = dict(improved,widths=[1.143,1.2],fullBandByEnd=[False,True])
        self.assertIn('연속 보도 띠가 미달',drive_review._comparison(baseline,bad)[1])
        self.assertFalse(drive_review._comparison(baseline,dict(improved,hardOverlapArea=.25))[0])
        self.assertFalse(drive_review._comparison(baseline,dict(improved,pedestrianObstacles=[[],['pole']]))[0])
        self.assertFalse(drive_review._comparison(baseline,dict(improved,supportByEnd=['deck:1','ground']))[0])

    def test_lane_audit_does_not_claim_same_id_generated_lines(self):
        data = model()
        result = review(data)
        lane = result['laneRows'][0]
        self.assertEqual((lane['before'],lane['after']),(1.8,2.8))
        self.assertIsNone(lane['sourceGap'])
        self.assertIsNone(lane['generatedGap'])
        self.assertEqual(lane['generatedStatus'],'판정 불가')
        self.assertTrue(any(row['role']=='stop' and row['coverage'] is None for row in result['paintRows']))
        data['elements'].remove('crosswalk')
        self.assertFalse(review(data)['rows'])

    def test_independent_crossing_overlap_is_a_geometry_finding(self):
        data = model()
        data['streets']['bars_xy']['neighbor'] = [rectangle(-.1,-1.,.4,2.),rectangle(9.9,-1.,10.4,2.)]
        row = next(row for row in review(data)['rows'] if row['id']=='zebra')
        self.assertGreater(row['original']['metrics']['crossingOverlapArea'],0.)
        self.assertIn('인접 횡단과 평면 중첩',row['findings'])
        self.assertTrue(row['reviewRequired'])


if __name__ == '__main__':
    unittest.main()

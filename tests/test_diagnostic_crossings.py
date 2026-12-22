"""Read-only crossing checks against the generated sidewalk top triangles."""
import copy
import json
import unittest

from jijeokdo.site3d.diagnostic_crossings import analyze


def box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def faces(x0, y0, x1, y1):
    a, b, c, d = [[x, y, .2] for x, y in box(x0, y0, x1, y1)]
    return [[a, b, c], [c, d, a]]


def model(a='접속 후보', b='접속 후보'):
    return dict(origin=[200000., 550000., 12.], elements=['crosswalk', 'walk'], streets=dict(
        crossing_audit=[['zebra', 200005., 550000.]],
        approaches=[['zebra', 'A', None, None, 1., a], ['zebra', 'B', None, None, 3.32, b]],
        bars_xy={'zebra': [box(-.2, -2., .2, 2.), box(9.8, -2., 10.2, 2.)]},
        walk_rule=faces(-6., -2., -1., 2.), walk_hd=[], walk_edge=[],
    ))


class CrossingDiagnostics(unittest.TestCase):
    def test_connected_layers_extend_existing_margin(self):
        data = model(b='이격 과다')
        data['streets']['walk_edge'] = faces(13.1242, -4., 13.3163, 4.)
        data['streets']['walk_hd'] = faces(13.3163, -4., 18., 4.)
        before = copy.deepcopy(data)
        result = analyze(data)
        self.assertEqual(data, before)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        row = result['rows'][0]
        self.assertEqual((row['id'], row['x'], row['y'], row['level']), ('zebra', 5., 0., 1))
        a, b = row['ends']
        self.assertEqual([a['side'], b['side']], ['A', 'B'])
        self.assertAlmostEqual(a['hits'][1], 1.)
        for hit in b['hits']:
            self.assertAlmostEqual(hit, 3.1242)
        self.assertEqual((b['old'], b['gap'], b['check'], b['changed']), ('이격 과다', 3.32, '접속 후보', True))
        self.assertIn('경계 추정 보도 3.1242~3.3163m (길이 0.1921m)', b['evidence'])
        self.assertIn('정밀 보도 3.3163~5.2500m', b['evidence'])
        self.assertIn('보도 유형별 첫 유효 구간 3.3163m · 합집합 첫 유효 구간 3.1242m', b['evidence'])
        self.assertTrue(all(-2.3 <= x <= 6.2 and -3.25 <= y <= 3.25 for ring in b['walk'] for x, y in ring))
        self.assertEqual(len(b['bars']), 1)

    def test_side_offsets_are_left_center_right_and_trigger_review(self):
        data = model()
        data['streets']['walk_hd'] = faces(11., -1., 15.25, -.3) + faces(12., -.3, 15.25, .3)
        data['streets']['walk_edge'] = faces(13.5, .3, 15.25, 1.)
        row = analyze(data)['rows'][0]
        self.assertEqual(row['level'], 2)
        for hit, expected in zip(row['ends'][1]['hits'], (3.5, 2., 1.)):
            self.assertAlmostEqual(hit, expected)
        self.assertIn('좌·중앙·우', row['ends'][1]['evidence'])

    def test_short_disconnected_segments_and_curb_do_not_supply_support(self):
        data = model(b='이격 과다')
        data['streets']['walk_edge'] = faces(11., -1., 11.5, 1.) + faces(12., -1., 12.5, 1.)
        data['streets']['walk_hd'] = faces(13.25, -1., 13.85, 1.) + faces(14.7, -1., 16., 1.)
        data['streets']['walk_hd'].append([[10., -1., 0.], [11., -1., 0.], [11., -1., .2], [10., -1., .2]])
        b = analyze(data)['rows'][0]['ends'][1]
        self.assertEqual(b['check'], '접속 후보')
        self.assertAlmostEqual(b['hits'][1], 3.25)
        data['streets']['walk_hd'] = faces(14.7, -1., 16., 1.)
        b = analyze(data)['rows'][0]['ends'][1]
        self.assertEqual(b['hits'], [None, None, None])
        self.assertEqual(b['check'], '연결 미확인')

    def test_unavailable_inputs_are_reported_without_inventing_hits(self):
        data = model()
        data['elements'] = ['crosswalk']
        result = analyze(data)
        self.assertEqual(result['rows'][0]['level'], 4)
        self.assertEqual(result['rows'][0]['ends'][0]['hits'], [None, None, None])
        self.assertIn('보도 생성 꺼짐', result['warnings'][0])
        data['elements'] = ['walk']
        self.assertEqual(analyze(data), dict(rows=[], warnings=['횡단보도 생성 꺼짐']))
        self.assertFalse(analyze(None)['rows'])
        self.assertFalse(analyze({'streets': {'bars_xy': [42]}})['rows'])
        data = model()
        data['streets']['bars_xy']['zebra'][0][0][1] = float('nan')
        result = analyze(data)
        self.assertEqual(result['rows'][0]['level'], 4)
        self.assertTrue(result['warnings'])
        json.dumps(result, allow_nan=False)

    def test_multiple_crossings_and_missing_existing_end(self):
        data = model(a='연결 미확인', b='이격 과다')
        road = data['streets']
        road['walk_hd'] = faces(12., -2., 15., 2.)
        road['bars_xy']['other'] = [box(19.8, -2., 20.2, 2.), box(29.8, -2., 30.2, 2.)]
        road['approaches'].append(['other', 'A', None, None, None, '연결 미확인'])
        result = analyze(data)
        self.assertEqual([(r['id'], r['level']) for r in result['rows']], [('zebra', 0), ('other', 4)])
        self.assertEqual(result['rows'][1]['x'], 25.)
        self.assertFalse(result['rows'][1]['ends'][1]['changed'])

    def test_bridge_sidewalk_is_not_a_ground_crossing_landing(self):
        data = model()
        road = data['streets']
        road['walk_hd'] = faces(11.,-2.,15.,2.) + faces(13.5,-2.,16.,2.)
        road['supported_outputs'] = [dict(role='walk_hd',support='deck:upper',start=0,count=2)]
        b = analyze(data)['rows'][0]['ends'][1]
        self.assertAlmostEqual(b['hits'][1],3.5)
        self.assertEqual(b['check'],'이격 과다')


if __name__ == '__main__':
    unittest.main()

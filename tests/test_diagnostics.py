import csv
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from shapely.affinity import translate
from shapely.geometry import Polygon, mapping

from jijeokdo.site3d import diagnostics
from jijeokdo.site3d.elements import enabled


def ring(left, bottom, right, top):
    return [[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]


def building(ident, edges, name='', **changes):
    row = dict(id=ident, loops=[ring(*edges)], name=name or ident, addr='', base=1, height=9.9,
               estimated=True, floors=3, target=False, clipped=False, iou=.4, offset_m=-1, review=True)
    row.update(changes)
    return row


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.run = self.base / 'source'
        self.run.mkdir()
        self.output = self.base / 'reports'
        self.template = self.base / 'template'
        self.template.mkdir()
        (self.template / 'diagnostic_report.html').write_text(
            '<script type="application/json" id="payload">__AUDIT_DATA__</script>', encoding='utf-8',
        )
        template = patch.object(diagnostics, 'HERE', self.template)
        template.start()
        self.addCleanup(template.stop)
        yard = ring(0, 0, 100, 100)
        hole = ring(10, 10, 90, 90)
        self.model = dict(address='테스트', source='표고점', origin=[200000, 500000, 15], radius=350,
                          site=[yard, hole], siteArea=3600, elements=enabled(['crosswalk']),
                          layers=[3, 5, 2], mapWarnings=['자료 일부 누락'],
                          omitted=[['누락건물', '높이·층수 없음']], triangles=[[0, 1, 2]],
                          buildings=[building('PARCEL', (1, 1, 3, 3), target=True),
                                     building('HOLE', (12, 15, 14, 18)),
                                     building('150-METERS', (250, 20, 300, 50)),
                                     building('OUTSIDE', (250.001, 20, 260, 30)),
                                     building('TOUCH', (100, 70, 105, 72))])
        self.spec = dict(sites=[mapping(translate(Polygon(yard, [hole]), xoff=200000, yoff=500000))],
                         off=['crosswalk'])

    def write_json(self, name, payload):
        (self.run / name).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    def save_inputs(self):
        self.write_json('model.json', self.model)
        self.write_json('input.json', self.spec)

    def generate(self):
        path = diagnostics.generate(self.run, self.output)
        return path, json.loads(path.with_suffix('.json').read_bytes())

    def test_polygon_holes_exact_distance_and_priority(self):
        self.save_inputs()
        _, report = self.generate()
        records = {row['id']: row for row in report['buildings']}
        self.assertEqual(records['HOLE']['distance'], 2)
        self.assertEqual(records['HOLE']['boundaryDistance'], 2)
        self.assertEqual(records['HOLE']['priority'], 2)
        self.assertEqual(records['PARCEL']['distance'], 0)
        self.assertEqual(records['PARCEL']['boundaryDistance'], 1)
        self.assertEqual(records['TOUCH']['distance'], 0)
        self.assertTrue(records['150-METERS']['near'])
        self.assertFalse(records['OUTSIDE']['near'])
        self.assertEqual(records['150-METERS']['distance'], 150)
        self.assertEqual(report['totals']['nearBoth'], 4)
        self.assertFalse(report['crossEnabled'])
        self.assertEqual(report['crossings'], [])
        self.assertTrue(any('대지 경계 일치' in note for note in report['notes']))

    def test_legacy_model_with_disabled_elements_and_missing_evidence(self):
        del self.model['elements']
        self.spec['off'] = ['crosswalk', 'walk']
        self.save_inputs()
        _, report = self.generate()
        self.assertFalse(report['walkEnabled'])
        self.assertFalse(report['crossEnabled'])
        self.assertEqual(report['reopen']['status'], '기존 재열기 확인 자료 부족')
        self.assertIn('reopened.pass', report['reopen']['missing'])
        self.assertEqual(report['csvChecks'][0]['status'], '검토 CSV 없음')
        self.assertEqual(report['omitted'], [{'id': '누락건물', 'reason': '높이·층수 없음'}])
        self.assertIn('자료 일부 누락', report['warnings'])

    def test_csv_disagreement_with_equal_row_counts_and_existing_reopen_record(self):
        self.save_inputs()
        self.write_json('reopened.json', dict(stage='reopened', buildings=5, solid=5, version='26',
                                              triangles=1, origin=self.model['origin'], address=self.model['address']))
        (self.run / 'reopened.pass').write_bytes(b'2026 run')
        (self.run / '대지모델.skp').write_bytes(b'synthetic test file')
        marks = self.run / '횡단접속검토.csv'
        self.model['streets'] = {'approaches': [['cross', 'A', 1, 2, 3.25, '접속 후보']]}
        self.save_inputs()
        with marks.open('w', encoding='utf-8-sig', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['횡단보도ID', '끝', '접속X5186', '접속Y5186', '첫 막대 중심 이격m', '판정'])
            writer.writerow(['cross', 'A', 1, 2, 3.25, '접속 후보'])
        _, report = self.generate()
        check = next(row for row in report['csvChecks'] if row['name'] == marks.name)
        self.assertEqual(check['status'], '일치')
        self.assertEqual(report['reopen']['status'], '기존 재열기 통과 기록 있음')
        self.assertTrue(any('현재 파일과의 동일성은 미확인' in note for note in report['notes']))

        marks.write_text(marks.read_text(encoding='utf-8-sig').replace('접속 후보', '이격 과다'), encoding='utf-8-sig')
        self.model['triangles'].append([1, 2, 3])
        self.save_inputs()
        _, changed = self.generate()
        check = next(row for row in changed['csvChecks'] if row['name'] == marks.name)
        self.assertEqual((check['status'], check['modelRows'], check['csvRows'], check['missing'], check['extra']),
                         ('불일치', 1, 1, 1, 1))
        self.assertEqual(changed['reopen']['differences'], ['triangles'])

    def test_safe_html_and_excel_export(self):
        malicious = '</script><img src=x onerror=alert(1)>&\u2028\u2029'
        formula = ' \t=HYPERLINK("https://example.invalid","test")'
        self.model['address'] = malicious
        self.model['buildings'][0].update(id='\t@SUM(1)', name=formula)
        self.save_inputs()
        path, report = self.generate()
        html = path.read_text(encoding='utf-8')
        self.assertEqual(html.count('</script>'), 1)
        self.assertNotIn('<img', html)
        self.assertNotIn('__AUDIT_DATA__', html)
        payload = html.split('id="payload">', 1)[1].partition('</script>')[0]
        self.assertEqual(json.loads(payload)['title'], malicious)
        self.assertEqual(report['title'], malicious)
        with (path.parent / '도시검토.csv').open(encoding='utf-8-sig', newline='') as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(rows[0]['원본 ID'], "'\t@SUM(1)")
        self.assertEqual(rows[0]['이름'], "'" + formula)
        self.assertEqual(rows[0]['중심 차이(m)'], '')

    def test_repeat_keeps_original_files_and_previous_reports(self):
        self.save_inputs()
        (self.run / '대지모델.skp').write_bytes(b'test bytes')
        (self.run / '대지지형_3D.dxf').write_bytes(b'other test bytes')
        original = {file.name: file.read_bytes() for file in self.run.iterdir()}
        first = diagnostics.generate(self.run)
        first_data = first.read_bytes()
        second = diagnostics.generate(self.run)
        self.assertEqual(first.parent.parent, self.run / '도시진단')
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), first_data)
        self.assertEqual({file.name: file.read_bytes() for file in self.run.iterdir() if file.is_file()}, original)
        report = json.loads(first.with_suffix('.json').read_bytes())
        digests = {record['name']: (record['sha256'], record['bytes']) for record in report['files']}
        for name, contents in original.items():
            self.assertEqual(digests[name], (hashlib.sha256(contents).hexdigest(), len(contents)))

    def test_explicit_reuse_compares_all_artifacts_with_previous_time(self):
        class TestClock(datetime):
            value = datetime(2026, 1, 2, 3, 4, 5, tzinfo=diagnostics.KST)

            @classmethod
            def now(cls, tz):
                value = cls.value.astimezone(tz)
                cls.value += timedelta(minutes=1)
                return value

        self.save_inputs()
        with patch.object(diagnostics, 'datetime', TestClock):
            first = diagnostics.generate(self.run, self.output, reuse=True)
            before = {file.name: file.read_bytes() for file in first.parent.iterdir()}
            self.assertEqual(diagnostics.generate(self.run, self.output, reuse=True), first)
            self.assertEqual({file.name: file.read_bytes() for file in first.parent.iterdir()}, before)
            summary = first.parent / '진단요약.txt'
            summary.write_bytes(b'!' + before[summary.name][1:])
            second = diagnostics.generate(self.run, self.output, reuse=True)
            self.assertNotEqual(second, first)
            self.assertTrue(summary.read_bytes().startswith(b'!'))
            (second.parent / '도시검토.csv').unlink()
            third = diagnostics.generate(self.run, self.output, reuse=True)
            self.assertNotIn(third, (first, second))
            report = third.with_suffix('.json')
            contents = report.read_bytes().replace(b'+09:00', b'+00:00', 1)
            report.write_bytes(contents)
            fourth = diagnostics.generate(self.run, self.output, reuse=True)
            self.assertNotIn(fourth, (first, second, third))
            self.assertEqual(report.read_bytes(), contents)

    def test_reuse_rejects_input_template_and_version_changes(self):
        self.save_inputs()
        previous = diagnostics.generate(self.run, self.output, reuse=True)
        for operation in ('input', 'template', 'version'):
            with self.subTest(operation=operation):
                if operation == 'input':
                    self.model['source'] = '변경 표고 출처'
                    self.save_inputs()
                elif operation == 'template':
                    template = self.template / 'diagnostic_report.html'
                    template.write_text('<div></div>' + template.read_text(encoding='utf-8'), encoding='utf-8')
                version = '99.0' if operation == 'version' else diagnostics.__version__
                with patch.object(diagnostics, '__version__', version):
                    fresh = diagnostics.generate(self.run, self.output, reuse=True)
                    self.assertNotEqual(fresh, previous)
                    self.assertTrue(previous.is_file())
                    self.assertEqual(diagnostics.generate(self.run, self.output, reuse=True), fresh)
                    previous = fresh

    def test_missing_model_leaves_output_uncreated(self):
        with self.assertRaisesRegex(ValueError, 'model.json'):
            diagnostics.generate(self.run, self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()

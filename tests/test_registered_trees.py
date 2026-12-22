"""Street-tree source, clearance and no-change checks. No network or personal settings."""
from copy import deepcopy
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from pyproj import Transformer

from jijeokdo.site3d.registered_trees import apply


_HEADER = ['자치구', '노선', '수종', '좌표(경도)', '좌표(위도)']
_ORIGIN = Transformer.from_crs(4326, 5186, always_xy=True).transform(127., 37.5)
_GPS = Transformer.from_crs(5186, 4326, always_xy=True)


def tree(x=0., y=0., species='느티나무'):
    lon, lat = _GPS.transform(_ORIGIN[0] + x, _ORIGIN[1] + y)
    return ['시험구', '시험로', species, lon, lat]


def site():
    a, b = [-20, -10, 1], [20, -10, 5]
    c, d = [20, 10, 5], [-20, 10, 1]
    return dict(elements=['walk', 'street_trees'], origin=[*_ORIGIN, 20], radius=30,
                streets=dict(walk_edge=[[a, b, c], [a, c, d]],
                             furniture=dict(trees=[[1, 2, 3.1], [-12, 0, 1.8]]), stats=dict(trees=2)))


class RegisteredTreesTests(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.model = site()

    def file(self, *rows, header=_HEADER, encoding='utf-8-sig'):
        path = self.base/'rows.csv'
        with path.open('w', newline='', encoding=encoding) as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        return path

    def test_registered_first_old_distant_stays_and_z_interpolates(self):
        model = self.model
        source = self.file(tree(), tree(5., -1., '은행나무'), tree(0, 12), tree(45), encoding='cp949')
        report = apply(model, source)
        street = model['streets']
        self.assertEqual((report['candidates'], report['applied'], report['on_walk']), (3, 2, 2))
        self.assertEqual(report['held'], {'보도 밖': 1})
        self.assertEqual(report['species'], {'느티나무': 1, '은행나무': 1})
        self.assertEqual((report['removed'], report['retained']), (1, 1))
        self.assertEqual(street['furniture']['trees'], [[0, 0, 3], [5, -1, 3.5], [-12, 0, 1.8]])
        self.assertEqual(street['registered_trees'][1]['row'], 3)
        self.assertEqual(street['stats']['trees'], 3)
        self.assertNotIn(str(self.base), json.dumps(report, ensure_ascii=False))
        self.check_skipped(source)

    def check_skipped(self, source):
        before = deepcopy(self.model)
        report = apply(self.model, source)
        self.assertEqual(report['applied'], 0)
        self.assertEqual(self.model, before)
        return report

    def test_disabled_missing_walk_and_no_overlap(self):
        for enabled in (['street_trees'], ['walk'], []):
            self.model['elements'] = enabled
            self.check_skipped(self.base/'absent.xlsx')
        self.model = site()
        self.check_skipped(self.file(tree(800)))
        self.model['radius'] = 0
        self.model['nodes'] = [[-2, -2, 0], [2, 2, 0]]
        self.check_skipped(self.file(tree(5)))
        self.model['streets']['walk_edge'] = []
        self.check_skipped(self.base/'absent.xlsx')

    def test_duplicate_conflict_and_invalid_coordinates(self):
        source = self.file(tree(), tree(), tree(7), tree(7.1, 0, '은행나무'), tree(9, 0, ''),
                           tree()[:3]+[37., 127.], tree()[:3]+['NaN', 37.], tree(19.95))
        report = apply(self.model, source)
        self.assertEqual((report['applied'], report['invalid_coordinates']), (1, 2))
        self.assertEqual(report['held'], {'등록 중복': 1, '근접점 모호': 2, '수종·관리청 누락': 1, '보도 경계': 1})
        self.assertEqual(self.model['streets']['registered_trees'][0]['row'], 2)

    def test_barriers_and_elevated_walk_hold(self):
        ring = [[-1, -1], [1, -1], [1, 1], [-1, 1]]
        source = self.file(tree())
        for part in [dict(site=[ring]), dict(hydro=dict(surfaces=[dict(loops=[ring])])),
                     dict(underpasses=[dict(rim=ring)]), dict(buildings=[dict(loops=[ring])]),
                     dict(detail=dict(decks=[ring])), dict(detail=dict(trees=[[1, 0, 0]]))]:
            self.model = dict(site(), **part)
            self.check_skipped(source)
        for key, values in [('guards', [[[-1, .1], [1, .1]]]), ('lights', [[1, 1, 2, 90, 5]])]:
            self.model = site()
            self.model['streets']['furniture'][key] = values
            self.check_skipped(source)
        for extra in (dict(bars_xy={'one': [ring]}),
                      dict(approaches=[['id', 'A', *_ORIGIN, 1, '접속 후보']]),
                      dict(walk_hd=site()['streets']['walk_edge'],
                           supported_outputs=[dict(role='walk_hd', start=0, count=2, support='deck:1')]),
                      dict(walk_rule=[[[0, 2, -1], [2, -1, -1], [-2, -1, -1]]])):
            self.model = site()
            self.model['streets'].update(extra)
            self.check_skipped(source)

    def test_bad_source_does_not_mutate(self):
        for header in (_HEADER[:-1], _HEADER + [_HEADER[-1]]):
            before = deepcopy(self.model)
            with self.assertRaises(ValueError):
                apply(self.model, self.file(tree(), header=header))
            self.assertEqual(self.model, before)

    def test_xlsx_shared_strings_and_sparse_columns(self):
        ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        strings = ''.join(f'<si><t>{s}</t></si>' for s in _HEADER)
        headers = ''.join(f'<c r="{c}3" t="s"><v>{i}</v></c>' for i, c in enumerate('ABCFG'))
        path = self.base/'source.xlsx'
        with ZipFile(path, 'w') as book:
            book.writestr('xl/sharedStrings.xml', f'<sst xmlns="{ns}">{strings}</sst>')
            book.writestr('xl/worksheets/sheet22.xml', f'<worksheet xmlns="{ns}"><sheetData>'
                          f'<row r="3">{headers}</row><row r="5">'
                          '<c r="A5" t="inlineStr"><is><t>시험구</t></is></c>'
                          '<c r="C5" t="inlineStr"><is><t>느티나무</t></is></c>'
                          '<c r="F5"><v>127</v></c><c r="G5"><v>37.5</v></c>'
                          '</row></sheetData></worksheet>')
        report = apply(self.model, path)
        self.assertEqual(report['applied'], 1)
        record = report['samples'][0]
        self.assertEqual((record['sheet'], record['row'], record['species'], record['road']),
                         (22, 5, '느티나무', ''))

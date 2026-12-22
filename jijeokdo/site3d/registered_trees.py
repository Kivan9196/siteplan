"""Seoul OA-23040 street tree records, placed only on unambiguous sidewalk tops."""
from collections import Counter
import csv
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from pyproj import Transformer
from shapely import LineString, Point, Polygon, STRtree, union_all

from .pedestrian import _walk_groups, GROUND
from .streets import PAINT_RADIUS, TREE_CLEAR, TREE_STEP, HOUSE_CLEAR, CROSS_CLEAR


DATASET = 'OA-23040'
SOURCE = '서울시 가로수 위치 정보'
_FIELDS = ('자치구', '노선', '수종', '좌표(경도)', '좌표(위도)')
_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_MAX_BYTES = 256 * 1024 * 1024
_PROJECT = Transformer.from_crs(4326, 5186, always_xy=True)
# Half the existing rule interval replaces only estimates in the immediate vicinity.
REPLACE_M = TREE_STEP / 2
TRUNK_M = .15


def _strings(archive):
    if 'xl/sharedStrings.xml' not in archive.namelist():
        return []
    values = []
    with archive.open('xl/sharedStrings.xml') as f:
        events = ET.iterparse(f, events=('start', 'end'))
        _, root = next(events)
        for event, element in events:
            if event == 'end' and element.tag == _NS + 'si':
                values.append(''.join(t.text or '' for t in element.iter(_NS + 't')))
                root.clear()
    return values


def _worksheet(f, strings):
    # Keep XLSX cell references. Blank address/route cells need not be present.
    rows_tag, row_tag = _NS + 'sheetData', _NS + 'row'
    v, t, formula = _NS + 'v', _NS + 't', _NS + 'f'
    rows = None
    for event, row in ET.iterparse(f, events=('start', 'end')):
        if event == 'start' and row.tag == rows_tag:
            rows = row
        if event != 'end' or row.tag != row_tag:
            continue
        cells = {}
        for cell in row:
            key = cell.get('r', '').rstrip('0123456789')
            kind = cell.get('t')
            if not key or cell.find(formula) is not None:
                continue
            value = cell.findtext(v, '')
            if kind == 's':
                if not value.isdecimal() or int(value) >= len(strings):
                    raise ValueError('가로수 원본의 공유 문자열 색인이 올바르지 않습니다.')
                value = strings[int(value)]
            elif kind == 'inlineStr':
                value = ''.join(node.text or '' for node in cell.iter(t))
            cells[key] = value
        yield int(row.get('r', '0')), cells
        row.clear()
        if rows is not None:
            rows.clear()


def _records(rows, sheet):
    columns = None
    for number, row in rows:
        if columns is None:
            names = {v.strip(): k for k, v in row.items()}
            if all(field in names for field in _FIELDS):
                header = [v.strip() for v in row.values()]
                if any(header.count(k) != 1 for k in _FIELDS):
                    raise ValueError('가로수 원본에 중복 열이 있습니다.')
                columns = [names[field] for field in _FIELDS]
            elif number > 15:
                break
            continue
        values = [row.get(c, '').strip() for c in columns]
        if any(values):
            yield sheet, number, *values
    if columns is None:
        raise ValueError('가로수 원본 열을 확인하세요. 필요한 열은 ' + ', '.join(_FIELDS) + '입니다.')


def _read(path):
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError('가로수 파일이 너무 큽니다.')
    if path.suffix.lower() == '.csv':
        with path.open('rb') as raw:
            try:
                for _ in range(15):
                    raw.readline().decode('utf-8-sig')
                encoding = 'utf-8-sig'
            except UnicodeDecodeError:
                encoding = 'cp949'
        try:
            with path.open(encoding=encoding, newline='') as f:
                rows = ((i, dict(enumerate(row))) for i, row in enumerate(csv.reader(f, strict=True), 1))
                yield from _records(rows, 1)
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValueError('가로수 CSV의 인코딩과 열 구분을 확인하세요.') from exc
        return
    if path.suffix.lower() != '.xlsx':
        raise ValueError('서울시 가로수 XLSX 또는 동일한 열의 CSV를 선택하세요.')
    try:
        with ZipFile(path) as archive:
            sheets = [name for name in archive.namelist()
                      if re.fullmatch(r'xl/worksheets/sheet[0-9]+\.xml', name)]
            if not sheets or len(sheets) > 100 or sum(e.file_size for e in archive.infolist()) > _MAX_BYTES:
                raise ValueError('서울시 가로수 엑셀 파일의 크기나 시트 구성을 확인하세요.')
            strings = _strings(archive)
            for name in sorted(sheets, key=lambda s: int(Path(s).stem[5:])):
                with archive.open(name) as f:
                    yield from _records(_worksheet(f, strings), int(Path(name).stem[5:]))
    except (BadZipFile, ET.ParseError, RuntimeError) as exc:
        raise ValueError('서울시 가로수 엑셀 원본을 읽을 수 없습니다.') from exc


def _candidates(path, model, report):
    x0, y0 = model['origin'][:2]
    radius = model.get('radius') or 0
    limit = min(radius or PAINT_RADIUS, PAINT_RADIUS)
    if not all(math.isfinite(v) for v in (x0, y0, limit)) or limit <= 0:
        raise ValueError('가로수 대조를 위한 모델 중심 또는 범위가 올바르지 않습니다.')
    bounds = None
    if not radius:
        nodes = model.get('nodes', [])
        if not nodes:
            raise ValueError('사각 대지의 가로수 대조에 필요한 지형 경계가 없습니다.')
        xs, ys = zip(*(p[:2] for p in nodes))
        bounds = min(xs), min(ys), max(xs), max(ys)
    records = []
    for sheet, row, district, road, species, lon, lat in _read(path):
        try:
            lon, lat = float(lon), float(lat)
        except ValueError:
            lon = lat = math.nan
        if not (126.7 <= lon <= 127.3 and 37.35 <= lat <= 37.8):
            report['invalid_coordinates'] += 1
            continue
        x, y = _PROJECT.transform(lon, lat)
        x, y = x - x0, y - y0
        if math.hypot(x, y) > limit:
            continue
        if bounds and not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]):
            continue
        records.append(dict(sheet=sheet, row=row, district=district, road=road,
                            species=species, lon=lon, lat=lat, xyz=[round(x, 6), round(y, 6)]))
    return records


def _obstacles(model, street, furniture, groups):
    """Use local XY, except for approach centers stored in absolute EPSG:5186."""
    x0, y0 = model['origin'][:2]
    detail = model.get('detail', {})
    def ring(points):
        return Polygon([p[:2] for p in points])
    def polygons(geometries):
        return [ring(g) for g in geometries if len(g) >= 3]
    def markers(rows):
        return [Point(p[:2]) for p in rows]
    raised = polygons(detail.get('decks', []))
    for key, mesh in groups.items():
        if key != GROUND:
            raised.extend(mesh.tree.geometries)
    return [
        ('대지', TRUNK_M, STRtree(polygons(model.get('site', [])))),
        ('건물', HOUSE_CLEAR, STRtree(polygons(b['loops'][0] for b in model.get('buildings', []) if b.get('loops')))),
        ('상판', 1.8, STRtree(raised)),
        ('수계', 1.8, STRtree(polygons(w['loops'][0] for w in model.get('hydro', {}).get('surfaces', []) if w.get('loops')))),
        ('지하차도', 1.8, STRtree(polygons(u['rim'] for u in model.get('underpasses', []) if u.get('rim')))),
        ('횡단보도', CROSS_CLEAR, STRtree(polygons(
            [g for bars in street.get('bars_xy', {}).values() for g in bars] +
            [g for ref in street.get('references', {}).values() for g in ref.get('rings', [])]))),
        ('횡단 접속부', 3.25, STRtree([Point(a[2] - x0, a[3] - y0)
                                   for a in street.get('approaches', []) if a[-1] == '접속 후보'])),
        ('가로등', TREE_CLEAR, STRtree(markers(furniture.get('lights', [])))),
        ('가드레일', .3, STRtree([LineString([p[:2] for p in g])
                             for g in furniture.get('guards', []) if len(g) >= 2])),
        ('공원 수목', REPLACE_M, STRtree(markers(detail.get('trees', [])))),
    ]


def apply(model, path, *, priority=False):
    """Replace nearby rule trees after complete validation. Never snap a point to a walk."""
    street = model.get('streets', {})
    furniture = street.get('furniture', {})
    old = furniture.get('trees', [])
    report = dict(status='skipped', source=SOURCE, dataset=DATASET, previous=len(old), candidates=0,
                  retained=len(old), applied=0, removed=0, held={}, species={}, samples=[],
                  invalid_coordinates=0, replacement_m=REPLACE_M, on_walk=0,
                  z_source='모델 보도면 보간 · 수고와 수관은 표현용')
    def skip(reason):
        return dict(report, reason=reason)
    enabled = model.get('elements')
    if enabled is not None and 'street_trees' not in enabled:
        return skip('가로수 생성 꺼짐')
    if street.get('registered_trees'):
        return skip('이미 등록 가로수를 반영한 모델')
    if enabled is not None and 'walk' not in enabled:
        return skip('보도 생성 꺼짐')
    groups = _walk_groups(street)
    walk = groups.get(GROUND)
    if not walk or not len(walk.xy):
        return skip('지상 보도면 없음')
    rows = _candidates(Path(path), model, report)
    report['candidates'] = len(rows)
    if not rows:
        return skip('표현 범위에 유효 등록점 없음')
    xyz = [r['xyz'] for r in rows]
    heights = walk.heights(xyz)
    report['on_walk'] = sum(bool(h) for h in heights)
    # Existing survey indices and manually fixed poles must remain stable.
    can_displace = (priority and not street.get('registered_lights') and
                    not model.get('realSources', {}).get('survey', {}).get('lights_applied'))
    obstacles = _obstacles(model, street, dict(furniture, lights=[]) if can_displace else furniture, groups)
    by_xy = STRtree([Point(p) for p in xyz])
    held = Counter()
    accepted = []
    for i, (record, z) in enumerate(zip(rows, heights)):
        point = Point(record['xyz'])
        if not z:
            held['보도 밖'] += 1
            continue
        if max(z) - min(z) > .002:
            held['지지 높이 불일치'] += 1
            continue
        disk = point.buffer(TRUNK_M, quad_segs=8)
        faces = walk.tree.geometries[walk.tree.query(disk)]
        if not union_all(faces).covers(disk):
            held['보도 경계'] += 1
            continue
        if not record['species'] or not record['district']:
            held['수종·관리청 누락'] += 1
            continue
        if record['species'] in {'공분','기타','미상','결주','빈자리'} or '그늘막' in record['species']:
            held['빈자리·수종 미확인'] += 1
            continue
        conflict = next((reason for reason, gap, idx in obstacles
                         if len(idx.query(point, predicate='dwithin', distance=gap))), None)
        if conflict:
            held[conflict] += 1
            continue
        near = by_xy.query(point, predicate='dwithin', distance=.5)
        if len(near) > 1:
            if any(rows[j]['species'] != record['species'] or xyz[j] != xyz[i] for j in near):
                held['근접점 모호'] += 1
                continue
            if min(near) != i:
                held['등록 중복'] += 1
                continue
        record['xyz'] = [*record['xyz'], round(sum(z)/len(z), 6)]
        accepted.append(record)
    report['held'] = dict(held)
    if not accepted:
        return skip('지상 보도면과 충돌 검사를 통과한 등록점 없음')
    placed = STRtree([Point(r['xyz'][:2]) for r in accepted])
    if can_displace:
        lights = furniture.get('lights', [])
        displaced = [i for i, p in enumerate(lights) if len(placed.query(
            Point(p[:2]), predicate='dwithin', distance=TREE_CLEAR))]
        if displaced:
            report['displacedLights'] = [dict(index=i, xyz=lights[i][:3]) for i in displaced]
            indices = set(displaced)
            furniture['lights'] = [p for i, p in enumerate(lights) if i not in indices]
            street.setdefault('stats', {})['lights'] = len(furniture['lights'])
    retained = [p for p in old if not len(placed.query(Point(p[:2]), predicate='dwithin', distance=REPLACE_M))]
    trees = [r['xyz'] for r in accepted] + retained
    report.update(status='applied', applied=len(accepted), removed=len(old)-len(retained), retained=len(retained),
                  species=dict(Counter(r['species'] for r in accepted)), samples=accepted[:3])
    street['registered_trees'] = accepted
    street.setdefault('furniture', {})['trees'] = trees
    street.setdefault('stats', {})['trees'] = len(trees)
    return report

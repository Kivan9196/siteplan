"""Read a saved generation and write a separate, offline city diagnosis."""

import csv
import base64
import hashlib
import io
import json
import math
import re
from zipfile import BadZipFile, ZipFile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from shapely import force_2d, get_parts
from shapely.affinity import translate
from shapely.errors import GEOSException
from shapely.geometry import Polygon, shape
from shapely.ops import unary_union

from .. import __version__
from . import diagnostic_crossings, elements
from .cost_display import MEASUREMENTS


NEAR_M = 150
KST = timezone(timedelta(hours=9))
HERE = Path(__file__).resolve().parent
OUTPUT_FOLDER = re.compile(r'([0-9]{8}_[0-9]{6}_[0-9]{6})(?:_([0-9]{1,3}))?')
FILES = (
    'model.json', 'input.json', '대지모델.skp', '대지지형_3D.dxf',
    '완료.txt', 'built.json', 'built.pass', 'reopened.json', 'reopened.pass',
    'grade.json', 'error.log', '도로보정기준.json', '건물검토.csv',
    '횡단보도검토.csv', '횡단접속검토.csv', '노면도색검토.csv', '차로간격검토.csv',
    '보도경계검토.csv', '지하건물검토.csv', '도로폭원규칙검토.csv', '차도횡단검토.csv',
    '도로종단검토.csv', '도로표고검토.csv', '경계높이차검토.csv', '수계확정.geojson', '자동보정이력.json',
    'ground.png', 'land.png', '광역지형_출처.txt', 'reopened.png', '자동보정_이전.png', '자동보정_거부.png',
    MEASUREMENTS, 'cost_plan.json',
)
JSON_FILES = {'model.json', 'input.json', 'built.json', 'reopened.json', '도로보정기준.json', '자동보정이력.json',
              MEASUREMENTS, 'cost_plan.json'}
OPTIONAL_FILES = {'grade.json', 'error.log', '경계높이차검토.csv', '도로보정기준.json', '수계확정.geojson', '자동보정이력.json',
                  'ground.png', 'land.png', '광역지형_출처.txt', 'reopened.png', '자동보정_이전.png', '자동보정_거부.png',
                  MEASUREMENTS, 'cost_plan.json'}
_AUTO_STATES = {'observed': '관찰 완료', 'applied': '적용·검증 완료', 'fell_back': '원본으로 복귀',
                'rolled_back': '원복 결과 생성', 'failed': '검증 실패',
                'no_change': '적용 대상 없음', 'unchanged': '적용 대상 없음'}
CSV_HEADERS = {
    '건물검토.csv': '건물 ID,건물명,주소 건물번호,높이(m),높이 근거,지상층,대지 대상,경계 절단,윤곽 일치도,중심 차이(m),대조 필요',
    '횡단보도검토.csv': '원본ID,중심X5186,중심Y5186,원본수정일,방향 근거,막대수,판정',
    '횡단접속검토.csv': '횡단보도ID,끝,접속X5186,접속Y5186,첫 막대 중심 이격m,판정',
    '노면도색검토.csv': '종류,대표X5186,대표Y5186,제외 사유',
    '차로간격검토.csv': '구분선ID,인접선ID,최소점X5186,최소점Y5186,원본 최소 축간격m,처리 후 최소 축간격m,처리',
    '보도경계검토.csv': '중간점X5186,중간점Y5186,경계길이m,후보판정(건물 등 차감 전)',
    '지하건물검토.csv': '횡단보도 원본ID,지상 충돌에서 뺀 지하 건물ID,횡단보도 최종판정',
    '도로폭원규칙검토.csv': ('도로명,도로명주소 도로폭m,지적 실측폭m,적용 규칙,구간 길이m,보도 좌m,보도 우m,'
                       '중앙선,편도 차로수,정밀도로 보도로 대체(측점),사업지 30m 이내'),
    '차도횡단검토.csv': '차도ID,경계누가거리m,시작X5186,시작Y5186,시작EL,종료X5186,종료Y5186,종료EL,단면폭m,양단평균경사%',
    '도로종단검토.csv': '차도ID,구분,길이m,종단경사%,횡단경사%,최저EL,최고EL,평면 잔차RMSm,중심X5186,중심Y5186',
    '도로표고검토.csv': '구분,원본ID,면적㎡,원지형 대비 Z중앙차m,최저EL,최고EL',
}
PRIORITIES = ('1 대지 접촉', '2 근경·중복 이슈', '3 근경 단일 이슈 / 원거리 중복 이슈',
              '4 단일 이슈 / 거리 자료 부족', '5 기타')
MOBILITY_PHASES = {
    'prior-review': '기존 양끝 판정 보류', 'width-review': '중앙·좌우 재검사 추가 검토',
    'prior-candidate': '중앙·좌우 재검사 접속 후보', 'missing': '접속 또는 형상 자료 부족',
    'omitted': '저장 모델에서 생성 제외',
}
DRIVE_METRICS = {
    'landingHits': ('접속 측선 확인', '개'), 'offRoadArea': ('차도 외 횡단 면적', '㎡'),
    'outsideSourceArea': ('횡단 원본 외곽 밖 면적', '㎡'),
    'hardOverlapArea': ('시설·건물 중첩', '㎡'), 'crossingOverlapArea': ('인접 횡단 중첩', '㎡'),
    'markOverlapArea': ('노면표시 중첩', '㎡'), 'centreGap': ('중앙선 최단 이격', 'm'),
    'stopGap': ('정지선 최단 이격', 'm'), 'uturnGap': ('회차선 최단 이격', 'm'),
    'heightKnown': ('높이 근거 확보', ''),
}
END_METRICS = {
    'centerGaps': '중앙 측선 거리', 'walkGaps': '연속 띠의 첫 접점',
    'widths': '연속 보도 폭', 'depths': '연속 보도 길이', 'heightDeltas': '모델 높이 차',
    'fullBandByEnd': '연속 띠 판정',
}


def _read_files(folder):
    files, contents = [], {}
    for name in FILES:
        absent = '선택 자료 없음' if name in OPTIONAL_FILES else '파일 없음'
        record = dict(name=name, bytes=0, sha256='', status=absent)
        try:
            with (folder / name).open('rb') as source:
                digest = hashlib.sha256()
                if name in JSON_FILES or name.endswith('.csv'):
                    raw = source.read()
                    digest.update(raw)
                    contents[name] = raw
                else:
                    for chunk in iter(lambda: source.read(1024 * 1024), b''):
                        digest.update(chunk)
                record.update(bytes=source.tell(), sha256=digest.hexdigest(), status='지문 기록')
        except FileNotFoundError:
            pass
        except OSError:
            record['status'] = '읽기 실패'
        files.append(record)
    return files, contents


def _parse_json(contents, name, warnings):
    if name in contents:
        try:
            data = json.loads(contents[name], parse_constant=lambda value: None)
            if isinstance(data, dict):
                return data
        except (ValueError, RecursionError):
            pass
        warnings.append(f'{name} JSON 객체를 읽을 수 없습니다.')
    return None


def _finite(value):
    try:
        return value if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _xy_ring(ring):
    if not isinstance(ring, (list, tuple)) or len(ring) < 3:
        raise ValueError('좌표 부족')
    if any(not isinstance(point, (tuple, list)) or len(point) < 2 or
           any(_finite(v) is None for v in point[:2]) for point in ring):
        raise ValueError('XY 좌표 오류')
    return [list(point[:2]) for point in ring]


def _polygon(rings):
    polygon = Polygon(rings[0], rings[1:])
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
        raise ValueError('유효하지 않은 면')
    return polygon


def _site_area(rings, source_polygons):
    # Match saved rings to input rings when available to preserve holes and nested parcels.
    polygons = [_polygon([ring]) for ring in rings]
    if source_polygons:
        remaining = set(range(len(rings)))
        parts = []
        for polygon in source_polygons:
            matches = []
            for ring in (polygon.exterior, *polygon.interiors):
                match = next((i for i in sorted(remaining)
                              if polygons[i].boundary.hausdorff_distance(ring) <= 0.00002), None)
                if match is None:
                    return None
                remaining.remove(match)
                matches.append(rings[match])
            parts.append(_polygon(matches))
        return None if remaining else unary_union(parts)

    parents = [min((j for j, outer in enumerate(polygons)
                    if outer.area > inner.area and outer.covers(inner)),
                   key=lambda j: polygons[j].area, default=None)
               for inner in polygons]
    depths = []
    for parent in parents:
        depth = 0
        while parent is not None:
            depth += 1
            parent = parents[parent]
        depths.append(depth)
    return unary_union([_polygon([ring, *(rings[j] for j, p in enumerate(parents) if p == i)])
                        for i, ring in enumerate(rings) if depths[i] % 2 == 0])


def _site_geometry(model, spec, origin, notes, warnings):
    try:
        rings = [_xy_ring(ring) for ring in model.get('site', [])]
        if not rings:
            raise ValueError('대지 경계 없음')
        parts = []
        if spec and spec.get('sites'):
            try:
                for geo in spec['sites']:
                    local = force_2d(translate(shape(geo), xoff=-origin[0], yoff=-origin[1]))
                    parts.extend(get_parts(local))
                if any(p.geom_type != 'Polygon' or p.is_empty or not p.is_valid for p in parts):
                    raise ValueError('입력 대지 형상 오류')
            except (AttributeError, KeyError, TypeError, ValueError, GEOSException):
                warnings.append('input.json의 대지 도형을 대조할 수 없습니다.')
                parts = []
        area = None
        if parts:
            area = _site_area(rings, parts)
            if area is not None:
                notes.append('input.json과 model.json의 대지 경계 일치 · 좌표 허용차 0.02mm.')
            else:
                warnings.append('input.json과 model.json의 대지 경계 불일치 · 모델 경계를 사용했습니다.')
        if area is None:
            area = _site_area(rings, [])
            if len(rings) > 1:
                notes.append('대지 다중 경계는 model.json의 중첩 깊이로 외곽과 구멍을 구분했습니다.')
        recorded_area = _finite(model.get('siteArea'))
        if recorded_area is not None and abs(area.area - recorded_area) > 0.01:
            warnings.append('대지 경계의 평면 면적과 model.json의 대지 면적이 달라 거리 판정을 보류했습니다.')
            return rings, None
        return rings, area
    except (TypeError, ValueError, GEOSException):
        warnings.append('사용할 수 있는 대지 경계가 없어 건물 거리 판정을 보류했습니다.')
        return [], None


def _building_rows(model, site, warnings):
    rows, invalid = [], 0
    for index, building in enumerate(model.get('buildings') or (), 1):
        if not isinstance(building, dict):
            invalid += 1
            continue
        loops, distance, boundary, x, y = [], None, None, None, None
        try:
            loops = [_xy_ring(loop) for loop in building.get('loops', [])]
            if not loops:
                raise ValueError('건물 경계 없음')
            polygon = _polygon(loops)
            x, y = polygon.centroid.x, polygon.centroid.y
            if site is not None:
                distance = polygon.distance(site)
                boundary = polygon.distance(site.boundary)
        except (TypeError, ValueError, GEOSException):
            invalid += 1
        estimated, review = building.get('estimated') is True, building.get('review') is True
        clipped, target = building.get('clipped') is True, building.get('target') is True
        near = None if distance is None else distance <= NEAR_M
        offset = _finite(building.get('offset_m'))
        offset = offset if offset is not None and offset >= 0 else None
        reasons = [label for include, label in (
            (distance == 0, '대지에 닿거나 겹침'), (review, '주소 윤곽 대조 필요'),
            (estimated, '층수×3.3m 높이 추정'), (clipped, '모델 범위 경계에서 절단'),
            (distance is None, '대지까지 거리 미확인'),
        ) if include]
        priority = 1 if distance == 0 else 2 if near and review and estimated else 3 if (
            (near and (review or estimated or clipped)) or (review and estimated)
        ) else 4 if reasons else 5
        ident = str(building.get('id') or '')
        rows.append(dict(id=ident, name=str(building.get('name') or ident), x=x, y=y, loops=loops,
                         modelIndex=index, height=_finite(building.get('height')), estimated=estimated,
                         heightSource=building.get('heightSource','GIS 높이'),
                         review=review, distance=distance, boundaryDistance=boundary, near=near,
                         target=target, clipped=clipped, iou=_finite(building.get('iou')), offset=offset,
                         priority=priority, reason=' · '.join(reasons) or '기존 검토 표시 없음'))
    if invalid:
        warnings.append(f'건물 {invalid:,}개 행의 윤곽을 확인할 수 없습니다.')
    return sorted(rows, key=lambda row: (row['priority'], row['distance'] is None,
                                         row['distance'] or 0, row['modelIndex']))


def _building_csv_rows(model):
    rows = []
    for building in model.get('buildings', []):
        title = str(building['name'])
        if title.lstrip().startswith(('+', '-', '=', '@')):
            title = "'" + title
        offset = building['offset_m']
        rows.append([building['id'], title, "'" + str(building['addr']) if building['addr'] else '',
                     building['height'], '층수×3.3m' if building['estimated'] else building.get('heightSource','GIS 높이'),
                     building['floors'], building['target'], building['clipped'], building['iou'],
                     offset if offset >= 0 else '', building['review']])
    return rows


def _road_width_csv_rows(rows):
    return [["'" + row[0] if str(row[0]).startswith(('+', '-', '=', '@')) else row[0], *row[1:]]
            for row in rows]


def _csv_checks(model, contents, notes, warnings):
    streets = model.get('streets') or {}
    detail = model.get('detail') or {}
    comparisons = {
        '건물검토.csv': lambda: _building_csv_rows(model),
        '횡단보도검토.csv': lambda: streets['crossing_audit'],
        '횡단접속검토.csv': lambda: streets['approaches'],
        '노면도색검토.csv': lambda: streets['paint_audit'],
        '차로간격검토.csv': lambda: streets['lane_audit'],
        '보도경계검토.csv': lambda: streets['edge_audit'],
        '지하건물검토.csv': lambda: [[row[0], ident, row[-1]] for row, ids in
                              zip(streets['crossing_audit'], streets['underground_hits'], strict=True)
                              for ident in ids],
        '도로폭원규칙검토.csv': lambda: _road_width_csv_rows(streets['report']),
        '차도횡단검토.csv': lambda: detail['sections'],
        '도로종단검토.csv': lambda: detail['grades'],
        '도로표고검토.csv': lambda: detail['profiles'],
    }
    checks = []
    for name, expected_rows in comparisons.items():
        check = dict(name=name, status='검토 CSV 없음')
        if name in contents:
            try:
                expected = [[str(cell) if cell is not None else '' for cell in row] for row in expected_rows()]
            except (KeyError, ValueError, TypeError, IndexError):
                check['status'] = '모델 대조 항목 없음 또는 형식 오류'
            else:
                try:
                    reader = csv.reader(io.StringIO(contents[name].decode('utf-8-sig'), newline=''), strict=True)
                    header, actual = next(reader, []), list(reader)
                except (UnicodeError, csv.Error):
                    check['status'] = 'CSV 형식 오류'
                else:
                    missing = Counter(map(tuple, expected)) - Counter(map(tuple, actual))
                    extra = Counter(map(tuple, actual)) - Counter(map(tuple, expected))
                    header_match = header == CSV_HEADERS[name].split(',')
                    status = '일치' if header_match and not missing and not extra else '불일치'
                    check.update(status=status, csvRows=len(actual), modelRows=len(expected), headerMatch=header_match,
                                 missing=sum(missing.values()), extra=sum(extra.values()),
                                 missingExamples=[list(row) for row in list(missing)[:5]],
                                 extraExamples=[list(row) for row in list(extra)[:5]])
                    if status == '불일치':
                        warnings.append(f'{name}와 모델 불일치 · CSV 누락 {check["missing"]:,}행 · 추가 또는 변경 '
                                        f'{check["extra"]:,}행' + (' · CSV 열 제목 확인 필요' if not header_match else ''))
            if check['status'] in ('CSV 형식 오류', '모델 대조 항목 없음 또는 형식 오류'):
                warnings.append(f'{name} · {check["status"]}.')
        checks.append(check)
    matched = [f'{c["name"]} {c["csvRows"]:,}행' for c in checks if c['status'] == '일치']
    if matched:
        notes.append('모델과 검토 CSV 행 일치 · ' + ' · '.join(matched) + '.')
    missing = [c['name'] for c in checks if c['status'] == '검토 CSV 없음']
    if missing:
        notes.append('CSV 대조 자료 없음 · ' + ' · '.join(missing) + '.')
    if '경계높이차검토.csv' in contents:
        notes.append('경계높이차검토.csv의 계획고 산정 결과는 파일 지문으로 기록했습니다.')
    return checks


def _reopen(model, reports, files, notes, warnings):
    report = reports['reopened.json']
    built = reports['built.json']
    known = {record['name'] for record in files if record['status'] == '지문 기록' and record['bytes'] > 0}
    missing = sorted({'reopened.json', 'reopened.pass', '대지모델.skp'} - known)
    result = dict(status='기존 재열기 확인 자료 부족', missing=missing, report=report, built=built)
    if 'error.log' in known:
        warnings.append('기존 error.log 파일이 있습니다. 생성·재열기 실패 기록을 확인하세요.')
    if missing or not report:
        notes.append('기존 재열기 확인 자료 부족' + (' · ' + ', '.join(missing) if missing else '') + '.')
        return result
    expected = dict(stage='reopened', buildings=len(model.get('buildings') or []),
                    solid=len(model.get('buildings') or []), triangles=len(model.get('triangles') or []),
                    origin=model['origin'])
    if model.get('address') is not None:
        expected['address'] = model['address']
    if 'radius_m' in report:
        expected['radius_m'] = model.get('radius') or 0
    differs = [key for key, value in expected.items() if report.get(key) != value]
    for key, value, tolerance in (('site_area_m2', _finite(model.get('siteArea')), .01),
                                  ('max_height_error_m', 0, .001), ('uv_error_px', 0, .5)):
        if key in report and value is not None:
            measured = _finite(report[key])
            if measured is None or abs(measured - value) > tolerance:
                differs.append(key)
    if built:
        differs.extend(f'built.json/{key}' for key in ('buildings', 'solid', 'triangles', 'origin', 'groups')
                       if key in built and built[key] != report.get(key))
    if 'hydro' in model:
        water = model['hydro']
        expected_water = dict(surface=sum(row.get('surfaceOutput', False) for row in water.get('surfaces', [])),
                              shore=sum(row.get('shoreOutput', False) for row in water.get('surfaces', [])),
                              candidate=sum(bool(row.get('reviewLines')) for row in water.get('candidates', [])))
        if any((report.get('water') or {}).get(key) != count for key,count in expected_water.items()):
            differs.append('water')
        if built and built.get('water') != report.get('water'):
            differs.append('built.json/water')
    if 'supports' in model and (not isinstance(report.get('supports'),dict) or
                                (built and built.get('supports') != report.get('supports'))):
        differs.append('supports')
    result.update(differences=differs)
    if differs:
        result['status'] = '재열기 기록과 자료 불일치'
        warnings.append('기존 재열기 기록 불일치 · ' + ', '.join(differs) + '.')
    else:
        result['status'] = '기존 재열기 통과 기록 있음'
        notes.append(f'기존 재열기 통과 기록 · SketchUp {report.get("version", "버전 미기록")} · '
                     f'건물 솔리드 {report["solid"]:,}개 · 지형 {report["triangles"]:,}면 · '
                     '원점 대조 일치. 기존 검증 파일에는 당시 SKP 해시가 없어 현재 파일과의 동일성은 미확인입니다.')
    return result


def _selected(model, spec, notes, warnings):
    model_elements = model.get('elements')
    keys = elements.KEYS if 'hydro' in model else tuple(k for k in elements.KEYS if k not in elements.WATER_KEYS)
    off = spec.get('off', []) if spec is not None else None
    input_elements = elements.enabled(off) if isinstance(off, list) and all(isinstance(key, str) for key in off) else None
    if isinstance(model_elements, list) and all(isinstance(key, str) for key in model_elements):
        selected = model_elements
        if input_elements is not None and set(selected) & set(keys) != set(input_elements) & set(keys):
            warnings.append('input.json과 model.json의 대지요소 선택 불일치 · 모델의 선택으로 진단했습니다.')
    else:
        selected = [key for key in keys if input_elements is None or key in input_elements]
        notes.append('model.json에 대지요소 선택 기록 없음 · ' +
                     ('input.json의 선택을 사용했습니다.' if input_elements is not None else '이전 모델의 기본값(전체 켬)을 사용했습니다.'))
    disabled = [elements.LABELS[key] for key in keys if key not in selected]
    if disabled:
        notes.append('사용자가 끈 요소 · ' + ' · '.join(disabled) + '.')
    return selected


def _corrections(model, reference_file, notes, warnings):
    references = (model.get('streets') or {}).get('references') or {}
    edits = [dict(id=key, values=record['edit']) for key, record in references.items() if 'edit' in record]
    if edits:
        hidden = sum(edit['values'].get('hide') is True for edit in edits)
        notes.append(f'생성에 기록된 수동 보정 {len(edits):,}건 · 이 중 숨김 {hidden:,}건. 보정값은 진단 JSON에 기록했습니다.')
        for edit in edits:
            key, setting = edit['id'], edit['values']
            if setting.get('hide') is True:
                notes.append(f'{key} · 수동 숨김.')
            elif 'ends' in setting:
                ends = setting['ends']
                notes.append(f'{key} · 지정한 양끝 EPSG:5186 ({ends[0]}, {ends[1]}) → ({ends[2]}, {ends[3]}) · 폭 {setting.get("width")}m.')
            else:
                notes.append(f'{key} · 이동 ΔX {setting.get("dx")}m / ΔY {setting.get("dy")}m · 회전 {setting.get("angle")}°.')
    if reference_file is not None:
        model_hashes = {key: record.get('hash') for key, record in references.items()}
        different = sorted(key for key in model_hashes.keys() | reference_file.keys()
                           if model_hashes.get(key) != reference_file.get(key))
        if different:
            warnings.append(f'도로보정기준.json과 모델 원본 지문 불일치 {len(different):,}건.')
        else:
            notes.append(f'도로보정기준.json과 모델의 원본 지문 {len(model_hashes):,}건 일치.')
    return edits


def _crossing_source_audit(streets, notes):
    rows, omitted = [], Counter()
    for entry in streets.get('crossing_audit') or ():
        if isinstance(entry, list) and len(entry) == 7:
            ident, east, north, updated, axis_source, bars, decision = entry
            rows.append(dict(id=str(ident), east=_finite(east), north=_finite(north), updated=updated,
                             axisSource=axis_source, bars=bars, decision=str(decision)))
            if decision != '생성':
                omitted[str(decision)] += 1
    if rows:
        notes.append(f'횡단 원본 {len(rows):,}건 중 생성 {len(rows) - sum(omitted.values()):,}건' +
                     (' · 제외 ' + ' · '.join(f'{reason} {count:,}건' for reason, count in omitted.items())
                      if omitted else '') + '.')
    return rows


def _spreadsheet_cell(value):
    if isinstance(value, str) and (value.startswith(('\t', '\r', '\n')) or
                                   value.lstrip('\ufeff \t\r\n').startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠'))):
        return "'" + value
    return value


def _water_review(model, notes):
    hydro = model.get('hydro')
    supports = model.get('supports')
    if not isinstance(hydro, dict):
        notes.append('기존 결과에 수계와 입체 지지면의 진단 기록이 없습니다.')
        return None, None
    water = {**hydro}
    for key in ('surfaces', 'candidates'):
        water[key] = [{field: value for field, value in row.items() if field not in ('triangles', 'bankFaces', 'reviewLines')}
                      | dict(reviewOutput=bool(row.get('reviewLines'))) for row in hydro.get(key, [])]
    emitted = sum(row.get('surfaceOutput', False) for row in water['surfaces'])
    notes.append(f'확정 경계 {len(water["surfaces"]):,}개 · 수면 출력 {emitted:,}개 · 위성 물 후보 {len(water["candidates"]):,}개. '
                 '수면과 물가의 표고는 출처와 판정 근거를 확인하세요. 위성 물 후보는 수면과 절성토 대신 검토에 활용합니다.')
    if supports:
        notes.append(f'층 또는 높이 근거 부족으로 보류한 지지면 배정 {supports.get("counts", {}).get("held", 0):,}건.')
    return water, supports


def _mobility_review(model, crossings, sources, corrections, selected, notes, warnings):
    from . import drive_review, pedestrian

    review_model = {**model, 'elements': selected, 'mobilityCorrections': corrections}
    reviewer = pedestrian.Reviewer(review_model)
    walking = pedestrian.analyze(review_model, crossings, reviewer=reviewer)
    driving = drive_review.analyze(review_model, crossings, walking, reviewer=reviewer)
    audited = {row['id']: row for row in crossings['rows']}
    ped_by_id = {row['id']: row for row in walking.get('rows', [])}
    drive_by_id = {row['id']: row for row in driving.get('rows', [])}
    source_by_id = {row['id']: row for row in sources}
    edits = {edit['id']: edit['values'] for edit in corrections}
    east, north, _ = model['origin']
    phases = ('prior-review', 'prior-review', 'width-review', 'prior-candidate', 'missing')
    rows = []
    for ident in dict.fromkeys([*audited, *source_by_id, *ped_by_id, *drive_by_id, *edits]):
        record = audited.get(ident)
        ped = ped_by_id.get(ident)
        drive = drive_by_id.get(ident)
        source = source_by_id.get(ident)
        edit = edits.get(ident)
        if record is not None and 0 <= record['level'] < len(phases):
            phase = phases[record['level']]
        elif source and source['decision'] != '생성':
            phase = 'omitted'
        else:
            phase = 'missing'
        x, y = _mobility_location(record or drive or ped, source, east, north)
        row = dict(id=ident, x=x, y=y, phase=phase, auditLevel=record['level'] if record else None,
                   auditReason=record['reason'] if record else None,
                   sourceDecision=source['decision'] if source else None, manual=edit,
                   pedestrian=ped, drive=drive)
        original = (drive or {}).get('original') or {}
        if original.get('sourceBars') == original.get('bars'):
            original.pop('sourceBars', None)
        metrics = original.get('metrics') or {}
        row['added'] = bool((ped and ped.get('status') == 'review') or (drive and drive.get('reviewRequired')))
        row['pending'] = bool(record and (
            phase == 'missing' or not ped or ped.get('status') == 'unknown' or
            not drive or _finite(metrics.get('offRoadArea')) is None or metrics.get('heightKnown') is False))
        rows.append(row)

    counts = Counter(row['phase'] for row in rows)
    old_alerts = counts['prior-review'] + counts['width-review']
    remaining = counts['prior-candidate']
    known = len(audited)
    inspected = sum(row['auditLevel'] is not None and row['pedestrian'] is not None and row['drive'] is not None
                    for row in rows)
    newly_marked = sum(row['added'] and row['phase'] == 'prior-candidate' for row in rows)
    summary = dict(
        records=len(rows), generated=known, bothInspected=inspected, priorReview=counts['prior-review'],
        sideReview=counts['width-review'], auditReview=old_alerts, remaining=remaining,
        selectedBefore=sum(row['auditLevel'] is not None and row['phase'] in ('prior-review', 'width-review')
                           and row['pedestrian'] is not None and row['drive'] is not None for row in rows),
        remainingInspected=sum(row['phase'] == 'prior-candidate' and row['pedestrian'] is not None
                               and row['drive'] is not None for row in rows),
        additional=newly_marked, candidate=sum(isinstance((row['drive'] or {}).get('candidate'), dict) for row in rows),
        manual=len(edits), missing=counts['missing'], omitted=counts['omitted'],
        pending=sum(row['pending'] for row in rows))
    if 'crosswalk' not in selected:
        source_state = '횡단보도 옵션 꺼짐'
    elif not known and not sources:
        source_state = '횡단보도 자료 없음 또는 조회 미완료 · 정상 0건 여부 미확인'
    elif not known:
        source_state = '저장된 막대 없음 · 원본 생성 제외와 자료 부족 사유를 확인하세요'
    else:
        source_state = f'저장 횡단보도 {known:,}개 기준 · 조회되지 않은 원본과 현장 존재는 별도 미확인'
    notes.append(f'보행·주행 비교 · 생성 {known:,}개 중 두 검사 기록 {inspected:,}개. 기존 양끝 경고 {counts["prior-review"]:,}개, '
                 f'중앙·좌우 추가 경고 {counts["width-review"]:,}개, 나머지 접속 후보 {remaining:,}개. '
                 f'기존 접속 후보 중 추가 검토 {newly_marked:,}개 · 수동 보정 기록 {len(edits):,}건.')
    for result in (walking, driving):
        warnings.extend(str(warning) for warning in result.get('warnings', []))
    landings = {(row['id'], end['side']): end.get('landing') for row in ped_by_id.values() for end in row.get('ends', [])}
    links = []
    for link in walking.get('links', []):
        start = landings.get((link['fromId'], link['fromSide']))
        end = landings.get((link['toId'], link['toSide']))
        links.append({**link, 'path': [start, end]} if start and end else link)
    return dict(rows=rows, summary=summary, sourceState=source_state, criteria=walking.get('criteria', {}),
                walkingTotals=walking.get('totals', {}), links=links,
                laneRows=driving.get('laneRows', []), paintRows=driving.get('paintRows', []),
                driveSummary=driving.get('summary', {}))


def _mobility_location(item, source, east, north):
    if item and _finite(item.get('x')) is not None and _finite(item.get('y')) is not None:
        return item['x'], item['y']
    if source and source['east'] is not None and source['north'] is not None:
        return source['east'] - east, source['north'] - north
    return None, None


def _mobility_csv(report):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['구분', '원본 ID', '끝', 'E5186(m)', 'N5186(m)', '기존 진단 분류', '수동 보정',
                     '비교 지표', '단위', '저장 원본', '검토 후보', '판정·자료 상태', '사유·근거'])
    east, north, _ = report['origin']

    def emit(kind, item, label='', unit='', original=None, candidate=None, status='', reason='', side=''):
        x, y = item.get('x'), item.get('y')
        values = [kind, item['id'], side, round(east + x, 4) if _finite(x) is not None else None,
                  round(north + y, 4) if _finite(y) is not None else None, MOBILITY_PHASES.get(item.get('phase'), ''),
                  '기록 있음' if item.get('manual') is not None else '', label, unit, original, candidate, status, reason]
        writer.writerow([_spreadsheet_cell(value) for value in values])

    mobility = report['mobility']
    for item in mobility['rows']:
        drive = item['drive'] or {}
        walking = item['pedestrian'] or {}
        original = drive.get('original') or {}
        candidate = drive.get('candidate') or {}
        reason = ' · '.join(filter(None, (item['auditReason'], drive.get('reason'), candidate.get('reason'), walking.get('reason'))))
        emit('횡단보도 비교', item, status=drive.get('status') or item['sourceDecision'] or walking.get('status'),
             reason=reason)
        for key, (label, unit) in DRIVE_METRICS.items():
            emit('주행 비교', item, label, unit, (original.get('metrics') or {}).get(key),
                 (candidate.get('metrics') or {}).get(key), candidate.get('status') or '후보 형상 없음')
        for key,label in END_METRICS.items():
            before = (original.get('metrics') or {}).get(key) or [None, None]
            after = (candidate.get('metrics') or {}).get(key) or [None, None]
            for index,side in enumerate(('A', 'B')):
                emit('양끝 원본·후보', item, label, '' if key == 'fullBandByEnd' else 'm',
                     before[index] if len(before) > index else None, after[index] if len(after) > index else None,
                     candidate.get('status') or '후보 형상 없음', side=side)
        if original.get('bars') or candidate.get('bars'):
            emit('원본·후보 형상', item, '모델 로컬 막대 XY', 'm',
                 json.dumps(original.get('bars')) if original.get('bars') else None,
                 json.dumps(candidate.get('bars')) if candidate.get('bars') else None)
        for end in walking.get('ends', []):
            endpoint = {**item, 'x': end.get('x'), 'y': end.get('y')}
            for key, label in [('gap', '첫 연결 거리'), ('width','연속 폭'), ('depth','연속 길이'),
                               ('heightDelta','모델 높이 차')]:
                emit('보행 끝점', endpoint, label, 'm', end.get(key), status=end.get('status'),
                     reason=' · '.join(filter(None, (end.get('reason'), end.get('evidence')))), side=end['side'])
        for evidence in drive.get('findings', []):
            emit('주행 형상 검출', item, status='추가 검토', reason=evidence)
        for evidence in drive.get('sourceFindings', []):
            emit('주행 자료 근거', item, reason=evidence)
    for path in mobility['links']:
        evidence = [f'{path.get("toId", "")} {path.get("toSide", "")}', path.get('reason')]
        if _finite(path.get('componentArea')) is not None:
            evidence.append(f'보도 성분 {path["componentArea"]}㎡')
        if _finite(path.get('componentEnds')) is not None:
            evidence.append(f'횡단 접점 {path["componentEnds"]}개')
        if path.get('straightBand') is not None:
            evidence.append('직선 연속 띠 확보' if path['straightBand'] else '직선 연속 띠 미확인')
        if path.get('heightContinuity') is not None:
            evidence.append('모델 표고 연속' if path['heightContinuity'] else '모델 표고 연속 미확인')
        emit('교통섬 경로', dict(id=path.get('fromId','')), '같은 지지면 경로', 'm', path.get('distance'),
             status=path.get('status'), reason=' · '.join(filter(None, evidence)),
             side=path.get('fromSide', ''))
    for key, label in [('laneRows', '차선 간격'), ('paintRows', '노면표시')]:
        for item in mobility[key]:
            emit(label, item, item.get('role', label), 'm' if key == 'laneRows' else '',
                 item.get('before'), item.get('after'), item.get('status'), item.get('reason'))
    return output.getvalue()


def _review_csv(report):
    file = io.StringIO(newline='')
    writer = csv.writer(file)

    def row(*values):
        writer.writerow([_spreadsheet_cell(value) for value in values])

    row('종류', '원본 ID', '우선순위/끝', '이름', 'X5186(m)', 'Y5186(m)', '대지까지(m)', '대지 경계까지(m)',
        '높이(m)', '윤곽 일치도', '중심 차이(m)', '판정·사유', '기존 판정', '기존 거리(m)',
        '좌측(m)', '중앙(m)', '우측(m)', '판정차', '추가 근거')
    east, north, _ = report['origin']
    for building in report['buildings']:
        x, y = building['x'], building['y']
        row('건물', building['id'], PRIORITIES[building['priority'] - 1], building['name'],
            east + x if x is not None else None, north + y if y is not None else None,
            building['distance'], building['boundaryDistance'], building['height'], building['iou'], building['offset'],
            building['reason'], '', '', '', '', '', '', f'model.json buildings #{building["modelIndex"]}')
    for crossing in report['crossings']:
        for end in crossing['ends']:
            x, y = end.get('x'), end.get('y')
            row('횡단보도', crossing['id'], end['side'], crossing['reason'], east + x if x is not None else None,
                north + y if y is not None else None, '', '', '', '', '', end['check'],
                end['old'], end['gap'], *end['hits'], end['changed'], end['evidence'])
    for omitted in report['omitted']:
        row('건물 제외', omitted['id'], '', '', '', '', '', '', '', '', '', omitted['reason'],
            '', '', '', '', '', '', '')
    for source in report['crossingSourceAudit']:
        if source['decision'] != '생성':
            row('횡단보도 제외', source['id'], '', '', source['east'], source['north'], '', '', '', '', '',
                source['decision'], '', '', '', '', '', '', 'model.json streets.crossing_audit')
    hydro = report.get('hydro') or {}
    for kind, key in [('수계', 'surfaces'), ('위성 물 후보', 'candidates'), ('수계 검토', 'review')]:
        for record in hydro.get(key, []):
            row(kind, record['id'], record.get('kind'), record.get('source'), '', '', '', '',
                record.get('heightEl'), '', '', record.get('reason', record.get('status')), '', '', '', '', '', '',
                record.get('heightBasis'))
    for surface in (report.get('supports') or {}).get('surfaces', []):
        row('지지면', surface['id'], surface['kind'], surface['source'], '', '', '', '', surface.get('heightEl'),
            '', '', surface['status'], '', '', '', '', '', '', surface.get('reason'))
    for record in (report.get('supports') or {}).get('decisions', []):
        row('지지면 배정', record['id'], record['role'], record.get('support'), '', '', '', '', '', '', '',
            record['status'], '', '', '', '', '', '', record.get('reason'))
    for item in (report.get('automaticCorrection') or {}).get('items', []):
        x, y = _finite(item.get('x')), _finite(item.get('y'))
        row('자동 보정', item.get('id'), item.get('status'), item.get('rule'),
            east + x if x is not None else None, north + y if y is not None else None, '', '', '', '', '',
            item.get('reason'), '', '', '', '', '', '', item.get('sourceFingerprint'))
    return file.getvalue()


def _review_frame(folder, source):
    if not isinstance(source, str) or not source:
        return None
    relative = Path(source)
    if relative.is_absolute() or any(part == '..' for part in relative.parts):
        return None
    try:
        path = (folder / relative).resolve(strict=True)
        if not path.is_relative_to(folder.resolve()) or path.suffix.lower() not in {'.png', '.jpg', '.jpeg'}:
            return None
        from PIL import Image
        if path.stat().st_size > 12 * 1024 * 1024:
            return None
        try:
            with Image.open(path) as original:
                if original.width * original.height > 24_000_000:
                    return None
                original.thumbnail((1150, 760))
                target = io.BytesIO()
                original.convert('RGB').save(target, format='JPEG', quality=81)
        except Image.DecompressionBombError:
            return None
        return base64.b64encode(target.getvalue()).decode('ascii')
    except (OSError, ValueError, ImportError):
        return None


def _automatic_review(folder, audit, files, mobility, notes, warnings):
    if not isinstance(audit, dict):
        notes.append('이 생성 결과의 자동 보정 실행 이력 없음.')
        return None
    valid = {item['name']: item['sha256'] for item in files if item['sha256']}
    expected = audit.get('fileHashes')
    mismatched = [name for name, value in expected.items() if name in FILES and valid.get(name) != value
                  ] if isinstance(expected, dict) else []
    if mismatched:
        warnings.append('자동 보정 검증 당시와 다른 입력·결과 파일 · ' + ', '.join(mismatched))
    items = []
    for key in ('proposals', 'changes'):
        for item in audit.get(key) or []:
            if isinstance(item, dict):
                items.append({field: value for field, value in item.items() if field != 'before'})
    items = list({(item.get('id'), item.get('rule')): item for item in items}.values())
    status = audit.get('status')
    applied = audit.get('applied') or []
    demoted = audit.get('demoted') or []
    notes.append(f'자동 보정 실행 상태 · {_AUTO_STATES.get(status, status or "미확인")} · 이력 항목 {len(items):,}건 · '
                 f'적용 규칙 {len(applied):,}개 · 제안 전용 전환 {len(demoted):,}개.')
    images = audit.get('images') if isinstance(audit.get('images'), dict) else {}
    before_ref = images.get('before', audit.get('beforeImage'))
    after_ref = images.get('after', audit.get('afterImage'))
    rejected = status == 'fell_back' and bool(audit.get('rejectedImage'))
    if rejected:
        before_ref, after_ref = 'reopened.png', audit['rejectedImage']
    before = _review_frame(folder, before_ref)
    after = _review_frame(folder, after_ref)
    return dict(mode=audit.get('mode'), status=status, requested=audit.get('requested', []), applied=applied,
                demoted=demoted, items=items, counts=audit.get('counts', {}), validation=audit.get('validation', {}),
                checks=audit.get('checks', []), sourceRun=audit.get('sourceRun'), sourceHash=audit.get('sourceHash'),
                modelHash=audit.get('modelHash'), rollbackAvailable=bool(audit.get('rollbackAvailable')) and not mismatched,
                mismatched=mismatched, lockCount=audit.get('lockCount', mobility['summary']['manual']),
                beforeImage=before if after else None, afterImage=after if before else None,
                frameLabels=['복귀한 보정 전 모델', '검증에서 보류된 후보'] if rejected else
                            ['적용 결과', '복원한 모델'] if status == 'rolled_back' else ['보정 전', '저장 결과'],
                notes=audit.get('warnings', []))


def _file_cost(folder, files):
    groups = dict(auxiliary=dict(count=0, bytes=0), review=dict(count=0, bytes=0), previews=dict(count=0, bytes=0))
    for path in folder.iterdir():
        try:
            if not path.is_file() or path.is_symlink() or path.name in {'대지모델.skp','source.skp','verify.skp'}:
                continue
            if '검토' in path.name or '보정이력' in path.name or path.name == MEASUREMENTS:
                kind = 'review'
            elif path.suffix.lower() in {'.png', '.jpg', '.jpeg'} and path.name not in ('ground.png','land.png'):
                kind = 'previews'
            else:
                kind = 'auxiliary'
            groups[kind]['bytes'] += path.stat().st_size
            groups[kind]['count'] += 1
        except OSError:
            continue
    skp = next((item['bytes'] for item in files if item['name'] == '대지모델.skp' and item['sha256']), None)
    materials = None
    if skp is not None:
        try:
            with ZipFile(folder/'대지모델.skp') as model:
                entries = [entry for entry in model.infolist()
                           if entry.filename.startswith('materials/') and not entry.is_dir()]
                materials = dict(entries=len(entries), packedBytes=sum(entry.compress_size for entry in entries),
                                 unpackedBytes=sum(entry.file_size for entry in entries))
        except (OSError, ValueError, BadZipFile):
            pass
    return dict(skpBytes=skp, materials=materials, **groups)


def _rebuild_cost_locations(model, automatic, report, recorded):
    from . import auto_history, cost_plan

    summary = recorded.get('summary')
    tiles = recorded.get('tiles')
    signature = (automatic or {}).get('modelHash')
    if (report.get('version') != 1 or report.get('mode') != 'balanced' or not isinstance(summary, dict) or
            not isinstance(tiles, list) or not tiles or not signature or not isinstance(model, dict)):
        return None
    if not any(isinstance(check, dict) and check.get('ok') is True and check.get('name') == '모델 입력·DXF 보존'
               for check in report.get('checks', [])):
        return None
    try:
        if auto_history.fingerprint(model) != signature:
            return None
        fresh = cost_plan.plan(model, mode='balanced', closed=bool((recorded.get('checks') or {}).get('closedBodies')))
    except (TypeError, ValueError, GEOSException):
        return None
    effects = ('savedFaces','repeatedPlacements','mergedPairs','protectionReasons')
    if any(key not in summary or fresh['summary'].get(key) != summary[key] for key in effects):
        return None
    for key in ('curbMergedPairs','maxPlaneResidualM'):
        if key in summary and summary[key] != fresh['summary'].get(key):
            return None
    def tile_effect(rows):
        return [(tile['id'],tile['x'],tile['y'],tile.get('savedFaces',0))
                for tile in rows if isinstance(tile, dict) and all(key in tile for key in ('id','x','y'))]
    if tile_effect(tiles) != tile_effect(fresh['tiles']):
        return None
    return fresh


def _cost_review(folder, report, plan, files, notes, warnings, *, model=None, automatic=None):
    if not isinstance(report, dict):
        if isinstance(plan, dict):
            warnings.append('비용 계획은 있으나 재열기 실측 파일을 확인할 수 없습니다.')
        else:
            return None
        report = {}
    planning = plan if isinstance(plan, dict) else report.get('planning', {})
    if not isinstance(planning, dict):
        planning = {}
    location_status = 'saved' if isinstance(planning.get('placements'), list) else 'unavailable'
    band_status = 'saved' if isinstance(planning.get('distanceBands'),list) else 'unavailable'
    if location_status == 'unavailable' and planning.get('summary'):
        rebuilt = _rebuild_cost_locations(model,automatic,report,planning)
        if rebuilt:
            if band_status == 'unavailable':
                band_status = 'reconstructed'
            location_status = 'reconstructed'
            planning = {**rebuilt, **planning}
    visible = {key: planning[key] for key in ('summary','tiles','tileSize','distanceBands','placements','checks','warnings')
               if key in planning}
    if isinstance(planning.get('merges'), list):
        visible['merges'] = [{key: value for key, value in row.items() if key in ('id','kind','x','y','reason','path')}
                             for row in planning['merges'] if isinstance(row, dict)]
    if location_status == 'reconstructed':
        notes.append('비용 위치 기록은 저장 모델 지문, 변경 수, 보호 사유와 타일별 절감이 일치하여 재산정했습니다.')
    size = _file_cost(folder, files)
    metrics = report.get('metrics') or {}
    measured = metrics.get('result', {}) if isinstance(metrics, dict) else {}
    current = next((item['sha256'] for item in files if item['name'] == '대지모델.skp'), None)
    drift = bool(measured and size['skpBytes'] is not None and
                 (measured.get('bytes') != size['skpBytes'] or measured.get('sha256') and measured['sha256'] != current))
    if drift:
        warnings.append('비용을 검증할 때와 현재 SKP 파일이 다릅니다. 비용표의 계측값은 이전 기록입니다.')
    if measured and _finite(measured.get('bytes')) is not None:
        notes.append(f'비용 검증 기록 · SKP {measured["bytes"]:,} B · 배치 전개 면과 선은 비용표에서 확인하세요.')
    warnings.extend(str(message) for message in report.get('warnings', []))
    return dict(mode=report.get('mode'), usedMode=report.get('usedMode'), status=report.get('status'),
                checks=report.get('checks', []), metrics=metrics, planning=visible, fileCosts=size,
                targets=dict(bytes=10, expandedFaces=15), warnings=report.get('warnings', []), measuredFileChanged=drift,
                locationStatus=location_status, bandStatus=band_status,
                benchmark=report.get('benchmark'))


def _report(folder):
    files, contents = _read_files(folder)
    warnings, notes = [], []
    model = _parse_json(contents, 'model.json', warnings)
    if model is None:
        raise ValueError('읽을 수 있는 model.json이 있는 대지모델링 결과 폴더를 선택하세요.')
    origin = model.get('origin')
    if not isinstance(origin, list) or len(origin) != 3 or any(_finite(v) is None for v in origin):
        raise ValueError('model.json의 EPSG:5186 모델 원점을 확인하세요.')
    warnings.extend(str(warning) for warning in model.get('mapWarnings') or ())
    missing_core = [record['name'] for record in files[:5] if record['status'] != '지문 기록']
    if missing_core:
        notes.append('주요 산출 자료 없음 또는 읽기 실패 · ' + ' · '.join(missing_core) + '.')
    reports = {name: _parse_json(contents, name, warnings) for name in sorted(JSON_FILES - {'model.json'})}
    spec = reports['input.json']
    rings, site = _site_geometry(model, spec, origin, notes, warnings)
    selected = _selected(model, spec, notes, warnings)
    buildings = _building_rows(model, site, warnings)
    omitted = [dict(id=str(row[0]), reason=str(row[1])) for row in model.get('omitted') or ()
               if isinstance(row, (tuple, list)) and len(row) >= 2]
    layers = model.get('layers')
    if isinstance(layers, list) and len(layers) == 3:
        notes.append(f'기존 조회 건수 · 필지 {layers[0]} · 건물 {layers[1]} · 주소 도형 {layers[2]}.')
    notes.append('모델에 저장된 조회 건수와 경고를 사용했습니다. 조회 페이지 완전성 및 현장 실측은 미확인입니다.')
    if omitted:
        counts = Counter(row['reason'] for row in omitted)
        notes.append('모델 생성에서 제외 · ' + ' · '.join(f'{reason} {count:,}건' for reason, count in counts.items()) + '.')
    totals = dict(total=len(buildings), review=sum(row['review'] for row in buildings),
                  estimated=sum(row['estimated'] for row in buildings),
                  both=sum(row['estimated'] and row['review'] for row in buildings),
                  near=sum(row['near'] is True for row in buildings),
                  nearBoth=sum(row['near'] is True and row['estimated'] and row['review'] for row in buildings),
                  unknownDistance=sum(row['distance'] is None for row in buildings))
    notes.append(f'건물 {totals["total"]:,}개 중 윤곽 대조 {totals["review"]:,}개, 층수 높이 추정 {totals["estimated"]:,}개, '
                 f'두 이슈 동시 {totals["both"]:,}개 · 대지 150m 이내 동시 이슈 {totals["nearBoth"]:,}개.')
    notes.append('건물 윤곽 대조 기준 · 원본 주소 도형과 겹침 비율 0.75 미만 또는 중심 차이 2m 초과. '
                 '거리는 건물 윤곽 면과 대지 면 사이의 평면 최단거리이며 대지 구멍은 제외합니다.')
    corrections = _corrections(model, reports['도로보정기준.json'], notes, warnings)
    streets = model.get('streets') or {}
    crossing_sources = _crossing_source_audit(streets, notes)
    csv_checks = _csv_checks(model, contents, notes, warnings)
    reopen = _reopen(model, reports, files, notes, warnings)
    crossings = diagnostic_crossings.analyze({**model, 'elements': selected})
    mobility = _mobility_review(model, crossings, crossing_sources, corrections, selected, notes, warnings)
    automatic = _automatic_review(folder, reports['자동보정이력.json'], files, mobility, notes, warnings)
    cost = _cost_review(folder,reports[MEASUREMENTS],reports['cost_plan.json'],files,notes,warnings,
                        model=model,automatic=reports['자동보정이력.json'])
    hydro, supports = _water_review(model, notes)
    warnings.extend(crossings['warnings'])
    ends = [end for crossing in crossings['rows'] for end in crossing['ends']]
    changes = sum(end['changed'] for end in ends)
    notes.append(f'횡단보도 {len(crossings["rows"]):,}개 · 양끝 {len(ends):,}곳 · 기존과 판정이 다른 끝 {changes:,}곳. '
                 '접속 판정은 저장된 모델 입력의 평면 검토입니다. 현장 통행, 턱 및 높이 차는 미확인입니다.')
    notes.append('SKP와 DXF는 파일 지문 범위에서 확인했습니다. 이번 진단에서는 직접 열어 형상을 검사하지 않았습니다.')
    return dict(version=__version__, title=str(model.get('address') or '대지모델'),
                source=str(model.get('source') or '표고 출처 미기록'), radius=_finite(model.get('radius')) or 0,
                origin=origin, site=rings, files=files, warnings=list(dict.fromkeys(warnings)), notes=notes,
                omitted=omitted, buildings=buildings, crossings=crossings['rows'],
                walkEnabled='walk' in selected, crossEnabled='crosswalk' in selected, elements=selected,
                totals=totals, layers=layers, mapAreas=model.get('mapAreas'), nearMeters=NEAR_M,
                csvChecks=csv_checks, corrections=corrections, reopen=reopen,
                crossingSourceAudit=crossing_sources, roadStats=streets.get('stats'), hydro=hydro, supports=supports,
                mobility=mobility, automaticCorrection=automatic, cost=cost)


def _render(report, template):
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    safe_payload = payload.translate({ord(char): f'\\u{ord(char):04x}' for char in '<>&\u2028\u2029'})
    summary = [f'지적도 및 대지 생성 · 도시 진단 {report["version"]} · {report["title"]}', report['created'], *report['notes'], '',
               *(f'경고 · {warning}' for warning in report['warnings'])]
    return {
        '도시진단.json': (payload + '\n').encode('utf-8'),
        '진단요약.txt': ('\n'.join(summary) + '\n').encode('utf-8-sig'),
        '도시검토.csv': _review_csv(report).encode('utf-8-sig'),
        '보행주행비교.csv': _mobility_csv(report).encode('utf-8-sig'),
        '도시진단.html': template.replace('__AUDIT_DATA__', safe_payload).encode('utf-8'),
    }


def _reusable_report(base, report, template, rendered):
    try:
        options = []
        for candidate in base.iterdir():
            match = OUTPUT_FOLDER.fullmatch(candidate.name)
            if match and candidate.is_dir():
                stamp, suffix = match.groups()
                options.append((stamp, int(suffix or 0), candidate))
        if not options:
            return None
        stamp, _, newest = max(options)
        if newest.is_symlink() or newest.resolve().parent != base.resolve():
            return None
        for name, contents in rendered.items():
            path = newest / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size != len(contents):
                return None
        original_json = (newest / '도시진단.json').read_bytes()
        previous = json.loads(original_json)
        expected_time = datetime.strptime(stamp, '%Y%m%d_%H%M%S_%f').replace(tzinfo=KST).isoformat(timespec='seconds')
        if not isinstance(previous, dict) or previous.get('created') != expected_time:
            return None
        equivalent = _render({**report, 'created': expected_time}, template)
        if original_json != equivalent['도시진단.json']:
            return None
        if all((newest / name).read_bytes() == contents for name, contents in equivalent.items()):
            return newest / '도시진단.html'
    except (OSError, ValueError, RecursionError):
        pass
    return None


def generate(folder: Path, output_root: Path | None = None, *, reuse: bool = False) -> Path:
    """Read one saved generation and return the path of an independent report."""
    folder = Path(folder).resolve(strict=True)
    report = _report(folder)
    template = (HERE / 'diagnostic_report.html').read_text(encoding='utf-8')
    if template.count('__AUDIT_DATA__') != 1:
        raise ValueError('도시 진단 HTML 양식을 확인하세요.')
    created = datetime.now(KST)
    report['created'] = created.isoformat(timespec='seconds')
    rendered = _render(report, template)
    base = Path(output_root) if output_root is not None else folder / '도시진단'
    if reuse:
        previous = _reusable_report(base, report, template, rendered)
        if previous is not None:
            return previous
    base.mkdir(exist_ok=True, parents=True)
    stamp = created.strftime('%Y%m%d_%H%M%S_%f')
    for suffix in range(1000):
        output = base / (f'{stamp}_{suffix}' if suffix else stamp)
        try:
            output.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError('새 도시 진단 결과 폴더를 만들 수 없습니다.')
    for name, contents in rendered.items():
        with (output / name).open('xb') as file:
            file.write(contents)
    return output / '도시진단.html'

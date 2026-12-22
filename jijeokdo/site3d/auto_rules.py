"""Prepare reversible edits for redundant derived geometry without writing the model."""

import hashlib
import json
import math
from collections import Counter, defaultdict
from copy import deepcopy

from shapely import STRtree
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Polygon

from .elements import LINE_KEYS


DUPLICATE_PAINT = 'duplicate_derived_paint'
RULES = {DUPLICATE_PAINT: '같은 표현의 중복 도색 면 정리'}
PAINT_COLORS = ('blue', 'white', 'yellow')
PAINT_ROLES = ('mark_hd', 'mark_rule')
RULE_PAINT_OPTIONS = {'yellow': ('centre',), 'white': ('lane_lines', 'edge')}
MESH_BATCH = 20_000  # streets.rb splits each independently editable rendering group here.
WELD_M = .003       # streets.rb ignores any face with two vertices closer than this.
MIN_CROSS_M2 = .05 * .0254**2
LOCK_MARGIN = 1.0


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _dict(value):
    return value if isinstance(value, dict) else {}


def _seq(value):
    return value if isinstance(value, (tuple, list)) else ()


def _number(value):
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _ring(values, dimensions):
    vertices = [tuple(map(_number, _seq(row)[:dimensions])) for row in _seq(values)]
    return tuple(vertices) if vertices and all(len(row) == dimensions and None not in row for row in vertices) else ()


def _cyclic(vertices):
    return min(vertices[i:] + vertices[:i] for i in range(len(vertices)))


def _triangle(vertices):
    if len(vertices) != 3:
        return None
    if min(math.dist(vertices[i], vertices[i-1]) for i in range(3)) < WELD_M:
        return None
    a, b, c = vertices
    u, v = [b[i]-a[i] for i in range(3)], [c[i]-a[i] for i in range(3)]
    cross = math.hypot(*(u[i-2]*v[i-1] - u[i-1]*v[i-2] for i in range(3)))
    if cross < MIN_CROSS_M2:
        return None
    area = Polygon([p[:2] for p in vertices])
    return area if area.is_valid and area.area > 0 else None


def _shape(ring):
    points = _ring(ring, 2)
    if len(points) < 3:
        return None
    polygon = Polygon(points)
    return polygon if polygon.is_valid and polygon.area > 0 else None


def _protected(street, locks, origin):
    references = _dict(street.get('references'))
    bars = _dict(street.get('bars_xy'))
    settings = dict(locks) if isinstance(locks, dict) else {str(key): {} for key in (locks or ())}
    entries = {ident: reference['edit'] for ident, reference in references.items()
               if isinstance(reference, dict) and isinstance(reference.get('edit'), dict)}
    entries.update({ident: _dict(values) for ident, values in settings.items() if not ident.startswith('derived-paint:')})
    areas, indices, missing = [], [], []
    for ident, edit in entries.items():
        ref = _dict(references.get(ident))
        source = [polygon for ring in _seq(ref.get('rings')) if (polygon := _shape(ring)) is not None]
        current = [polygon for ring in _seq(bars.get(ident)) if (polygon := _shape(ring)) is not None]
        ends = list(map(_number, _seq(edit.get('ends'))))
        width = _number(edit.get('width'))
        if len(ends) == 4 and None not in ends and width is not None and width > 0 and origin is not None:
            a, b = [(ends[i] - origin[0], ends[i+1] - origin[1]) for i in (0, 2)]
            if a != b:
                current.append(LineString([a, b]).buffer(width/2, cap_style='flat'))
        elif all(key in edit for key in ('dx', 'dy', 'angle')):
            dx, dy, angle = [_number(edit[key]) for key in ('dx', 'dy', 'angle')]
            if None not in (dx, dy, angle):
                current.extend(translate(rotate(part, angle, origin='centroid'), dx, dy) for part in source)
        if not source and not current:
            missing.append(ident)
            continue
        for polygon in [*source, *current]:
            areas.append(polygon.buffer(LOCK_MARGIN, quad_segs=2))
            indices.append(ident)
    return STRtree(areas), indices, sorted(missing), set(settings)


def _crossing_tree(street):
    # White HD batches can contain accepted crossings. Keep their exact final XY footprint untouched.
    bars, audits = street.get('bars_xy'), street.get('crossing_audit')
    if not isinstance(bars, dict) or not isinstance(audits, list):
        return None
    if any(not isinstance(row, list) or len(row) < 2 or not isinstance(row[0], str)
           or (row[-1] == '생성' and row[0] not in bars) for row in audits):
        return None
    shapes = []
    for group in bars.values():
        if not _seq(group):
            return None
        for ring in group:
            polygon = _shape(ring)
            if polygon is None:
                return None
            shapes.append(polygon)
    return STRtree(shapes)


def _slot_reason(street, role, color):
    if role != 'mark_hd':
        return None
    supports = street.get('supported_outputs', [])
    if not isinstance(supports, list):
        return '지지면 슬롯 기록 형식 미확인'
    for row in supports:
        if not isinstance(row, dict) or not row.get('role'):
            return '지지면 슬롯 기록 형식 미확인'
        if row['role'] == 'mark_hd' and (row.get('color') == color or row.get('color') not in PAINT_COLORS):
            return '같은 색 지지면 슬롯의 배열 위치 보호'
    return None


def _enabled(elements, role, color):
    if not isinstance(elements, list):
        return True  # Older saved models used the all-enabled convention.
    if role == 'mark_rule':
        allowed = RULE_PAINT_OPTIONS.get(color, ())
    else:
        allowed = (*LINE_KEYS, 'crosswalk') if color == 'white' else LINE_KEYS
    return any(key in elements for key in allowed)


def _evidence(vertices, role, color, keeper, count, area):
    x = sum(point[0] for point in vertices) / 3
    y = sum(point[1] for point in vertices) / 3
    return dict(x=x, y=y, role=role, color=color, support='ground', retainIndex=keeper,
                coveredAreaM2=round(area, 8), affectedAreaM2=0, vertexDeltaM=0, coincidentCopiesBefore=count,
                beforeRings=[[list(point[:2]) for point in vertices]],
                afterRings=[[list(point[:2]) for point in vertices]],
                scope='단일 출력 묶음 · 같은 색, 지지면, 방향, XYZ 삼각면. 원본 참조·횡단·층은 보존.')


def plan(model, locks=(), enabled_rules=()):
    """Plan per-face removals. Leave source geometry, settings and revision files untouched."""
    selected = set(enabled_rules or ())
    issues, changes, warnings = [], [], []
    street = _dict(_dict(model).get('streets'))
    raw_origin = _seq(_dict(model).get('origin'))
    origin = tuple(map(_number, raw_origin[:2]))
    origin = origin if len(origin) == 2 and None not in origin else None
    protected, protected_ids, unknown_locks, lock_ids = _protected(street, locks, origin)
    crossings = _crossing_tree(street)
    elements = _dict(model).get('elements')
    if unknown_locks:
        warnings.append(f'잠금 위치를 대조할 수 없는 원본 {len(unknown_locks)}건 · 자동 보정 보류')
    if selected.difference(RULES):
        warnings.append('알 수 없는 자동 보정 규칙 선택 · 미등록 규칙 무시')
    derived_locks = {key.rsplit(':', 1)[0] for key in lock_ids if key.startswith('derived-paint:')}
    counts = Counter()
    sections = []
    for role in PAINT_ROLES:
        for color in PAINT_COLORS:
            faces = _dict(street.get(role)).get(color)
            if not isinstance(faces, list) or not faces:
                continue
            counts['facesExamined'] += len(faces)
            source = [[] for _ in faces]
            buckets = defaultdict(list)
            same_xy = defaultdict(set)
            same_xyz = defaultdict(set)
            slot_reason = _slot_reason(street, role, color)
            active = _enabled(elements, role, color)
            for index, face in enumerate(faces):
                vertices = _ring(face, 3)
                if len(vertices) != 3:
                    continue
                key = _cyclic(vertices)
                source[index] = key
                buckets[key].append(index)
                xy = tuple(sorted(point[:2] for point in vertices))
                same_xy[xy].add(tuple(sorted(vertices)))
                same_xyz[tuple(sorted(vertices))].add(key)
            removed = []
            for vertices, indices in buckets.items():
                xyz = tuple(sorted(vertices))
                xy = tuple(sorted(p[:2] for p in vertices))
                conflicts = len(same_xy[xy]) > 1 or len(same_xyz[xyz]) > 1
                if len(indices) == 1 and not conflicts:
                    continue
                area = _triangle(vertices)
                digest = fingerprint(vertices)
                cluster_id = f'derived-paint:{role}:{color}:{digest[:20]}'
                retain = indices[0]
                checked = indices[1:] if len(indices) > 1 else indices
                for nth, idx in enumerate(checked, 2 if len(indices) > 1 else 1):
                    ident = f'{cluster_id}:{nth}'
                    reason = None
                    if not active or origin is None:
                        reason = '노면 표시 꺼짐 또는 모델 원점 미확인'
                    elif area is None:
                        reason = '퇴화 형상 또는 출력 최소 면 기준 미달 · 유효 표현 확인 불가'
                        counts['invalidDuplicates'] += 1
                    elif conflicts:
                        reason = '같은 XY에서 Z 또는 면 방향이 달라 동일 표현을 확정할 수 없음'
                    elif slot_reason:
                        reason = slot_reason
                    elif len(faces) > MESH_BATCH:
                        reason = '복수 편집 묶음의 면 순서 보호'
                    elif unknown_locks or cluster_id in derived_locks:
                        reason = '잠금 원본 또는 위치를 변경하지 않도록 보류'
                    elif (found := protected.query(area, predicate='intersects')).size:
                        reason = '수동 보정·잠금 주변 ' + ', '.join(sorted({protected_ids[i] for i in found}))
                    elif role == 'mark_hd' and color == 'white' and (crossings is None or crossings.query(area, predicate='intersects').size):
                        reason = '횡단보도 흰색 면 또는 원본 역할 근거 미확인'
                    evidence = _evidence(vertices, role, color, retain, len(indices), area.area if area is not None else 0)
                    if slot_reason:
                        evidence['support'] = None
                    row = dict(rule=DUPLICATE_PAINT, id=ident, x=evidence['x'], y=evidence['y'],
                               evidence=evidence, sourceFingerprint=fingerprint(faces[idx]),
                               path=['streets', role, color, idx])
                    if reason is not None:
                        counts['held'] += 1
                        issues.append(dict(row, status='held', reason=reason))
                    elif DUPLICATE_PAINT not in selected:
                        counts['eligible'] += 1
                        issues.append(dict(row, status='eligible', reason='정확 중복 확인 · 규칙 선택 후 적용 가능'))
                    else:
                        counts['eligible'] += 1
                        removed.append(idx)
                        evidence['coincidentCopiesAfter'] = 1
                        changes.append(dict(row, op='remove', before=deepcopy(faces[idx]), status='applied',
                                            reason='같은 편집 묶음의 정확히 동일한 삼각면 한 개로 표현 유지'))
            if removed:
                removed = set(removed)
                before_keys = {key for key in source if key}
                after_keys = {key for idx, key in enumerate(source) if key and idx not in removed}
                if before_keys != after_keys:
                    raise ValueError('중복 제거 전후 고유 도색 면 지문 불일치')
                sections.append(dict(path=['streets', role, color], before=len(faces), after=len(faces)-len(removed),
                                     uniqueBefore=len(before_keys), uniqueAfter=len(after_keys),
                                     uniqueFingerprint=fingerprint(sorted(before_keys)), coverageDeltaM2=0))
    changes.sort(key=lambda row: (tuple(row['path'][:3]), -row['path'][3]))
    return dict(changes=changes, proposals=issues, warnings=warnings,
                counts=dict(facesExamined=counts['facesExamined'], eligible=counts['eligible'], held=counts['held'],
                            invalidDuplicates=counts['invalidDuplicates'], applied=len(changes)),
                validation=dict(sections=sections, changedLocks=0, newMissing=0, newHardConflicts=0,
                                affectedAreaM2=0, uniquePaintCoveragePreserved=True,
                                proof='같은 출력 묶음의 고유 방향 포함 XYZ 삼각면 집합 전후 일치. 원본 참조·비대상 배열은 변경 요청에서 제외.'))

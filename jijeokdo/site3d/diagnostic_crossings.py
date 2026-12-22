"""Compare the existing approach decisions with final sidewalk top faces."""
import math

import numpy as np
import shapely as sh
from shapely.affinity import affine_transform

WALK_LAYERS = {
    'walk_rule': '폭원 추정 보도',
    'walk_hd': '정밀 보도',
    'walk_edge': '경계 추정 보도',
}
OFFSETS = (.60, 0., -.60)
RAY_LENGTH = 5.25
MIN_RUN = .60
MAX_GAP = 3.25
EPS = 1e-9
WINDOW = sh.box(-2.3, -3.25, 6.2, 3.25)
RAYS = [sh.LineString([(0., offset), (RAY_LENGTH, offset)]) for offset in OFFSETS]

CANDIDATE = '접속 후보'
FAR = '이격 과다'
UNKNOWN = '연결 미확인'
MISSING = '자료 부족'


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    return None


def _xy(point):
    if isinstance(point, (list, tuple)) and len(point) >= 2:
        x, y = map(_number, point[:2])
        if x is not None and y is not None:
            return x, y
    return None


def _ring(points, size):
    if not isinstance(points, (list, tuple)) or len(points) != size:
        return None
    xy = [_xy(point) for point in points]
    if any(point is None for point in xy):
        return None
    return xy


def _polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == 'Polygon':
        yield geometry
    elif geometry.geom_type in ('MultiPolygon', 'GeometryCollection'):
        for part in geometry.geoms:
            yield from _polygons(part)


def _rings(geometry):
    rings = []
    for polygon in _polygons(geometry):
        for ring in [polygon.exterior, *polygon.interiors]:
            rings.append([[round(x, 4), round(y, 4)] for x, y in ring.coords])
    return rings


def _walk_tree(street, warnings):
    surfaces, layers = [], []
    supported = street.get('supported_outputs', [])
    elevated = set()
    if isinstance(supported, (list, tuple)):
        for row in supported:
            if not isinstance(row, dict) or row.get('role') != 'walk_hd' or row.get('support') in (None, 'ground'):
                continue
            start, count = row.get('start'), row.get('count')
            if type(start) is int and type(count) is int and start >= 0 and count > 0:
                faces = street.get('walk_hd')
                if isinstance(faces, (list, tuple)):
                    elevated.update(range(start, min(len(faces),start+count)))
    for key, label in WALK_LAYERS.items():
        faces = street.get(key, [])
        if not isinstance(faces, (list, tuple)):
            warnings.append(f'{label} 윗면 목록 형식 오류')
            continue
        coordinates = []
        malformed = 0
        for index, face in enumerate(faces):
            if key == 'walk_hd' and index in elevated:
                continue
            # Generated top faces are triangles. Four-point faces are curb walls.
            if isinstance(face, (list, tuple)) and len(face) == 4:
                continue
            ring = _ring(face, 3)
            if ring is None:
                malformed += 1
            else:
                coordinates.append(ring)
        if coordinates:
            triangles = sh.polygons(coordinates)
            usable = sh.area(triangles) > 0
            surfaces.extend(triangles[usable])
            layers.extend([key] * int(usable.sum()))
            malformed += int((~usable).sum())
        if malformed:
            warnings.append(f'{label} 윗면 {malformed}개 좌표·형상 오류')
    return sh.STRtree(surfaces), np.asarray(layers)


def _old_approaches(street):
    rows = street.get('approaches')
    if not isinstance(rows, (list, tuple)):
        return {}
    result = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        ident, side, _, _, gap, check = row[:6]
        if isinstance(ident, str) and side in ('A', 'B') and check in (CANDIDATE, FAR, UNKNOWN):
            result[(ident, side)] = (check, _number(gap))
    return result


def _centers(model, street):
    origin = _xy(model.get('origin'))
    rows = street.get('crossing_audit')
    if origin is None or not isinstance(rows, (list, tuple)):
        return {}
    centers = {}
    for row in rows:
        if isinstance(row, (list, tuple)) and row and isinstance(row[0], str):
            center = _xy(row[1:3])
            if center is not None:
                x, y = center[0] - origin[0], center[1] - origin[1]
                if math.isfinite(x) and math.isfinite(y):
                    centers[row[0]] = (x, y)
    return centers


def _intervals(ray, surface):
    """Use continuous ray coverage, including adjoining pieces across layers."""
    sections = []
    for part in sh.get_parts(ray.intersection(surface)):
        if part.geom_type == 'LineString':
            lo, _, hi, _ = part.bounds
            sections.append((lo, hi))
    merged = []
    for lo, hi in sorted(sections):
        if merged and lo <= merged[-1][1] + EPS:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _first_gap(ray, surface):
    return next((lo for lo, hi in _intervals(ray, surface) if hi - lo >= MIN_RUN - EPS), None)


def _passing(gap):
    return gap is not None and gap <= MAX_GAP + EPS


def _end_evidence(check, hits, changed, old_gap, surfaces, layer_keys):
    if check == MISSING:
        return '최종 보도 윗면·횡단 막대 자료 부족'
    if changed:
        coverage = []
        for key, name in WALK_LAYERS.items():
            coverage.extend((lo, hi, name)
                            for lo, hi in _intervals(RAYS[1], sh.union_all(surfaces[layer_keys == key])))
        intervals = [f'{name} {lo:.4f}~{hi:.4f}m (길이 {hi-lo:.4f}m)' for lo, hi, name in coverage]
        layer_details = ' · '.join(intervals) if intervals else '중앙선 보도 구간 없음'
        evidence = f'중앙선 판정 변경 · 보도별 구간 {layer_details}'
        center = hits[1]
        first = min(((lo, name) for lo, hi, name in coverage if hi - lo >= MIN_RUN - EPS), default=None)
        if center is not None and first is not None and old_gap is not None:
            separate, first_layer = first
            joined = any(name != first_layer and hi - lo < MIN_RUN - EPS and
                         abs(lo - center) <= EPS and abs(hi - separate) <= EPS for lo, hi, name in coverage)
            if joined and abs(separate - old_gap) <= .005 + EPS:
                evidence += (f' · 보도 유형별 첫 유효 구간 {separate:.4f}m · 합집합 첫 유효 구간 {center:.4f}m. '
                             '길이 기준에 못 미친 구간이 다음 유형의 보도에 끊김 없이 이어집니다.')
        return evidence
    if check == UNKNOWN:
        return '중앙선 5.25m 안에서 연속 0.60m 이상 보도 구간 미확인'
    if len(set(map(_passing, hits))) > 1:
        return '좌·중앙·우의 3.25m 접속 판정이 다름'
    return '최종 보도 윗면 XY에서 첫 연속 0.60m 이상 구간까지 측정'


def _analyze_end(side, point, direction, bars, tree, layer_keys, old):
    check, hits, changed = MISSING, [None] * 3, False
    old_check, gap = old
    surfaces = np.array([], dtype=object)
    keys = np.array([])
    walk = []
    bar_rings = []
    if point is not None:
        x, y = point
        u, v = direction
        axes = np.array([[u, -v], [v, u]])

        def to_local(coordinates):
            return (coordinates - point) @ axes

        for bar in sh.intersection(sh.transform(bars, to_local), WINDOW):
            bar_rings.extend(_rings(bar))
        if len(tree.geometries):
            bounds = affine_transform(WINDOW, [u, -v, v, u, x, y])
            indices = tree.query(bounds, predicate='intersects')
            surfaces = sh.transform(tree.geometries[indices], to_local)
            keys = layer_keys[indices]
            surface = sh.union_all(surfaces).intersection(WINDOW)
            walk = _rings(surface)
            hits = [_first_gap(ray, surface) for ray in RAYS]
            center = hits[1]
            check = UNKNOWN if center is None else (CANDIDATE if _passing(center) else FAR)
            changed = old_check != MISSING and old_check != check
    x, y = (None, None) if point is None else map(float, point)
    return dict(side=side, x=x, y=y, old=old_check, gap=gap, hits=hits,
                check=check, changed=changed, walk=walk, bars=bar_rings,
                evidence=_end_evidence(check, hits, changed, gap, surfaces, keys))


def _level(ends):
    if any(MISSING in (end['old'], end['check']) for end in ends):
        return 4, '기존 판정 또는 최종 검사 자료 부족'
    old_candidates = sum(end['old'] == CANDIDATE for end in ends)
    if not old_candidates:
        return 0, '기존 양끝 접속 보류'
    if old_candidates == 1:
        reason = '기존 한쪽 접속 보류'
        if any(end['changed'] for end in ends):
            reason += ' · 중앙선 판정 변경'
        return 1, reason
    if any(end['changed'] or not all(map(_passing, end['hits'])) for end in ends):
        return 2, '최종 보도 윗면의 중앙·좌우 접속 추가 검토'
    return 3, '양끝 중앙·좌우 접속 후보'


def analyze(model: dict) -> dict:
    """Read model-local XY and preserve the original end decisions for review."""
    rows, warnings = [], []
    report = dict(rows=rows, warnings=warnings)
    if not isinstance(model, dict):
        warnings.append('모델 자료 형식 오류')
        return report
    elements = model.get('elements')
    explicit = isinstance(elements, (list, tuple))
    if explicit and 'crosswalk' not in elements:
        warnings.append('횡단보도 생성 꺼짐')
        return report
    street = model.get('streets')
    if not isinstance(street, dict):
        warnings.append('도로 모델 자료 없음')
        return report
    groups = street.get('bars_xy')
    if not isinstance(groups, dict) or not groups:
        warnings.append('생성된 횡단보도 막대 자료 없음')
        return report
    if explicit and 'walk' not in elements:
        warnings.append('보도 생성 꺼짐 · 최종 보도 윗면 검사 불가')
        tree, keys = sh.STRtree([]), np.array([])
    else:
        tree, keys = _walk_tree(street, warnings)
        if not len(tree.geometries):
            warnings.append('최종 보도 윗면 자료 없음')
    previous = _old_approaches(street)
    centers = _centers(model, street)
    for ident, group in groups.items():
        if not isinstance(ident, str) or not ident:
            warnings.append('횡단보도 ID 형식 오류')
            continue
        rings = [_ring(bar, 4) for bar in group] if isinstance(group, (list, tuple)) else []
        bars = [sh.Polygon(ring) for ring in rings if ring is not None]
        valid = len(bars) >= 2 and len(bars) == len(rings) and all(bar.is_valid and bar.area > 0 for bar in bars)
        points = directions = (None, None)
        if valid:
            a, b = sh.get_coordinates(sh.centroid([bars[0], bars[-1]]))
            axis = b - a
            length = math.hypot(*axis)
            if math.isfinite(length) and length >= 1.:
                points, directions = (a, b), (-axis/length, axis/length)
        if points[0] is None:
            warnings.append(f'{ident} 횡단보도 막대 또는 진행 방향 자료 오류')
        center = centers.get(ident)
        if center is None and points[0] is not None:
            center = tuple(points[0] / 2. + points[1] / 2.)
        if center is None:
            continue
        ends = [_analyze_end(side, point, direction, bars, tree, keys, previous.get((ident, side), (MISSING, None)))
                for side, point, direction in zip(('A', 'B'), points, directions)]
        level, reason = _level(ends)
        rows.append(dict(id=ident, x=float(center[0]), y=float(center[1]), level=level, reason=reason, ends=ends))
    if any(end['old'] == MISSING for row in rows for end in row['ends']):
        warnings.append('일부 횡단보도의 기존 끝 판정 자료 없음')
    return report

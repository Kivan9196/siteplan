"""Read-only inspection of modeled crossing ends and pedestrian connections."""

import hashlib
import itertools
import math
from collections import Counter, defaultdict

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon, box

from .diagnostic_crossings import MAX_GAP, MIN_RUN, RAY_LENGTH, WALK_LAYERS


BAND = 1.20
STEP_REVIEW = .08
ISLAND_MAX_AREA = 120.
ISLAND_MAX_SPAN = 30.
EPS = 1.e-7
GROUND = 'ground'
CRITERIA = dict(width=BAND, depth=MIN_RUN, maxGap=MAX_GAP, search=RAY_LENGTH,
                modeledStepReview=STEP_REVIEW, islandMaxArea=ISLAND_MAX_AREA, islandMaxSpan=ISLAND_MAX_SPAN,
                scope='모델 검토 수치. 현장 통행·접근성·안전 적합은 미검증.')


def _items(value):
    return value if isinstance(value, (tuple, list)) else ()


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _coord(point):
    point = _items(point)
    if len(point) < 2:
        return None
    xy = tuple(map(_number, point[:2]))
    return xy if None not in xy else None


def _parts(geometry):
    for part in sh.get_parts(geometry):
        if part.is_empty:
            continue
        if part.geom_type == 'Polygon':
            yield part
        elif part.geom_type in ('MultiPolygon', 'GeometryCollection'):
            yield from _parts(part)


def _polygon(loops):
    rings = [[_coord(point) for point in ring] for ring in loops if isinstance(ring, (list, tuple))]
    if not rings or any(len(ring) < 3 or None in ring for ring in rings):
        return None
    result = Polygon(rings[0], rings[1:])
    return result if result.is_valid and result.area > EPS else None


def _round(value, digits=3):
    return None if value is None else round(float(value), digits)


class TriangleIndex:
    """Index valid XY triangles and retain their model Z independently."""

    def __init__(self, faces):
        projection, elevations = [], []
        for face in faces:
            if len(_items(face)) != 3:
                continue
            points = [_coord(point) for point in face]
            if None in points:
                continue
            projection.append(points)
            elevations.append([_number(point[2]) if len(point) > 2 else None for point in face])
        xy = np.asarray(projection, dtype=float).reshape(-1, 3, 2)
        self.z = np.asarray(elevations, dtype=float).reshape(-1, 3)
        polygons = sh.polygons(xy)
        usable = sh.area(polygons) > EPS
        self.xy, self.z = xy[usable], self.z[usable]
        self.tree = sh.STRtree(polygons[usable])

    def heights(self, points):
        answers = [[] for _ in points]
        if not self.xy.size or not len(points):
            return answers
        queries, triangles = self.tree.query(sh.points(points), predicate='dwithin', distance=EPS)
        if not len(queries):
            return answers
        a, b, c = self.xy[triangles].transpose(1, 0, 2)
        p = np.asarray(points, dtype=float)[queries] - a
        u, v = b - a, c - a
        area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        beta = (p[:, 0] * v[:, 1] - p[:, 1] * v[:, 0]) / area
        gamma = (u[:, 0] * p[:, 1] - u[:, 1] * p[:, 0]) / area
        z = np.sum(self.z[triangles] * np.transpose([1. - beta - gamma, beta, gamma]), axis=1)
        for query, height in zip(queries, z):
            if math.isfinite(height):
                answers[query].append(float(height))
        return answers


def _terrain(model):
    nodes = _items(model.get('nodes'))
    for face in _items(model.get('triangles')):
        if len(_items(face)) == 3 and all(type(i) is int and 0 <= i < len(nodes) for i in face):
            yield [nodes[index] for index in face]


def _walk_groups(street):
    by_support = defaultdict(list)
    hd = _items(street.get('walk_hd'))
    elevated = {}
    for row in _items(street.get('supported_outputs')):
        row = _mapping(row)
        if row.get('role') != 'walk_hd':
            continue
        offset, count, support = row.get('start'), row.get('count'), row.get('support')
        if type(offset) is int and type(count) is int and offset >= 0 and count > 0:
            if isinstance(support, str) and support != GROUND:
                elevated.update((i, support) for i in range(offset, min(offset + count, len(hd))))
    for layer in WALK_LAYERS:
        for index, face in enumerate(_items(street.get(layer))):
            by_support[elevated.get(index, GROUND) if layer == 'walk_hd' else GROUND].append(face)
    return {support: TriangleIndex(faces) for support, faces in by_support.items()}


def _pose(bars):
    bars = _items(bars)
    if len(bars) < 2:
        return None
    first, last = (_polygon([ring]) for ring in (bars[0], bars[-1]))
    if first is None or last is None:
        return None
    ends = np.array([[p.centroid.x, p.centroid.y] for p in (first, last)], dtype=float)
    direction = ends[1] - ends[0]
    length = np.linalg.norm(direction)
    return None if length < 1. or not math.isfinite(length) else (ends, direction / length)


class EndFrame:
    def __init__(self, origin, direction):
        self.origin = origin
        x, y = direction
        self.axes = np.array([[x, -y], [y, x]])

    def at(self, coordinates):
        return coordinates @ self.axes.T + self.origin

    def local(self, geometry):
        return sh.transform(geometry, lambda points: (points - self.origin) @ self.axes)

    def box(self, lo, hi, width):
        return Polygon(self.at(np.array([[lo, -width/2], [hi, -width/2], [hi, width/2], [lo, width/2]])))


def _continuous_runs(surface, width):
    """Project uncovered regions, then take their complement on the outward axis.

    A retained interval contains the whole centered width at every station,
    including positions between the three prior diagnostic rays.
    """
    domain = box(0, -width / 2, RAY_LENGTH, width / 2)
    gaps = sorted((p.bounds[0], p.bounds[2]) for p in _parts(domain.difference(surface)) if p.area > EPS)
    result, end = [], 0.
    for a, b in gaps:
        if a - end > EPS:
            result.append((end, a))
        end = max(end, b)
    if RAY_LENGTH - end > EPS:
        result.append((end, RAY_LENGTH))
    return result


def _landing(surface):
    runs = _continuous_runs(surface, BAND)
    qualifying = [row for row in runs if row[1] - row[0] >= MIN_RUN - EPS]
    first = next(iter(qualifying), None)
    if first is not None and first[0] <= MAX_GAP + EPS:
        return BAND, first, runs, True
    low, high, best = 0., BAND, first
    for _ in range(12):
        width = (low + high) / 2
        match = next(((a, b) for a, b in _continuous_runs(surface, width)
                      if a <= MAX_GAP + EPS and b - a >= MIN_RUN - EPS), None)
        if match is None:
            high = width
        else:
            low, best = width, match
    if best is None:
        best = max(runs, key=lambda row: row[1] - row[0], default=None)
    return low, best, runs, False


def _components(walk):
    geometries, rows = [], []
    for support, mesh in sorted(walk.items()):
        merged = sh.union_all(mesh.tree.geometries)
        for part in _parts(merged):
            tag = hashlib.sha256(sh.normalize(part).wkb).hexdigest()[:14]
            geometries.append(part)
            rows.append((support, f'{support}:{tag}'))
    return sh.STRtree(geometries), rows


def _obstacles(model, street):
    values, shapes = [], []

    def add(polygon, ident, kind, bottom, top, support):
        shapes.append(polygon)
        values.append(dict(id=ident, kind=kind, low=bottom, high=top, support=support))

    for index, source in enumerate(_items(model.get('buildings')), 1):
        source = _mapping(source)
        building = _polygon(_items(source.get('loops')))
        if building is None:
            continue
        bottom, height = _number(source.get('base')), _number(source.get('height'))
        top = bottom + height if bottom is not None and height is not None else None
        add(building, str(source.get('id') or f'건물 {index}'), '건물', bottom, top, None)
    for row in _items(_mapping(model.get('hydro')).get('surfaces')):
        row = _mapping(row)
        polygon = _polygon(_items(row.get('loops')))
        if row.get('status') == 'accepted' and polygon is not None:
            add(polygon, str(row.get('id') or '수계'), '수계', None, None, GROUND)
    for index, row in enumerate(_items(model.get('underpasses')), 1):
        row = _mapping(row)
        opening = _polygon([_items(row.get('rim'))])
        if opening is not None:
            add(opening, str(row.get('supportId') or f'underpass:{index}'), '지하차도 개구', None, None, GROUND)
    furniture = _mapping(street.get('furniture'))
    elements = model.get('elements')
    for key, kind, radius, height in (('trees', '가로수', .15, 2.5), ('lights', '가로등', .10, 2.)):
        option = 'street_trees' if key == 'trees' else key
        if isinstance(elements, list) and option not in elements:
            continue
        for index, source in enumerate(_items(furniture.get(key)), 1):
            xy = _coord(source)
            if xy is not None:
                base = _number(source[2]) if len(source) > 2 else None
                add(Point(xy).buffer(radius, quad_segs=4), f'{key}:{index}', kind, base,
                    base + height if base is not None else None, GROUND)
    if not isinstance(elements, list) or 'guards' in elements:
        elevated = {}
        guards = _items(furniture.get('guards'))
        for row in _items(street.get('supported_outputs')):
            row = _mapping(row)
            offset, count, support = row.get('start'), row.get('count'), row.get('support')
            if row.get('role') == 'guards' and type(offset) is int and type(count) is int and offset >= 0 and count > 0:
                elevated.update((i, support) for i in range(offset, min(len(guards), offset + count)))
        for index, source in enumerate(guards):
            for a, b in itertools.pairwise(_items(source)):
                a_xy, b_xy = _coord(a), _coord(b)
                if a_xy is None or b_xy is None or a_xy == b_xy:
                    continue
                z = [_number(p[2]) if len(p) > 2 else None for p in (a, b)]
                add(LineString([a_xy, b_xy]).buffer(.03, cap_style='flat'), f'guards:{index+1}', '보호시설',
                    min(z) if None not in z else None, max(z) + .8 if None not in z else None,
                    elevated.get(index, GROUND))
    return sh.STRtree(shapes), values


def _z(values):
    return sum(values) / len(values) if values and max(values) - min(values) <= .04 else None


class Reviewer:
    """Reuse model indexes for original and translated crossing candidates."""

    def __init__(self, model):
        self.street = _mapping(model.get('streets'))
        enabled = model.get('elements')
        self.walk_enabled = not isinstance(enabled, list) or 'walk' in enabled
        self.cross_enabled = not isinstance(enabled, list) or 'crosswalk' in enabled
        self.walk = _walk_groups(self.street) if self.walk_enabled else {}
        self.components, self.component_rows = _components(self.walk)
        self.component_index = {ident: i for i, (_, ident) in enumerate(self.component_rows)}
        self.terrain = TriangleIndex(_terrain(model))
        self.obstacles, self.obstacle_rows = _obstacles(model, self.street)
        origin = _coord(model.get('origin'))
        island_points = []
        if origin is not None:
            for row in _items(self.street.get('edge_audit')):
                if len(_items(row)) >= 4 and '교통섬' in str(row[-1]):
                    xy = _coord(row[:2])
                    if xy is not None:
                        island_points.append(Point(xy[0] - origin[0], xy[1] - origin[1]))
        self.island_evidence = sh.STRtree(island_points)

    def _end(self, side, frame):
        record = dict(side=side, x=None, y=None, status='unknown', reason='횡단 막대 또는 보도 자료 없음',
                      gap=None, width=None, depth=None, support=None, heightDelta=None, component=None,
                      obstacles=[], islandLinks=[], evidence='', fullBand=False, fullWidthRuns=[], landing=None)
        if frame is None:
            return record
        record.update(x=float(frame.origin[0]), y=float(frame.origin[1]))
        if not self.walk_enabled or not self.cross_enabled:
            record['reason'] = '보도 생성 꺼짐' if not self.walk_enabled else '횡단보도 생성 꺼짐'
            return record
        window = frame.box(0, RAY_LENGTH, BAND)
        local_window = box(0, -BAND / 2, RAY_LENGTH, BAND / 2)
        ground, separated = [], set()
        for idx in self.components.query(window, predicate='intersects'):
            support, ident = self.component_rows[idx]
            geometry = self.components.geometries[idx]
            if support != GROUND:
                separated.add(support)
                continue
            surface = frame.local(geometry.intersection(window.buffer(EPS))).intersection(local_window)
            if surface.area <= EPS:
                continue
            width, run, runs, complete = _landing(surface)
            if run is not None:
                gap, end = run
                ground.append((complete, width, gap, end, ident, runs))
        if not ground:
            record.update(status='unknown' if not self.components.geometries.size else 'review',
                          reason='다른 지지면의 보도만 겹침' if separated else '폭을 이룬 지상 보도 윗면 미확인')
            record['evidence'] = '횡단 막대는 지상 모델. 다른 지지면의 평면 중첩은 제외.'
            record['otherSupports'] = sorted(separated)
            record['obstacles'] = self._check_obstacles(window)
            return record
        complete, width, gap, end, ident, runs = min(ground, key=lambda item: (not item[0], -item[1], item[2], item[4]))
        depth = end - gap
        record.update(gap=_round(gap), width=_round(width), depth=_round(depth), support=GROUND,
                      component=ident, fullBand=complete, fullWidthRuns=[[_round(a), _round(b)] for a, b in runs],
                      otherSupports=sorted(separated),
                      evidence='동일 지지면에서 띠 전체를 조사 · 고리 구멍 및 폭 일부의 단절을 포함.')
        landing = frame.at(np.array([[gap + min(.06, depth / 2), 0.]]))[0]
        record['landing'] = list(map(float, landing))
        sample_width = BAND if complete else width
        measured_depth = min(depth, MIN_RUN)
        stations = [gap + measured_depth * fraction for fraction in (.1, .5, .9)]
        query = frame.at(np.array([[station, sample_width * offset] for station in stations
                                   for offset in (-.375, 0., .375)]))
        top = [_z(value) for value in self.walk[GROUND].heights(query)]
        ground_z = [_z(value) for value in self.terrain.heights(query)]
        deltas = [a - b for a, b in zip(top, ground_z) if a is not None and b is not None]
        if sample_width > .01 and len(deltas) == len(top):
            record['heightDelta'] = _round(max(deltas, key=abs))
            record['heightDeltas'] = list(map(_round, deltas))
        record['heightSamples'] = len(deltas)
        route = frame.box(0, min(RAY_LENGTH, gap + MIN_RUN), BAND)
        record['obstacles'] = self._check_obstacles(route)
        if not complete:
            record['status'] = 'review'
            record['reason'] = ('연속 폭 또는 깊이 부족' if gap <= MAX_GAP + EPS else '연속 보도까지 이격 과다')
            if record['obstacles']:
                record['reason'] += ' · 모델 장애물 중첩 검토'
        elif record['obstacles']:
            record.update(status='review', reason='통과 띠의 모델 장애물 또는 높이 기준 미확인')
        elif record['heightDelta'] is None:
            record.update(status='unknown', reason='연속 평면 확인 · 상단과 지지면의 높이 대조 자료 부족')
        elif any(abs(delta) > STEP_REVIEW + EPS for delta in deltas):
            record.update(status='review', reason='모델 보도 상단과 같은 위치 지지면의 높이 차 검토')
        else:
            record.update(status='candidate', reason='연속 띠와 모델 높이 표본 확인 · 현장 보행 조건 미확인')
        return record

    def _check_obstacles(self, route):
        results = {}
        for index in self.obstacles.query(route, predicate='intersects'):
            obstacle = self.obstacle_rows[index]
            if obstacle['support'] not in (None, GROUND):
                continue
            overlap = route.intersection(self.obstacles.geometries[index])
            if overlap.area <= EPS:
                continue
            point = overlap.representative_point()
            xy = (point.x, point.y)
            base = _z(self.terrain.heights([xy])[0])
            bottom, top = obstacle['low'], obstacle['high']
            if obstacle['kind'] in ('수계', '지하차도 개구'):
                status = 'overlap'
            elif base is not None and bottom is not None and top is not None:
                if top < base - .03 or bottom > base + 2.2:
                    continue
                status = 'overlap'
            else:
                status = 'unknown'
            row = dict(id=obstacle['id'], kind=obstacle['kind'], status=status, x=point.x, y=point.y,
                       reason='모델 통과 띠와 중첩' if status == 'overlap' else '평면 중첩 · 장애물 높이 확인 불가')
            results.setdefault((obstacle['kind'], obstacle['id']), row)
        return [results[key] for key in sorted(results)]

    def measure(self, ident, bars, *, prior=None):
        pose = _pose(bars)
        if pose is None:
            legacy_ends = {_mapping(e).get('side'): _coord((_mapping(e).get('x'), _mapping(e).get('y')))
                           for e in _items(_mapping(prior).get('ends'))}
            ends = [legacy_ends.get(side) for side in ('A', 'B')]
            if None not in ends:
                points = np.asarray(ends, dtype=float)
                axis = points[1] - points[0]
                length = np.linalg.norm(axis)
                if math.isfinite(length) and length >= 1.:
                    pose = points, axis / length
        center = (None, None)
        frames = (None, None)
        if pose is not None:
            points, axis = pose
            center = tuple(map(float, points.mean(axis=0)))
            frames = EndFrame(points[0], -axis), EndFrame(points[1], axis)
        prior = _mapping(prior)
        center = _coord((prior.get('x'), prior.get('y'))) or center
        ends = [self._end(side, frame) for side, frame in zip(('A', 'B'), frames)]
        statuses = {end['status'] for end in ends}
        status = 'review' if 'review' in statuses else 'unknown' if 'unknown' in statuses else 'candidate'
        old_level = prior.get('level')
        phase = ('prior-review' if old_level in (0, 1, 2) else
                 'additional-review' if old_level == 3 and status == 'review' else
                 'prior-candidate' if old_level == 3 else 'unknown')
        reference = _mapping(_mapping(self.street.get('references')).get(ident))
        return dict(id=str(ident), x=center[0], y=center[1], oldLevel=old_level, status=status, phase=phase,
                    reason=' · '.join(f'{end["side"]} {end["reason"]}' for end in ends), candidate=None,
                    manualCorrection='edit' in reference, ends=ends)

    def island_links(self, rows):
        by_component = defaultdict(list)
        for row in rows:
            for end in row['ends']:
                if end['component'] and end['landing']:
                    by_component[end['component']].append((row['id'], end))
        result = []
        for ident, ends in by_component.items():
            component = self.components.geometries[self.component_index[ident]]
            a, b, c, d = component.bounds
            if component.area > ISLAND_MAX_AREA or math.hypot(c - a, d - b) > ISLAND_MAX_SPAN:
                continue
            explicit = bool(self.island_evidence.query(component, predicate='dwithin', distance=.45).size)
            if len({key for key, _ in ends}) < 2:
                if explicit:
                    for _, end in ends:
                        end['islandLinks'].append(dict(status='unknown', reason='생성 기록 교통섬 후보의 다음 횡단 미확인'))
                continue
            for (left, a_end), (right, b_end) in itertools.combinations(ends, 2):
                if left == right:
                    continue
                paths = LineString([a_end['landing'], b_end['landing']])
                band = paths.buffer(BAND / 2, cap_style='flat')
                edge_ok = paths.length > EPS and component.buffer(EPS).covers(band)
                blockers = self._check_obstacles(band) if edge_ok else []
                profile = [paths.interpolate(f, normalized=True).coords[0] for f in np.linspace(0., 1., 7)]
                top = [_z(v) for v in self.walk[GROUND].heights(profile)]
                consistent = None not in top and max(top) - min(top) <= STEP_REVIEW
                reasons = [reason for applies, reason in (
                    (len(ends) != 2, f'같은 성분의 접점 {len(ends)}개 · 다음 횡단 선택 근거 부족'),
                    (not edge_ok, '직선 연결 띠의 연속 폭 부족'),
                    (not consistent, '직선 연결의 높이 표본 부족 또는 차이'),
                    (bool(blockers), '직선 연결 띠의 모델 장애물'),
                    (any(end['status'] != 'candidate' for end in (a_end, b_end)), '접점 자체 보행 검토 필요'),
                ) if applies]
                status = 'unknown' if reasons else 'candidate'
                reason = ' · '.join(reasons) if reasons else '같은 고립 보도 성분의 두 접점 · 현장 통과 미확인'
                link = dict(fromId=left, fromSide=a_end['side'], toId=right, toSide=b_end['side'], component=ident,
                            distance=_round(paths.length), status=status, reason=reason, obstacles=blockers,
                            componentArea=_round(component.area), componentEnds=len(ends),
                            straightBand=edge_ok, heightContinuity=consistent,
                            islandEvidence='폐합 경계 생성 기록' if explicit else '작은 고립 보도 성분의 양쪽 횡단 접점')
                result.append(link)
                a_end['islandLinks'].append(link)
                b_end['islandLinks'].append(link)
        for row in rows:
            if row['status'] == 'candidate' and any(link['status'] == 'unknown' for end in row['ends'] for link in end['islandLinks']):
                row.update(status='unknown', reason=row['reason'] + ' · 교통섬 경유 불명확')
        return result


def analyze(model, crossings, *, reviewer=None):
    """Inspect all saved crossing ends without changing any generation data."""
    reviewer = Reviewer(model) if reviewer is None else reviewer
    original = _items(_mapping(crossings).get('rows'))
    bars = _mapping(reviewer.street.get('bars_xy'))
    rows = [reviewer.measure(row['id'], bars.get(row['id']), prior=row)
            for row in original if isinstance(row, dict) and 'id' in row]
    seen = {row['id'] for row in rows}
    if reviewer.cross_enabled:
        rows.extend(reviewer.measure(ident, groups) for ident, groups in bars.items() if ident not in seen)
    links = reviewer.island_links(rows)
    old = Counter(row['oldLevel'] for row in rows)
    counts = Counter(row['status'] for row in rows)
    phases = Counter(row['phase'] for row in rows)
    linked_ends = {(link[key + 'Id'], link[key + 'Side']) for link in links for key in ('from', 'to')}
    warnings = []
    if not reviewer.walk_enabled:
        warnings.append('보도 생성 꺼짐 · 미생성은 보도 없음과 구분합니다.')
    elif not reviewer.components.geometries.size:
        warnings.append('보도 윗면 자료 부족 · 평면 폭과 높이 확인 불가.')
    if not rows:
        warnings.append('횡단보도 생성 꺼짐' if not reviewer.cross_enabled else '생성된 횡단보도 양끝 자료 없음')
    return dict(rows=rows, links=links, totals=dict(crossings=len(rows), ends=2*len(rows),
                priorReview=sum(old[level] for level in (0, 1, 2)), priorCandidate=old[3],
                additionalReview=phases['additional-review'],
                additionalUnknown=sum(row['oldLevel'] == 3 and row['status'] == 'unknown' for row in rows),
                islandComponents=len({link['component'] for link in links}), islandEnds=len(linked_ends),
                islandPairs=len(links), islandCandidatePairs=sum(link['status'] == 'candidate' for link in links),
                review=counts['review'],
                candidate=counts['candidate'], unknown=counts['unknown'], components=len(reviewer.component_rows)),
                warnings=warnings, criteria=dict(CRITERIA))

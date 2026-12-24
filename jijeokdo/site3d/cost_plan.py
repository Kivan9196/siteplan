"""Separate SketchUp cost plan. The generation model and review geometry stay read-only."""

import math
from collections import Counter, defaultdict

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon

from .elements import LINE_KEYS


PROTECTED_DISTANCE = 150.
TILE = 200.
TARGET = 15
CHUNK = 20_000
COPLANAR_M = 5.e-6
CURB_COLLINEAR_M = 1.e-8
FURNITURE = {'lights': (22, 8), 'street_trees': (24, 12), 'park_trees': (24, 12)}
FEATURE_SCOPE = '예상 배치 전개 면 · 저장·재열기 면, 파일 크기 및 장면 조작은 별도 계측'


def _dict(value):
    return value if isinstance(value, dict) else {}


def _seq(value):
    return value if isinstance(value, (list, tuple)) else ()


def _point(value, dimensions=2):
    row = _seq(value)[:dimensions]
    try:
        if len(row) == dimensions and all(type(v) in (float, int) and math.isfinite(v) for v in row):
            return tuple(float(v) for v in row)
    except OverflowError:
        pass
    return None


def _polygon(raw):
    ring = [_point(row) for row in _seq(raw)]
    if len(ring) < 3 or None in ring:
        return None
    shape = Polygon(ring)
    return shape if shape.is_valid and shape.area > 0 else None


def _site(model):
    rings = [_polygon(row) for row in _seq(model.get('site'))]
    if not rings or None in rings:
        return None
    parents = [min((j for j, shell in enumerate(rings) if shell.area > inner.area and shell.covers(inner)),
                   key=lambda j: rings[j].area, default=None) for inner in rings]
    depths = []
    for parent in parents:
        depth = 0
        while parent is not None:
            depth += 1
            parent = parents[parent]
        depths.append(depth)
    parts = [Polygon(ring.exterior, [rings[j].exterior for j, parent in enumerate(parents) if parent == i])
             for i, ring in enumerate(rings) if depths[i] % 2 == 0]
    if not all(part.is_valid for part in parts):
        return None
    site = sh.union_all(parts)
    declared = model.get('siteArea')
    if site.is_empty or (type(declared) in (int, float) and abs(site.area - declared) > .05):
        return None
    return site


def _line(raw):
    coords = [_point(row) for row in _seq(raw)]
    return LineString(coords) if len(coords) >= 2 and None not in coords else None


class Protection:
    def __init__(self, model, site):
        self.site = site
        self.detail = _dict(model.get('detail'))
        self.street = _dict(model.get('streets'))
        shapes, labels = [], []
        self.unknown = False

        def add(shape, label, margin):
            if shape is not None and not shape.is_empty:
                shapes.append(shape.buffer(margin, quad_segs=2))
                labels.append(label)

        crossings = _dict(self.street.get('bars_xy'))
        for bars in crossings.values():
            polygons = [_polygon(ring) for ring in _seq(bars)]
            if polygons and None not in polygons:
                add(sh.union_all(polygons).convex_hull, '횡단보도·양끝 접속', 8.)
            else:
                self.unknown = True
        origin = _point(model.get('origin'))
        for ident, reference in _dict(self.street.get('references')).items():
            reference = _dict(reference)
            if 'edit' not in reference:
                continue
            edit = _dict(reference['edit'])
            raw = [_polygon(ring) for ring in _seq(reference.get('rings'))]
            raw = [polygon for polygon in raw if polygon is not None]
            for polygon in raw:
                add(polygon, '사용자 보정·잠금', 8.)
            ends = _seq(edit.get('ends'))
            if len(ends) == 4 and origin is not None:
                a, b = _point(ends[:2]), _point(ends[2:])
                if a is not None and b is not None and a != b:
                    add(LineString([(p[0]-origin[0], p[1]-origin[1]) for p in (a, b)]), '사용자 보정·잠금', 8.)
            if not raw and not crossings.get(ident):
                self.unknown = True
        for edge in _seq(self.street.get('edge_audit')):
            edge = _seq(edge)
            point = _point(edge)
            if len(edge) >= 4 and '교통섬' in str(edge[-1]) and origin and point:
                add(Point(point[0]-origin[0], point[1]-origin[1]), '교통섬·연결부', 12.)
        for entry in _seq(model.get('underpasses')):
            add(_polygon(_dict(entry).get('rim')), '지하차도·접속부', 8.)
        for row in _seq(_dict(model.get('hydro')).get('surfaces')):
            row = _dict(row)
            for shore in _seq(row.get('shore')):
                add(_line(shore), '물가·호안', 5.)
        for face in _seq(self.detail.get('decks')):
            add(_polygon(face), '입체 지지면·교량', 5.)
        if site is not None:
            # Preserve the whole surveyed road reach that actually touches the site.
            for raw in _seq(_dict(self.detail.get('lines')).get('차도')):
                road = _polygon(raw)
                if road is not None and road.distance(site) <= 2.:
                    add(road, '대지 접도·진입', 10.)
        self.tree = sh.STRtree(shapes)
        self.labels = labels

    def reason(self, geometry, margin=0.):
        if self.site is None or self.unknown:
            return '대지 경계 또는 수동 보정 위치 미확인'
        if geometry.distance(self.site) <= PROTECTED_DISTANCE + margin:
            return '대지 150m 이내'
        hits = self.tree.query(geometry, predicate='dwithin', distance=margin)
        return self.labels[min(hits)] if len(hits) else None


def _tile(x, y):
    return math.floor(x / TILE), math.floor(y / TILE)


def _band(distance):
    if distance is None:
        return '거리 미확인'
    for threshold, label in ((150, '0–150m'), (500, '150–500m'), (1500, '500–1,500m')):
        if distance <= threshold:
            return label
    return '1,500m 초과'


class Ledger:
    def __init__(self, site):
        self.site = site
        self.tiles = defaultdict(Counter)
        self.bands = defaultdict(Counter)
        self.types = defaultdict(Counter)

    def record(self, kind, xy, before=1, saved=0, protected=0, distance=None):
        if distance is None and self.site is not None and xy is not None:
            distance = Point(xy).distance(self.site)
        key = _tile(*xy) if xy is not None else None
        for row in (self.tiles[key], self.bands[_band(distance)], self.types[kind]):
            row.update(beforeFaces=before, afterFaces=before-saved, savedFaces=saved, protectedFaces=protected)

    def report(self):
        by_type = {kind: dict(values) for kind, values in sorted(self.types.items())}
        total = sum((Counter(o) for o in by_type.values()), Counter())
        before, after, saved = (total[key] for key in ('beforeFaces', 'afterFaces', 'savedFaces'))
        estimate = 100 * saved / before if before else 0
        tiles = []
        for tile, costs in sorted(self.tiles.items(), key=lambda entry: (entry[0] is None, entry[0] or (0, 0))):
            x, y = ((value+.5) * TILE for value in tile) if tile is not None else (None, None)
            budget = max(costs['protectedFaces'], math.ceil(costs['beforeFaces'] * (1 - TARGET/100)))
            tiles.append(dict(id=f'{tile[0]},{tile[1]}' if tile is not None else '위치 미확인', x=x, y=y,
                              **costs, budgetFaces=budget, overBudget=costs['afterFaces'] > budget))
        bands = [dict(label=label, **self.bands[label]) for label in
                 ('0–150m','150–500m','500–1,500m','1,500m 초과','거리 미확인') if label in self.bands]
        summary = dict(beforeFaces=before, afterFaces=after, savedFaces=saved, reductionPct=round(estimate, 2),
                       targetPct=TARGET, estimated=True, targetReachedEstimated=estimate >= TARGET,
                       protected=total['protectedFaces'], scope=FEATURE_SCOPE, byKind=by_type)
        return summary, tiles, bands


def _centre(polygon):
    vertices = [_point(p) for p in _seq(polygon)]
    if not vertices or None in vertices:
        return None
    return tuple(sum(v) / len(vertices) for v in zip(*vertices))


def _existing(model, ledger, want):
    nodes = _seq(model.get('nodes'))
    for face in _seq(model.get('triangles')):
        if len(_seq(face)) == 3 and all(type(i) is int and 0 <= i < len(nodes) for i in face):
            ledger.record('terrain', _centre([nodes[i] for i in face]), protected=1)
    for key, raw in [('site_extract', _dict(model.get('grading')).get('inside')),
                     ('decks', _dict(model.get('detail')).get('decks') if want('decks') else [])]:
        for face in _seq(raw):
            ledger.record(key, _centre(face), protected=1)
    for ring in _seq(model.get('site')):
        count = max(0, len(_seq(ring)) - 1)
        ledger.record('site_outline', _centre(ring), before=count, protected=count)
    for row in _seq(model.get('buildings')):
        row = _dict(row)
        rings = _seq(row.get('loops'))
        if rings:
            sides = sum(len(_seq(ring)) for ring in rings)
            xy = _centre(rings[0])
            ledger.record('buildings', xy, before=sides+2, protected=sides+2)
            base = row.get('base')
            foot = row.get('foot', base)
            if (want('skirts') and not row.get('target') and type(base) in (int,float) and
                    type(foot) in (int,float) and base-foot >= .18):
                ledger.record('building_skirts', xy, before=sides, protected=sides)
    for row in _seq(model.get('underpasses')):
        for key in ('floor','walls','portal','tunnel','lining'):
            for face in _seq(_dict(row).get(key)):
                ledger.record('underpasses', _centre(face), protected=1)
    for row in _seq(_dict(model.get('hydro')).get('surfaces')):
        row = _dict(row)
        if row.get('surfaceOutput'):
            for part in _seq(row.get('triangles')):
                ledger.record('water', _centre(part), protected=1)
    detail = _dict(model.get('detail'))
    if want('median'):
        for line in _seq(detail.get('median')):
            count = max(0, len(_seq(line)) - 1)
            ledger.record('median', _centre(line), before=count, protected=count)
    furniture = _dict(_dict(model.get('streets')).get('furniture'))
    for face in _seq(furniture.get('bumps')):
        ledger.record('bumps', _centre(face), protected=1)
    for line in _seq(furniture.get('guards')):
        count = max(0, 2 * (len(_seq(line)) - 1) + 1)
        ledger.record('guards', _centre(line), before=count, protected=count)


def _cycles(vertices):
    return [vertices[i:] + vertices[:i] for i in range(len(vertices))]


def _cross(u, v):
    return (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])


def _minus(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _visible_face(ring):
    return (bool(ring) and min(math.dist(a,b) for i,a in enumerate(ring) for b in ring[i+1:]) >= .003
            and math.hypot(*_cross(_minus(ring[1],ring[0]), _minus(ring[2],ring[0]))) >= .05 * .0254**2)


def _quad(a, b):
    edges = [(v, row[(i+1) % len(row)]) for row in (a, b) for i, v in enumerate(row)]
    outer = [(p, q) for p, q in edges if (q, p) not in edges]
    if len(outer) != len(a)+len(b)-2 or len({p for p, _ in outer}) != len(outer):
        return None
    next_vertex = dict(outer)
    q = [outer[0][0]]
    for _ in range(len(outer)-1):
        q.append(next_vertex.get(q[-1]))
    if None in q or len(set(q)) != len(outer) or next_vertex.get(q[-1]) != q[0]:
        return None
    if len(q) == 6:  # Adjacent coplanar curb walls can share a straight top and bottom.
        corners = []
        for i, point in enumerate(q):
            prev, next_point = q[i-1], q[(i+1) % 6]
            chord, part = _minus(next_point, prev), _minus(point, prev)
            length = math.hypot(*chord)
            along = sum(x*y for x,y in zip(chord,part))
            if not (0 < along < length**2 and math.hypot(*_cross(chord,part)) <= CURB_COLLINEAR_M * length):
                corners.append(point)
        q = corners
    if len(q) != 4 or not _visible_face(q):
        return None
    n = _cross(_minus(q[1], q[0]), _minus(q[2], q[0]))
    scale = math.hypot(*n)
    if scale <= 1.e-9:
        return None
    deviation = abs(sum(x*y for x, y in zip(n, _minus(q[3], q[0])))) / scale
    if deviation > COPLANAR_M:
        return None
    axis = max(range(3), key=lambda i: abs(n[i]))
    turns = [_cross(_minus(q[(i+1) % 4], q[i]), _minus(q[(i+2) % 4], q[(i+1) % 4]))[axis]
             for i in range(4)]
    if not (all(v > 1.e-9 for v in turns) or all(v < -1.e-9 for v in turns)):
        return None
    # Same outer ring, planar points and strict convexity prove no coverage change.
    return [list(p) for p in q], deviation


def _mesh_batches(street):
    metadata = street.get('supported_outputs', [])
    supported = _seq(metadata)
    uncertain = not isinstance(metadata, list) or any(not _dict(row).get('role') for row in supported)
    for key in ('walk_rule','walk_hd','walk_edge'):
        locked = key == 'walk_hd' and (uncertain or any(_dict(row).get('role') == key for row in supported))
        yield ['streets', key], _seq(street.get(key)), locked
    for key in ('mark_rule','mark_hd'):
        for color, faces in _dict(street.get(key)).items():
            locked = key == 'mark_hd' and (uncertain or any(_dict(row).get('role') == key and
                                                            _dict(row).get('color') in (None, color) for row in supported))
            yield ['streets', key, color], _seq(faces), locked


def _face_key(face):
    ring = tuple(_point(row, 3) for row in _seq(face))
    return ring if len(ring) in (3, 4) and None not in ring else ()


def _pair_mesh(path, faces, protection, ledger, balanced, locked):
    indexed = list(map(_face_key, faces))
    n = len(faces)
    centers = [_centre(face) for face in indexed]
    visible = [_visible_face(ring) for ring in indexed]
    is_walk = path[1].startswith('walk')
    chunks = []
    size_indices = Counter()
    for i,face in enumerate(faces):
        if is_walk:
            role = 'top' if len(_seq(face)) == 3 else 'curb'
            chunks.append((role, size_indices[role]//CHUNK))
            size_indices[role] += 1
        else:
            chunks.append(('paint', i//CHUNK))
    accepted, removed = [], set()
    protected = set()
    distance = np.full(n, np.nan)
    if protection.site is not None:
        indices = [i for i, center in enumerate(centers) if center is not None]
        if indices:
            distance[indices] = sh.distance(sh.points([centers[i] for i in indices]), protection.site)
    duplicate_counts = Counter(min(_cycles(v)) for v in indexed if v)
    if balanced and not locked and protection.site is not None and not protection.unknown:
        groups = defaultdict(list)
        for i, tri in enumerate(indexed):
            role, _ = chunks[i]
            wall = role == 'curb' and len(tri) == 4 and len({point[:2] for point in tri}) == 2
            if not visible[i] or (len(tri) != 3 and not wall) or duplicate_counts[min(_cycles(tri))] != 1:
                protected.add(i)
            elif distance[i] <= PROTECTED_DISTANCE:
                protected.add(i)
            else:
                tile = _tile(*centers[i])
                for j, point in enumerate(tri):
                    other = tri[(j+1) % len(tri)]
                    groups[(chunks[i], tile, *sorted((point, other)))].append(i)
        occupied = set()
        for ((role, _), tile, *_), indices in groups.items():
            if len(indices) != 2:
                continue
            a, b = indices
            if a in occupied or b in occupied or a in protected or b in protected:
                continue
            merged = _quad(indexed[a], indexed[b])
            if merged is None:
                continue
            quad, deviation = merged
            if any(_tile(*point[:2]) != tile for point in quad):
                continue
            area = Polygon([p[:2] for p in quad]) if role != 'curb' else LineString([p[:2] for p in quad])
            if protection.reason(area) is not None:
                protected.update((a,b))
                continue
            occupied.update((a,b))
            removed.add(b)
            x, y = _centre(quad)
            accepted.append(dict(path=path, indices=[a,b], polygons=[quad], x=x, y=y,
                                 beforeFaces=2, afterFaces=1, areaM2=round(area.area,6), surfaceKind=role,
                                 planeResidualM=deviation))
    same = set()
    for i, ring in enumerate(indexed):
        if not visible[i]:
            continue
        key = chunks[i], min(_cycles(ring))
        if key in same and not locked:
            continue
        same.add(key)
        d = distance[i]
        ledger.record(path[1], centers[i], saved=int(i in removed),
                      protected=int(locked or i in protected or not math.isfinite(d) or d <= PROTECTED_DISTANCE),
                      distance=float(d) if math.isfinite(d) else None)
    return accepted


def plan(data, mode='balanced', *, closed=False):
    """Return a serializable, index-based SketchUp plan for one saved generation."""
    if mode not in ('balanced', 'full'):
        raise ValueError('성능 모드는 balanced 또는 full이어야 합니다.')
    if not isinstance(data, dict):
        raise ValueError('대지 모델 데이터 형식을 확인하세요.')
    site = _site(data)
    protection = Protection(data, site)
    from . import forest
    foliage = forest.plan(data,protection)
    ledger = Ledger(site)
    elements = data.get('elements')
    want = lambda key: not isinstance(elements, list) or key in elements
    _existing(data, ledger, want)
    street = protection.street
    furniture = _dict(street.get('furniture'))
    sources = dict(lights=furniture.get('lights'), street_trees=furniture.get('trees'), park_trees=protection.detail.get('trees'))
    repetitions, placements, reasons = {kind: [] for kind in FURNITURE}, [], Counter()
    for kind,(standard, light) in FURNITURE.items():
        if not want(kind):
            continue
        for i, row in enumerate(_seq(sources[kind])):
            xy = _point(row)
            point = Point(xy) if xy is not None else None
            distance = point.distance(site) if point is not None and site is not None else None
            margin = 2.6 if kind == 'park_trees' else 2.
            reason = '배치 좌표 미확인' if point is None else protection.reason(point, margin)
            before = standard
            if foliage is not None and kind in foliage['trees']:
                record = foliage['trees'][kind][i]
                definition = foliage['definitions'][record['key']]
                before = len(definition['faces']) + definition['trunk'][2] + 2
                if record['tier'] != 'far':
                    reason = reason or record['protected'] or '도시 상세 수목 350m 이내'
            change = mode == 'balanced' and reason is None
            if change:
                repetitions[kind].append(i)
            else:
                reason = reason or '원본 상세 모드'
                reasons[reason] += 1
            after = light if change else before
            ledger.record(kind, xy, before, before-after, before if reason is not None else 0, distance)
            placements.append(dict(id=f'{kind}:{i}', kind=kind, x=xy[0] if xy else None, y=xy[1] if xy else None,
                                   distance=round(distance,3) if distance is not None else None,
                                   status='lightweight' if change else 'protected', reason=reason or '원거리 반복 정의',
                                   beforeFaces=before, afterFaces=after))
    merges = []
    for path, faces, locked in _mesh_batches(street):
        if path[1].startswith('walk') and not want('walk'):
            continue
        if path[1].startswith('mark'):
            if path[1] == 'mark_rule':
                options = {'yellow': ('centre',), 'white': ('lane_lines', 'edge')}.get(path[2], ())
            else:
                options = (*LINE_KEYS, 'crosswalk') if path[2] == 'white' else LINE_KEYS
            if path[2] not in ('yellow','white','blue') or not any(map(want, options)):
                continue
        merges.extend(_pair_mesh(path, faces, protection, ledger, mode=='balanced' and not closed, locked))
    summary, tiles, bands = ledger.report()
    summary.update(repeatedPlacements=sum(map(len, repetitions.values())), mergedPairs=len(merges),
                   curbMergedPairs=sum(row['surfaceKind']=='curb' for row in merges), protectionReasons=dict(reasons),
                   maxPlaneResidualM=max((row['planeResidualM'] for row in merges), default=0))
    warnings = []
    if closed:
        warnings.append('입체 보도와 노면표시의 닫힌 단면을 유지합니다. 면 병합은 생략하며 추정에는 추가 측면과 밑면이 빠집니다.')
    if site is None or protection.unknown:
        warnings.append('대지 윤곽 또는 수동 보정 범위 확인 불가 · 경량 표시 보류')
    if mode == 'balanced' and not summary['targetReachedEstimated']:
        warnings.append('예상 전개 면 감소율이 15% 목표 미만입니다. 현재 보호 조건을 유지합니다.')
    return dict(version=1, mode=mode, repetitions=repetitions, merges=merges, summary=summary, tiles=tiles,
                tileSize=TILE, distanceBands=bands, placements=placements, warnings=warnings,
                checks=dict(closedBodies=closed, siteProtectionMeters=PROTECTED_DISTANCE, coplanarMeters=COPLANAR_M,
                            wholeTileOnly=True, originalEditingBatch=True, supportedBucketsPreserved=True))

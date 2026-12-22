"""Conservative survey joins. Heights are never inferred from a lamp coordinate.

OA-22205 is a partial inventory. A point on a clear ground sidewalk can
replace a nearby rule placement or fill a gap without removing distant lamps. A surveyed base
requires a building identifier plus an independent XY and vertical check.
"""
import csv
import io
import math
import re
from collections import Counter
from pathlib import Path

from pyproj import Transformer
from shapely import STRtree, union_all
from shapely.ops import nearest_points
from shapely.geometry import Point, Polygon, LineString

from .pedestrian import TriangleIndex, _terrain, _walk_groups
from .streets import PAINT_RADIUS, TREE_CLEAR, LIGHT_STEP, LIGHT_H_HD

SEOUL = '서울특별시 가로등 위치 정보 OA-22205'
FIELDS = ('type', 'id', 'x', 'y', 'crs', 'source', 'base_el_m', 'datum')
PUBLIC_FIELDS = ('관리번호', '위도', '경도')
SLOT_RADIUS = LIGHT_STEP / 2  # nearby estimates are not surveyed lamp identities
MAX_EL_DELTA = 1.0
STRUCTURE = re.compile('지하|고가|터널|교량|대교|육교|램프|[가-힣]교(?=[0-9_ -]|$)|IC|JC', re.I)


def _read(path):
    with Path(path).open('rb') as f:
        raw = f.read(16_000_001)
    if len(raw) > 16_000_000:
        raise ValueError('측량 CSV가 16 MB를 초과합니다.')
    try:
        data = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        data = raw.decode('cp949')
    reader = csv.reader(io.StringIO(data, newline=''), strict=True)
    header = tuple(x.strip() for x in next(reader, ()))
    seoul = sorted(header) == sorted(PUBLIC_FIELDS)
    if not seoul and sorted(header) != sorted(FIELDS):
        raise ValueError('서울시 가로등 원본 또는 실측점 CSV 열을 확인하세요.')
    rows = []
    for values in reader:
        if not any(v.strip() for v in values):
            continue
        if len(values) != len(header) or len(rows) >= 200_000:
            raise ValueError('측량 CSV의 열 수 또는 행 수를 확인하세요.')
        r = dict(zip(header, (v.strip() for v in values)))
        if seoul:
            r = dict(type='light', id=r['관리번호'], x=r['경도'], y=r['위도'],
                     crs='EPSG:4326', source=SEOUL, base_el_m='', datum='')
        rows.append(r)
    return seoul, rows


def _xy(r, transformer):
    x, y = float(r['x']), float(r['y'])
    if r['crs'] == 'EPSG:4326' and 124 <= x <= 132 and 32 <= y <= 39:
        x, y = transformer.transform(x, y)
    elif r['crs'] != 'EPSG:5186':
        raise ValueError
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError
    return x, y


def _single_z(index, xy):
    if index:
        z = index.heights([xy])[0]
        if z and max(z) - min(z) <= .005:
            return sum(z) / len(z)
    return None


def _mask(model):
    """Build local XY exclusion zones. Include lowered crossings and elevated decks."""
    streets = model['streets']
    detail = model.get('detail', {})
    obstructions = []

    def add(ring, gap):
        if len(ring) >= 3:
            geom = Polygon([p[:2] for p in ring])
            if not geom.is_valid:
                geom = geom.convex_hull
            obstructions.append(geom.buffer(gap))

    for group in (model.get('site', []), detail.get('median', [])):
        for ring in group:
            add(ring, .25)
    # detail.water contains summary triples, not rings.
    for group in (model.get('linework', {}).get('water', []), detail.get('decks', [])):
        for ring in group:
            add(ring, 2.)
    for approach in streets.get('approaches', []):
        if approach[-1] == '접속 후보':
            xy = (approach[2] - model['origin'][0], approach[3] - model['origin'][1])
            obstructions.append(Point(xy).buffer(3.25))
    for b in model.get('buildings', []):
        add(b['loops'][0], .2)
    for ramp in model.get('underpasses', []):
        add(ramp['rim'], 2.)
    for item in model.get('hydro', {}).get('surfaces', []):
        if item.get('loops'):
            add(item['loops'][0], 2.)
        else:
            for ring in item.get('triangles', []):
                add(ring, 2.)
    for ref in streets.get('references', {}).values():
        for ring in ref.get('rings', []):
            add(ring, 2.65)
    for bars in streets.get('bars_xy', {}).values():
        for ring in bars:
            add(ring, 2.65)
    for guard in streets['furniture'].get('guards', []):
        if len(guard) >= 2:
            obstructions.append(LineString([p[:2] for p in guard]).buffer(.25))
    return STRtree(obstructions)


def _lamps(model, candidates, held):
    if not candidates:
        return []
    streets = model.get('streets', {})
    furn = streets.get('furniture', {})
    lights = furn.get('lights', [])
    enabled = model.get('elements', ('walk','lights') if lights else ())
    if (not {'walk','lights'}.issubset(enabled) or 'lights' not in furn or
            streets.get('registered_lights')):
        held['가로등 또는 보도 대상 없음·이미 적용'] += len(candidates)
        return []
    groups = _walk_groups(streets)
    walk = groups.pop('ground', None)
    if walk is None:
        held['지상 보도 없음'] += len(candidates)
        return []
    blocked = _mask(model)
    existing = STRtree([Point(p[:2]) for p in lights])
    proposed = STRtree([Point(xy) for _,xy in candidates])
    trees = STRtree([Point(p[:2]) for p in [*furn.get('trees', []), *model.get('detail', {}).get('trees', [])]])
    changes = []
    next_index = len(lights)
    for r, xy in candidates:
        q = Point(xy)
        if (len(trees.query(q, predicate='dwithin', distance=TREE_CLEAR)) or
                len(blocked.query(q, predicate='intersects')) or
                any(len(g.tree.query(q, predicate='dwithin', distance=2.)) for g in groups.values())):
            held['시설물·건물·횡단·입체 구간 충돌'] += 1
            continue
        z = _single_z(walk, xy)
        if z is None:
            held['지상 보도 높이 불일치'] += 1
            continue
        ids = existing.query(q, predicate='dwithin', distance=SLOT_RADIUS)
        if len(ids) > 1 or len(proposed.query(q, predicate='dwithin', distance=LIGHT_STEP/3)) != 1:
            held['인접 가로등 중복·간격 부족'] += 1
            continue
        i = int(ids[0]) if len(ids) else next_index
        original = lights[i] if len(ids) else None
        old = existing.geometries[i] if len(ids) else q
        if original is not None:
            if len(proposed.query(old, predicate='dwithin', distance=SLOT_RADIUS)) != 1:
                held['인접 가로등 중복·간격 부족'] += 1
                continue
            oz = _single_z(walk, original[:2])
            if oz is None or abs(oz-original[2]) > .05:
                held['지상 보도 높이 불일치'] += 1
                continue
        path = LineString([old,q]) if not q.equals(old) else q
        footprint = path.buffer(.1)
        faces = walk.tree.geometries[walk.tree.query(footprint)]
        if (not union_all(faces).buffer(.001).covers(footprint) or
                len(blocked.query(footprint, predicate='intersects'))):
            held['같은 보도 확인 불가'] += 1
            continue
        if original is None:
            # A new pole has XY only. Estimate the arm toward the nearest walk
            # edge. Query beyond its reach so a clipped search cannot invent one.
            nearby = walk.tree.query(q, predicate='dwithin', distance=3.)
            edge = nearest_points(q, union_all(walk.tree.geometries[nearby]).boundary)[1]
            d = q.distance(edge)
            if not .09 < d <= 2.:
                held['보도 가장자리 확인 불가'] += 1
                continue
            angle = round(math.degrees(math.atan2(edge.y-q.y, edge.x-q.x)), 1)
            height = LIGHT_H_HD
        else:
            angle, height = original[3:]
        a = math.radians(angle)
        arm = LineString([xy, (q.x+2*math.cos(a), q.y+2*math.sin(a))]).buffer(.1)
        if len(blocked.query(arm, predicate='intersects')):
            held['가로등 팔 간섭'] += 1
            continue
        changes.append(dict(type='light', index=i, id=r['id'], source=r['source'],
                            xy5186=r['xy5186'], before=original, after=[*xy, z, angle, height]))
        if original is None:
            next_index += 1
    return changes


def _bases(model, candidates, held):
    if not candidates:
        return []
    if model.get('flat') or model.get('regional') or not model.get('source') or not model['origin'][2]:
        held['표고 기준 미확인·광역·평지'] += len(candidates)
        return []
    buildings = model.get('buildings', [])
    by_id = {}
    for index,b in enumerate(buildings):
        by_id.setdefault(b['id'], []).append(index)
    details = {d['index'] for d in (model.get('glbBuildings') or {}).get('items', [])}
    ground = TriangleIndex(_terrain(model))
    changes = []
    for r,xy in candidates:
        matches = by_id.get(r['id'], [])
        if len(matches) != 1:
            held['고유 건물 ID 미확인'] += 1
            continue
        i = matches[0]
        b = buildings[i]
        if (i in details or b.get('baseSource') or b.get('target') or b.get('clipped') or
                b.get('facade_source') not in (None, 'none')):
            held['상세·실측·대지·잘린 건물'] += 1
            continue
        loops = b['loops']
        footprint = Polygon(loops[0],loops[1:])
        if not footprint.is_valid or not footprint.covers(Point(xy)):
            held['건물 위치 불일치'] += 1
            continue
        z = _single_z(ground, xy)
        base = float(r['base_el_m']) - model['origin'][2]
        if (z is None or abs(z-base) > MAX_EL_DELTA or abs(b['base']-base) > MAX_EL_DELTA or
                base < b['foot']):
            held['현지 지형·기단 표고 불일치'] += 1
            continue
        changes.append(dict(type='building_base', index=i, id=r['id'], source=r['source'],
                            xy5186=r['xy5186'], before=b['base'], after=base,
                            base_el_m=float(r['base_el_m']), datum='MODEL_EL'))
    return changes


def apply(model, path):
    """Update only prevalidated targets. All checks precede mutation."""
    held = Counter()
    try:
        seoul, rows = _read(path)
        source = SEOUL if seoul else '사용자 실측 CSV'
        x0,y0,z0 = model['origin']
        if not all(math.isfinite(v) for v in (x0,y0,z0)):
            raise ValueError
        radius = model.get('radius')
        bounds = None
        if not radius:
            xs, ys = zip(*(p[:2] for p in model.get('nodes', [])))
            bounds = min(xs), min(ys), max(xs), max(ys)
        elif not math.isfinite(radius) or radius < 0:
            raise ValueError
        transformer = Transformer.from_crs('EPSG:4326', 'EPSG:5186', always_xy=True)
        counts = Counter((r['type'],r['id']) for r in rows)
        lamps, bases = [], []
        outside = 0
        for r in rows:
            try:
                x,y = _xy(r, transformer)
                if r['type'] == 'building_base':
                    if r['datum'] != 'MODEL_EL' or not math.isfinite(float(r['base_el_m'])):
                        raise ValueError
                elif r['type'] != 'light' or r['datum'] or r['base_el_m']:
                    raise ValueError
                if not all(v and len(v)<=160 and v.isprintable() for v in (r['id'],r['source'])):
                    raise ValueError
            except ValueError:
                held['좌표·구분·출처·수직 기준 오류'] += 1
                continue
            xy = (x-x0, y-y0)
            distance = math.hypot(*xy)
            if ((radius and distance > radius) or (r['type'] == 'light' and distance > PAINT_RADIUS)
                    or (bounds and not (bounds[0] <= xy[0] <= bounds[2] and bounds[1] <= xy[1] <= bounds[3]))):
                outside += 1
                continue
            if counts[r['type'],r['id']] != 1:
                held['중복 ID'] += 1
                continue
            if r['type'] == 'light' and STRUCTURE.search(r['id']):
                held['지하차도·고가·교량 등 입체 구간'] += 1
                continue
            r['xy5186'] = [x,y]
            (lamps if r['type']=='light' else bases).append((r,xy))
        if not rows:
            held['빈 자료'] += 1
        light_changes = _lamps(model, lamps, held)
        base_changes = _bases(model, bases, held)
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, OverflowError):
        return dict(status='held', source='측량 CSV', applied=0, held={'파일 또는 모델 형식 오류':1},
                    lights_applied=0, lights_added=0, lights_replaced=0, bases_applied=0, records=[])
    added = sum(r['before'] is None for r in light_changes)
    if light_changes:
        streets = model['streets']
        streets['registered_lights'] = [{k:r[k] for k in ('index','id','source')} for r in light_changes]
        lights = streets['furniture']['lights']
        for row in light_changes:
            if row['before'] is None:
                lights.append(row['after'])
            else:
                lights[row['index']] = row['after']
        if added or 'stats' in streets:
            streets.setdefault('stats', {})['lights'] = len(lights)
    for row in base_changes:
        model['buildings'][row['index']].update(base=row['after'],baseSource=row['source'])
    records = light_changes + base_changes
    return dict(status='applied' if records else 'held', source=source, applied=len(records),
                held=dict(held), outside=outside, rows=len(rows), lights_applied=len(light_changes),
                lights_added=added, lights_replaced=len(light_changes)-added,
                light_assumptions='등록 XY만 사용. 지면 높이는 보도 모델, 등주 높이와 방향은 추정.',
                bases_applied=len(base_changes), records=records)

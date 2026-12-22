"""Attach dated survey dimensions to unambiguous, already registered street trees."""
from collections import Counter
import csv
from datetime import date
import math
from pathlib import Path

from pyproj import Transformer
from shapely import Point, STRtree


COLUMNS = ('id', 'x', 'y', 'crs', 'species', 'height_m', 'crown_m', 'observed_at', 'source')
MATCH_M = 1.
CLEAR_M = 2.


def apply(model, path):
    street = model['streets']
    trees = street.get('registered_trees') or []
    report = dict(status='held', source='가로수 치수 CSV', applied=0, candidates=0, held={}, records=[])
    if not trees:
        return dict(report, reason='먼저 위치·수종 등록점 필요')
    if Path(path).stat().st_size > 64 * 1024 * 1024:
        raise ValueError
    origin = model['origin']
    targets = STRtree([Point(t['xyz'][:2]) for t in trees])
    to_local = Transformer.from_crs(4326, 5186, always_xy=True)
    held = Counter()
    rows, counts = [], Counter()
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, strict=True)
        if sorted(reader.fieldnames or []) != sorted(COLUMNS):
            return dict(report, reason='UTF-8 측정 CSV 열 확인')
        for i, row in enumerate(reader):
            if i >= 300000 or None in row or None in row.values():
                raise ValueError
            row = {k: v.strip() for k,v in row.items()}
            if not any(row[k] for k in ('height_m','crown_m','observed_at','source')):
                continue
            counts[row['id']] += 1
            try:
                x,y = float(row['x']),float(row['y'])
                if row['crs'] == 'EPSG:4326' and 124 <= x <= 133 and 32 <= y <= 39:
                    x,y = to_local.transform(x,y)
                elif row['crs'] != 'EPSG:5186':
                    raise ValueError
                if not all(math.isfinite(v) and abs(v) < 1e7 for v in (x,y)):
                    raise ValueError
            except ValueError:
                held['좌표·좌표계 오류'] += 1
                continue
            p = Point(x-origin[0],y-origin[1])
            near = targets.query(p, predicate='dwithin', distance=CLEAR_M)
            if len(near):
                rows.append((p,near,row))
    report['candidates'] = len(rows)
    samples = STRtree([p for p,_,_ in rows])
    updated = [dict(t) for t in trees]
    for p,near,row in rows:
        if len(near) != 1 or counts[row['id']] != 1:
            held['등록점 또는 측정 ID 중복'] += 1
            continue
        i = int(near[0])
        point = targets.geometries[i]
        t = updated[i]
        if (point.distance(p) > MATCH_M or t['species'] != row['species']
                or len(samples.query(point, predicate='dwithin', distance=CLEAR_M)) != 1):
            held['수종·거리 또는 일대일 대응 불일치'] += 1
            continue
        if t.get('sizeSource') or street['furniture']['trees'][i] != t['xyz']:
            held['기존 치수 또는 배치 불일치'] += 1
            continue
        try:
            stamp = date.fromisoformat(row['observed_at'])
            h,c = float(row['height_m']), float(row['crown_m'])
            if (not (1 <= h <= 50 and .5 <= c <= 30) or stamp > date.today()
                    or stamp.isoformat() != row['observed_at']
                    or any(not v or len(v) > 160 or not v.isprintable() for v in (row['id'],row['source']))):
                raise ValueError
        except ValueError:
            held['측정일·출처·치수 확인'] += 1
            continue
        meta = dict(heightM=h, crownM=c, sizeSource=row['source'], sizeId=row['id'],
                    sizeDate=stamp.isoformat(), sizeDistanceM=round(point.distance(p),4))
        t.update(meta)
        report['records'].append(dict(index=i, sheet=t['sheet'], row=t['row'], **meta))
    if report['records']:
        street['registered_trees'] = updated
        report.update(status='applied',applied=len(report['records']))
    report['held'] = dict(held)
    if not rows:
        report['reason'] = '등록점 2m 이내 측정값 없음'
    return report

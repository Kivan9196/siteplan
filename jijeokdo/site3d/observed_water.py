"""Conservative, opt-in, single-epoch river stage observations.

MODEL_EL is an explicit user assertion of the terrain's vertical datum.
A station datum is never inferred from EPSG:5186 (horizontal CRS).
"""
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import math
from pathlib import Path

import numpy as np
from pyproj import Transformer
from shapely import get_coordinates, segmentize
from shapely.geometry import Point

COLUMNS = ('water_id', 'station_id', 'x', 'y', 'crs', 'observed_at',
           'level_m', 'zero_el_m', 'datum', 'source', 'coverage_m')
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 5000


def _rows(blob):
    try:
        content = blob.decode('utf-8-sig')
    except UnicodeDecodeError:
        content = blob.decode('cp949')
    reader = csv.DictReader(io.StringIO(content, newline=''), strict=True)
    if sorted(reader.fieldnames or ()) != sorted(COLUMNS):
        raise ValueError
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS or None in row or None in row.values():
            raise ValueError
        if any(v.strip() for k,v in row.items() if k != 'water_id'):
            rows.append({k: v.strip() for k, v in row.items()})
    if not rows:
        raise ValueError
    return rows


def _number(value, low, high, reason):
    try:
        scalar = float(value)
    except ValueError:
        raise ValueError(reason) from None
    if not low <= scalar <= high:
        raise ValueError(reason)
    return scalar


def _time(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.utcoffset() is None or stamp > datetime.now(timezone.utc):
            raise ValueError
        return stamp.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('관측 시각·시차 누락 또는 미래 시각') from None


def _validate(row, stamp, face, polygon, site, flat, fn, projection):
    if face.height_el is not None:
        raise ValueError('사용자 승인 표고 우선')
    if flat:
        raise ValueError('평지·광역 표고')
    if face.kind != 'river' or face.status != 'accepted' or not polygon.equals(face.polygon):
        raise ValueError('확정 하천 수면 불일치')
    if polygon.intersects(site):
        raise ValueError('사업대지 중첩')
    if row['datum'] != 'MODEL_EL':
        raise ValueError('수직기준 미확인')
    if any(not v or len(v) > 160 or not v.isprintable() for v in (row['station_id'], row['source'])):
        raise ValueError('관측소·출처 미확인')
    x = _number(row['x'], -1e7, 1e7, '좌표 오류')
    y = _number(row['y'], -1e7, 1e7, '좌표 오류')
    if row['crs'] == 'EPSG:4326':
        if not (124 <= x <= 133 and 32 <= y <= 39):
            raise ValueError('경위도 범위 오류')
        x, y = projection.transform(x, y)
    elif row['crs'] != 'EPSG:5186':
        raise ValueError('좌표계 미확인')
    if not (math.isfinite(x) and math.isfinite(y) and polygon.contains(Point(x, y))):
        raise ValueError('관측점이 해당 수면 내부에 없음')
    radius = _number(row['coverage_m'], 1., 250., '적용 반경 오류')
    distance = float(np.linalg.norm(get_coordinates(polygon) - (x, y), axis=1).max())
    if distance > radius:
        raise ValueError('수면 일부가 관측 적용 반경 밖')
    zero = None
    if row['zero_el_m']:
        zero = _number(row['zero_el_m'], -500., 3000., '영점 표고 오류')
        level = _number(row['level_m'], -100., 100., '수위표 값 오류')
    else:
        level = _number(row['level_m'], -500., 3000., '절대 표고 오류')
    height = level + (zero or 0.)
    # A clipped boundary is not evidence of the bank elevation.
    edges = get_coordinates(segmentize(face.shore, 5.))
    if len(edges) < 6:
        raise ValueError('물가 표본 부족')
    z = np.asarray(fn(edges), dtype=float)
    z = z[np.isfinite(z)]
    if len(z) < max(6, .8 * len(edges)) or np.ptp(np.percentile(z, [25, 75])) > 6.:
        raise ValueError('물가 표고 불확실')
    low = float(np.percentile(z, 5))
    if not low - 5. <= height <= low + .5:
        raise ValueError('물가 표고 대비 수위 차이 과다')
    return dict(waterId=face.id, stationId=row['station_id'], source=row['source'],
                observedAt=stamp.isoformat(), datum=row['datum'], xy5186=[x, y],
                coverageM=radius, maxDistanceM=round(distance, 3), levelM=level,
                zeroElM=zero, heightEl=height, bankP05=round(low, 4))


def resolve(path, water, faces, site, flat, fn):
    """Resolve before anchors, TIN flattening, water clipping and support assignment."""
    report = dict(status='held', candidates=0, applied=0, held={}, records=[], sha256=None)
    try:
        with Path(path).open('rb') as stream:
            blob = stream.read(MAX_BYTES + 1)
        if len(blob) > MAX_BYTES:
            raise ValueError
        report['sha256'] = hashlib.sha256(blob).hexdigest()
        rows = _rows(blob)
    except (OSError, ValueError, csv.Error):
        report['held'] = {'관측 CSV 읽기·형식 오류': 1}
        return {}, report

    report['candidates'] = len(rows)
    face_counts = Counter(f.id for f in faces)
    by_id = {f.id: (f, p) for f, p in zip(faces, water) if face_counts[f.id] == 1}
    ids = Counter(row['water_id'] for row in rows)
    stations = Counter(row['station_id'] for row in rows)
    try:
        snapshots = {_time(row['observed_at']) for row in rows}
    except ValueError as exc:
        report['held'] = {str(exc): len(rows)}
        return {}, report
    if len(snapshots) != 1:
        report['held'] = {'관측 시점 혼재': len(rows)}
        return {}, report
    stamp = snapshots.pop()
    projection = Transformer.from_crs(4326, 5186, always_xy=True)
    accepted, held = {}, Counter()
    for row in rows:
        ident = row['water_id']
        try:
            if ids[ident] != 1 or stations[row['station_id']] != 1:
                raise ValueError('수면 또는 관측소 중복')
            if ident not in by_id:
                raise ValueError('수면 ID 불일치')
            face, polygon = by_id[ident]
            accepted[ident] = _validate(row, stamp, face, polygon, site, flat, fn, projection)
        except ValueError as exc:
            held[str(exc)] += 1
    report.update(applied=len(accepted), held=dict(held), records=list(accepted.values()))
    if accepted:
        report['status'] = 'applied'
    return accepted, report

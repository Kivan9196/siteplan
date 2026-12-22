"""Field heights for the remaining extrusions and inventory light poles."""
from collections import Counter, defaultdict
import csv
from datetime import date
import math
from pathlib import Path

from pyproj import Transformer
from shapely import LineString, Point, Polygon, STRtree

from .survey_points import _xy, _mask

COLUMNS = ('kind','id','x','y','crs','height_m','arm_deg','observed_at','source')


def _parse(path):
    if Path(path).stat().st_size > 16_000_000:
        raise ValueError
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        if sorted(reader.fieldnames or []) != sorted(COLUMNS):
            raise ValueError
        for i, r in enumerate(reader):
            if i >= 100000 or None in r or None in r.values():
                raise ValueError
            r = {k:v.strip() for k,v in r.items()}
            if any(r[k] for k in ('height_m','arm_deg','observed_at','source')):
                yield r


def eligible(b):
    return (b.get('estimated') is True and not b.get('heightSource') and not b.get('clipped')
            and not b.get('target') and b.get('facade_source') in (None, '', 'none'))


def apply(model, path):
    rows = list(_parse(path))
    keys = Counter((r['kind'],r['id']) for r in rows)
    held, records = Counter(), []
    xy = Transformer.from_crs(4326,5186,always_xy=True)
    street = model['streets']
    lights = street['furniture'].get('lights',[])
    inventory = [dict(r) for r in street.get('registered_lights',[])]
    lookup = defaultdict(list)
    polygons = []
    for i,b in enumerate(model['buildings']):
        lookup['building',str(b['id'])].append(i)
        loops = b['loops']
        polygons.append(Polygon(loops[0],loops[1:]))
    buildings = STRtree(polygons)
    for i,item in enumerate(inventory):
        lookup['light',item['id']].append(i)
    detailed = {d['index'] for d in (model.get('glbBuildings') or {}).get('items',[])}
    blocked = None
    for r in rows:
        key = r['kind'], r['id']
        if not r['id'] or keys[key] != 1 or len(lookup[key]) != 1:
            held['식별자 불일치·중복'] += 1
            continue
        i = lookup[key][0]
        try:
            x,y = _xy(r,xy)
            p = Point(x-model['origin'][0],y-model['origin'][1])
            stamp = date.fromisoformat(r['observed_at'])
            h = float(r['height_m'])
            if (not 1. <= h <= 650. or stamp > date.today() or stamp.isoformat() != r['observed_at']
                    or not r['source'] or len(r['source']) > 160 or not r['source'].isprintable()):
                raise ValueError
            angle = float(r['arm_deg']) if r['arm_deg'] else None
        except ValueError:
            held['측정일·좌표·치수·출처 오류'] += 1
            continue
        evidence = dict(kind=key[0], id=key[1], xy5186=[x,y], source=r['source'],
                        observedAt=stamp.isoformat(), afterM=h)
        if key[0] == 'building':
            b = model['buildings'][i]
            if i in detailed or not eligible(b) or angle is not None:
                held['기존 높이·대지·상세·잘린 건물 또는 각도 열 확인'] += 1
                continue
            if (not polygons[i].is_valid or not polygons[i].contains(p)
                    or len(buildings.query(p, predicate='intersects')) != 1):
                held['건물 내부점 불일치·중첩'] += 1
                continue
            evidence['beforeM'] = b['height']
            b.update(height=h, heightSource='건물 실측 · '+r['source'], estimated=False,
                     heightSurvey=evidence)
        else:
            lamp = inventory[i]
            a,b,z,old_angle,old_h = lights[lamp['index']]
            if (lamp.get('measureSource') or p.distance(Point(a,b)) > .5 or not 2 <= h <= 40
                    or h != round(h,3) or angle is None or not 0 <= angle < 360):
                held['등록 가로등 좌표·높이·방향 확인'] += 1
                continue
            if blocked is None:
                blocked = _mask(model)
            theta = math.radians(angle)
            arm = LineString([(a,b),(a+2*math.cos(theta),b+2*math.sin(theta))]).buffer(.1)
            if len(blocked.query(arm,predicate='intersects')):
                held['실측 가로등 팔 간섭'] += 1
                continue
            evidence.update(beforeM=old_h, beforeAngle=old_angle, armDeg=angle)
            lights[lamp['index']] = [a,b,z,angle,h]
            lamp.update(measureSource=r['source'],measureDate=stamp.isoformat())
        records.append(evidence)
    n = sum(r['kind']=='light' for r in records)
    if n:
        street['registered_lights'] = inventory
    if not rows:
        held['측정값 없음'] += 1
    return dict(status='applied' if records else 'held',applied=len(records),candidates=len(rows),
                source='건물·등주 측정 CSV',lights=n,buildings=len(records)-n,held=dict(held),records=records)

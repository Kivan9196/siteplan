"""Replace floor-count estimates using matching Seoul title registers (OA-22424).

All geometry comparisons are planar EPSG:5186 metres. A registry height is not
an elevation. The existing footprint, foundation elevation and ID stay fixed.
"""
import csv
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from shapely import STRtree
from shapely.affinity import translate
from shapely.geometry import Polygon, shape

from .extent import MAX_RADIUS, footprint

SOURCE = '서울시 건축물대장 표제부'
DATASET = 'OA-22424'
COLUMNS = ('시군구코드명', '법정동코드명', '대지구분코드명', '주지번', '부지번',
           '새주소도로코드명', '새주소주지번', '새주소부지번', '건축물대장일련번호',
           '주부속구분코드명', '건축면적', '지상층수', '높이', '데이터수집일')


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _lots(path, wanted):
    """Stream district files. Keep ALL rows of a matched lot, even zero heights."""
    src = Path(path)
    files = sorted(p for p in src.iterdir() if p.suffix.lower() == '.csv' and p.is_file()) if src.is_dir() else [src]
    if not files:
        raise ValueError('서울시 표제부 CSV 파일이 없습니다.')
    result = defaultdict(list)
    for file in files:
        with file.open('rb') as raw:
            try:
                raw.readline().decode('utf-8-sig')
                encoding = 'utf-8-sig'
            except UnicodeDecodeError:
                encoding = 'cp949'
        # Some original OA-22424 releases contain invalid CP949 in free-text
        # structure/use notes. Never discard a row or guess a damaged key.
        with file.open(encoding=encoding, errors='surrogateescape', newline='') as stream:
            rows = csv.reader(stream, strict=True)
            header = [k.strip() for k in next(rows, [])]
            if any(header.count(k) != 1 for k in COLUMNS):
                raise ValueError('서울시 건축물대장 표제부 원본 CSV와 열 이름을 확인하세요.')
            fields = COLUMNS + tuple(k for k in ('대지면적', '지하층수', '연면적', '사용승인일자') if header.count(k) == 1)
            indexes = [header.index(k) for k in fields]
            damaged = re.compile(r'[\udc80-\udcff\ufffd\x00]')
            if any(damaged.search(k) for k in header):
                raise ValueError('서울시 표제부의 열 이름 인코딩을 확인하세요.')
            for row in rows:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError('서울시 표제부의 열 개수가 다릅니다.')
                district, dong, kind, main, sub = (row[i].strip() for i in indexes[:5])
                if damaged.search(district + dong + kind + main + sub):
                    raise ValueError('서울시 표제부의 필지 식별 열이 손상되었습니다.')
                if district.startswith('서울시') and district.endswith('구'):
                    district = '서울특별시 ' + district[3:].strip()
                if kind not in ('대지', '산') or not main.isdecimal() or not (sub or '0').isdecimal():
                    continue
                lot = (district, dong, kind, int(main), int(sub or '0'))
                if lot in wanted:
                    if any(damaged.search(row[i]) for i in indexes[5:]):
                        raise ValueError('서울시 표제부의 건물 대조 열이 손상되었습니다.')
                    result[lot].append({k: row[i].strip() for k, i in zip(fields, indexes)})
    return result


def _features(source):
    """Accept build.query rows or saved GeoJSON feature arrays in the same CRS."""
    if isinstance(source, (str, Path)):
        source = json.loads(Path(source).read_text(encoding='utf-8-sig'))
    if isinstance(source, dict):
        source = source['features']
    for row in source:
        if isinstance(row, dict):
            fid, props, outline = row.get('id'), row['properties'], shape(row['geometry'])
        else:
            fid, props, outline = row
        if (not isinstance(props, dict) or outline.geom_type not in ('Polygon', 'MultiPolygon')
                or outline.is_empty or not outline.is_valid or not math.isfinite(outline.area)):
            raise ValueError('건물 또는 주소 원본 윤곽을 확인하세요.')
        yield fid, props, outline


def _lot(address):
    key = str(address.get('bd_mgt_sn') or '')
    if not re.fullmatch(r'11[0-9]{8}1[0-9]{14}', key) or address.get('sido') != '서울특별시':
        return None
    if not address.get('sigungu') or not address.get('gu'):
        return None
    # Ordinary lots only. Exclude 산/블록 and codes whose interpretation is uncertain.
    return ('서울특별시 ' + address['sigungu'].strip(), address['gu'].strip(),
            '대지', int(key[11:15]), int(key[15:19]))


def _parcel_index(model, x, y, *, include_parts=False):
    shapes, keys = [], []
    for pnu, road, coords in model['parcels']:
        if road:
            continue
        poly = Polygon([(x + pt[0], y + pt[1]) for pt in coords])
        if not poly.is_empty and poly.is_valid:
            shapes.append(poly)
            keys.append(pnu)
    index = STRtree(shapes)

    def match(g):
        # Do not union separate rings: holes in the parcel input have no role tags.
        coverage = sorted(((g.intersection(shapes[i]).area / g.area, keys[i])
                           for i in index.query(g)), reverse=True)
        if not coverage or (len(coverage) > 1 and coverage[1][0] > .10):
            return 0., ''
        return coverage[0]
    def parts(g):
        return [(keys[i], shapes[i]) for i in index.query(g)
                if g.intersection(shapes[i]).area > .01]

    return (match, parts) if include_parts else match


def _pair(g, key, pieces, pnu_counts):
    """Only two unique adjacent sublots, both materially occupied by the same building."""
    if len(pieces) != 2:
        return None
    (a, left), (b, right) = sorted(pieces, key=lambda item: item[0] != key[:19])
    if (a != key[:19] or a == b or not isinstance(b, str) or not re.fullmatch(r'[0-9]{19}', b)
            or a[:15] != b[:15] or pnu_counts[a] != 1 or pnu_counts[b] != 1
            or not left.touches(right) or left.intersection(right).length < 1
            or min(g.intersection(v).area for v in (left, right)) < .10 * g.area):
        return None
    combined = left.union(right)
    if combined.geom_type != 'Polygon' or combined.interiors or not combined.covers(g):
        return None
    return a, b, combined


def _distinct_neighbours(fid, site, row, index, raw, by_id):
    """A second occupant must have independent, incompatible site AND building areas.

    An unclassified neighbour cannot be ruled out by the absence of an address.
    Small encroachments with a centroid outside the site are checked separately
    for direct intersection with the candidate building.
    """
    for j in index.query(site):
        other = by_id[j]
        if other == fid:
            continue
        props, outline = raw[other]
        inside = site.intersection(outline).area
        if inside <= .01 or (inside < .01 * outline.area and not site.covers(outline.centroid)):
            continue
        for source, column in (('platarea', '대지면적'), ('archarea', '건축면적')):
            known, ledger = _number(props.get(source)), _number(row[column])
            if known is None or known <= 0 or abs(known - ledger) <= .10 * ledger:
                return False
    return True


def _iou(a, b):
    area = a.intersection(b).area
    return area / (a.area + b.area - area)


def _same_road(address, row):
    main = row['새주소주지번']
    sub = row['새주소부지번'] or '0'
    if not main.isdecimal() or not sub.isdecimal() or not row['새주소도로코드명']:
        return False
    number = str(int(main)) + ('-' + str(int(sub)) if int(sub) else '')
    return (row['새주소도로코드명'] == address.get('rd_nm') and number == address.get('buld_no'))


def _duplicate_evidence(current, previous, raw, r, address, lot_area):
    """Only one cadastral building and two overlapping representations of it.

    Prefer the outline that is also present in the address layer. Never infer
    demolition from an overlap or transfer the height of a neighbouring wing.
    """
    import datetime
    p,g = raw[current['id']]
    old,other = raw[previous['id']]
    if (any(b.get('target') or b.get('clipped') or b.get('heightSource') or b.get('baseSource')
            or b.get('facade_source') not in (None,'','none') for b in (current,previous))
            or previous.get('addr') not in ('',current['addr'])
            or _iou(other,g)>=.90 or other.area<=0 or g.area<=0
            or other.intersection(g).area < .60*min(other.area,g.area)
            or _iou(other,g) < .70):
        return
    try:
        approved = datetime.date.fromisoformat(r['사용승인일자'].strip())
        other_date = datetime.date.fromisoformat(str(old['useapr_day']))
        collected = datetime.date.fromisoformat(r['데이터수집일'][:10])
    except (KeyError,ValueError,TypeError):
        return
    if (approved > collected or other_date > approved
            or str(p.get('useapr_day') or '').replace('-','') not in ('',approved.strftime('%Y%m%d'))):
        return
    land,area,height = (_number(r.get(k)) for k in ('대지면적','건축면적','높이'))
    basement = _number(r.get('지하층수'))
    floors = _number(r.get('지상층수'))
    if (not land or land<=0 or abs(lot_area-land)>max(.5,.015*land)
            or not area or area<=0 or abs(area-g.area)>.15*area
            or basement is None or basement<0 or basement!=_number(p.get('ugrnd_flr'))
            or not floors or not height or not 2.2<=height/floors<=5.5
            or not _same_road(address,r) or r['주부속구분코드명']!='주건축물'):
        return
    previous_height = _number(old.get('height'))
    if other_date==approved:
        if (previous.get('estimated') or _number(previous.get('height'))!=height
                or _number(previous.get('floors'))!=floors
                or previous_height!=height or _number(old.get('grnd_flr'))!=floors
                or _number(old.get('ugrnd_flr'))!=basement
                or _number(old.get('archarea'))!=area
                or not _number(r.get('연면적')) or _number(old.get('totalarea'))!=_number(r.get('연면적'))):
            return
        reason = '대장 승인일·층수·면적·높이 일치 및 주소 원본 윤곽 확인'
    else:
        return
    return dict(matchMethod='registered_overlap',matchReason=reason,
                approvalDate=approved.isoformat(),previousApproval=other_date.isoformat(),
                previousOutline=previous['id'],previousM=previous['height'],
                overlapIoU=round(_iou(other,g),4),basementFloors=int(basement))


def apply(model, path, *, footprints=None, addresses=None, resolve_overlaps=False):
    """Update only verified estimated heights, preserving existing detailed meshes.

    footprints and addresses are original LT_C_BLDGINFO and LT_C_SPBD query
    results. For old models without these records we leave all estimates in place.
    """
    buildings = model['buildings']
    candidates = [(i, b) for i, b in enumerate(buildings) if b.get('estimated') is True]
    changes, held = [], Counter()

    def report(reason=None):
        if reason:
            held[reason] = len(candidates)
        return dict(source=SOURCE, dataset=DATASET, status='applied' if changes else 'held',
                    candidates=len(candidates), applied=len(changes), held=dict(held), changes=changes)

    if not candidates:
        return report()
    if addresses is None and isinstance(footprints, (str, Path)):
        sibling = Path(footprints).with_name('LT_C_SPBD.json')
        if sibling.is_file():
            addresses = sibling
    if footprints is None or addresses is None:
        return report('건물·주소 원본 윤곽 없음')
    raw, street, address_shapes = {}, defaultdict(list), []
    for fid, props, g in _features(footprints):
        if not fid or fid in raw:
            return report('건물 원본 식별자 중복 또는 누락')
        raw[fid] = props, g
    linked = {b['addr'] for b in buildings if b.get('addr')}
    for _, address, g in _features(addresses):
        linked.discard(address.get('bd_mgt_sn'))
        address_shapes.append(g)
        if _lot(address):
            street[str(address['bd_mgt_sn'])].append((address, g))
    layers = model.get('layers') or []
    if linked or (len(layers) >= 3 and len(address_shapes) < layers[2]):
        return report('주소 원본 윤곽 불충분')
    address_index = STRtree(address_shapes)
    ids = Counter(b['id'] for b in buildings)
    omitted = {v[0] for v in model.get('omitted', [])}
    expected = set(ids) | omitted
    if not expected.issubset(raw) or (len(layers) >= 2 and len(expected) < layers[1]):
        return report('생략 건물 포함 원본 윤곽 불충분')
    x, y = model['origin'][:2]
    parcel, parts = _parcel_index(model, x, y, include_parts=True)
    lots = {fid: parcel(raw[fid][1]) for fid in ids}
    lot_count = Counter(key for _, key in lots.values())
    radius = _number(model.get('radius'))
    mask = (footprint((x, y), None, radius)
            if radius and radius.is_integer() and 1 <= radius <= MAX_RADIUS else None)
    pnu_counts = Counter(pnu for pnu, _, _ in model['parcels'])
    address_counts = Counter(k[:19] for k, group in street.items() for _ in group)
    wanted = {_lot(a) for group in street.values() for a, _ in group}
    pairs = {}
    for _, b in candidates:
        fid, key = b['id'], b.get('addr')
        if b.get('clipped') or lots[fid][1] or len(street.get(key, [])) != 1:
            continue
        g = raw[fid][1]
        pair = _pair(g, key, parts(g), pnu_counts)
        if pair:
            primary, secondary, site = pair
            extra = (*_lot(street[key][0][0])[:4], int(secondary[15:19]))
            wanted.add(extra)
            pairs[fid] = primary, secondary, site, extra
    rows = _lots(path, wanted)
    by_id = list(raw)
    index = STRtree([raw[key][1] for key in by_id])
    details = {v['index'] for v in (model.get('glbBuildings') or {}).get('items', [])}
    pending = []
    occupants = defaultdict(list)
    drawn_by_id = {b['id']:b for b in buildings}
    if resolve_overlaps and not details:
        for entry, (fraction, pnu) in lots.items():
            if pnu:
                occupants[pnu].append(entry)

    def check(i, b):
        fid = b['id']
        if i in details or b.get('facade_source') not in (None, '', 'none'):
            return '상세 형상 유지'
        if ids[fid] != 1 or fid in omitted:
            return '분리 또는 경계 절단'
        p, g = raw[fid]
        visible = g
        if b.get('clipped'):
            if mask is None or b.get('clipped') is not True:
                return '분리 또는 경계 절단'
            visible = g.intersection(mask)
            if (visible.geom_type != 'Polygon' or visible.area < max(10, g.area * .10)
                    or visible.area >= g.area * .99):
                return '절단 윤곽 확인'
        floors = _number(b.get('floors'))
        old = _number(b.get('height'))
        if (not floors or floors < 1 or not floors.is_integer() or _number(p.get('grnd_flr')) != floors
                or 'height' not in p or _number(p['height'] or 0) != 0
                or old is None or abs(old - 3.3 * floors) > .001):
            return '기존 높이·층수 확인'
        loops = b['loops']
        drawn = translate(Polygon(loops[0], loops[1:]), x, y)
        if not drawn.is_valid or _iou(drawn, visible) < .99:
            return '원본과 모델 윤곽 차이'
        key = b.get('addr')
        if len(street.get(key, [])) != 1:
            return '주소 식별 불가'
        address, outline = street[key][0]
        overlap, offset = _iou(g, outline), g.centroid.distance(outline.centroid)
        if overlap < .75 or offset > 2 or b.get('review'):
            return '주소 윤곽 차이'
        if (('iou' in b and round(overlap, 4) != b['iou'])
                or ('offset_m' in b and round(offset, 3) != b['offset_m'])):
            return '기존 주소 대조 기록 불일치'
        if sum(_iou(g, address_shapes[j]) >= .75 for j in address_index.query(g)) != 1:
            return '주소 윤곽 중복'
        fraction, pnu = lots[fid]
        pair = pairs.get(fid)
        duplicate = None
        if not pair:
            if b.get('clipped'):
                fraction, pnu = parcel(visible)
                if pnu != lots[fid][1] or fraction < .995 or not p.get('bld_nm') or not (
                        b.get('name') == p['bld_nm'] == address.get('buld_nm')):
                    return '절단 건물명 또는 필지 불일치'
            if pnu != key[:19] or fraction < .90:
                return '필지 경계 확인'
            if lot_count[pnu] != 1:
                if (len(occupants[pnu])!=2 or address_counts[pnu]!=1 or fraction<.99
                        or offset>.05 or overlap<.995 or pnu_counts[pnu]!=1 or b.get('clipped')):
                    return '동일 필지 여러 동'
                other_id = next(k for k in occupants[pnu] if k!=fid)
                if (ids[other_id]!=1 or other_id in omitted or lots[other_id][0]<.98
                        or any(_iou(raw[other_id][1],address_shapes[j])>.35 and
                               address_shapes[j] is not outline for j in address_index.query(raw[other_id][1]))):
                    return '현재 윤곽 중복 불확실'
                duplicate = drawn_by_id[other_id]
        records = rows.get(_lot(address), [])
        if len(records) != 1:
            return '표제부 중복' if records else '필지 대장 미연결'
        r = records[0]
        new = _number(r['높이'])
        if new is None or new <= 0:
            return '양수 높이 없음'
        if not 1 <= new <= 1000:
            return '높이 단위 확인'
        if not r['건축물대장일련번호'].isdecimal() or not _same_road(address, r):
            return '대장 식별 또는 도로명 불일치'
        if _number(r['지상층수']) != floors or _number(address.get('gro_flo_co')) != floors:
            return '층수 차이'
        if r['주부속구분코드명'] != '주건축물':
            return '부속건물'
        area = _number(r['건축면적'])
        if not area or area <= 0 or abs(g.area - area) > (.15 if duplicate else .10) * area:
            return '건축면적 차이'
        proof = dict(matchMethod='single_lot', matchReason='단일 필지·도로명·층수·건축면적 일치',
                     parcelIds=[pnu])
        if duplicate:
            boundaries = parts(g)
            if len(boundaries)!=1 or boundaries[0][0]!=pnu:
                return '대장 필지 윤곽 불확실'
            evidence = _duplicate_evidence(b,duplicate,raw,r,address,boundaries[0][1].area)
            if not evidence:
                return '중첩 건물의 승인일·층수·면적 재확인'
            proof.update(evidence)
        if pair or b.get('clipped'):
            basement = _number(r.get('지하층수'))
            if (overlap < .99 or offset > .1 or address_counts[key[:19]] != 1
                    or (g.geom_type == 'MultiPolygon' and len(g.geoms) != 1)
                    or basement is None or not basement.is_integer() or basement < 0
                    or basement != _number(p.get('ugrnd_flr'))):
                return '전체 윤곽·단일 주소·지하층수 미확인'
            proof.update(basementFloors=int(basement))
        if pair:
            first, second, combined, extra = pair
            land = _number(r.get('대지면적'))
            if (not land or land <= 0 or abs(land - combined.area) > min(.5, .001 * land)
                    or (mask is not None and not mask.contains_properly(combined))
                    or rows.get(extra) or address_counts[second]
                    or not _distinct_neighbours(fid, combined, r, index, raw, by_id)):
                return '인접 필지 합계 또는 다른 건물 대조 불충분'
            fraction = 1.
            proof.update(matchMethod='paired_lots', parcelIds=[first, second],
                         matchReason='연접 두 필지의 합산 대지면적·주소·전체 윤곽·지상 및 지하층수 일치',
                         parcelAreaM2=round(combined.area, 3), ledgerSiteAreaM2=land)
        elif b.get('clipped'):
            proof.update(matchMethod='radius_clip', radiusM=radius,
                         matchReason='절단 전 전체 윤곽·건물명·층수와 반경 내 절단 윤곽 일치',
                         visibleAreaM2=round(visible.area, 3), visibleIoU=round(_iou(drawn, visible), 4),
                         visibleParcelFraction=round(fraction, 4))
            # Preserve the original parcelFraction denominator (full source).
            fraction = lots[fid][0]
        for j in index.query(g):
            other = by_id[j]
            if duplicate and other == duplicate['id']:
                continue
            if other != fid and raw[other][1].intersection(g).area > .01:
                return '누락 윤곽 겹침' if other in omitted else '기존 건물 겹침'
        evidence = dict(id=fid, addressId=key, beforeM=old, afterM=new, floors=int(floors),
                        ledgerId=r['건축물대장일련번호'], collected=r['데이터수집일'],
                        addressIoU=round(overlap, 4), offsetM=round(offset, 3),
                        parcelFraction=round(fraction, 4), footprintM2=round(g.area, 3),
                        ledgerAreaM2=area, **proof)
        pending.append((b, evidence))

    for i, b in candidates:
        reason = check(i, b)
        if reason:
            held[reason] += 1
    counts = Counter(v['ledgerId'] for _, v in pending)
    for b, v in pending:
        if counts[v['ledgerId']] > 1:
            held['동일 표제부 중복 대응'] += 1
            continue
        b.update(height=v['afterM'], heightSource=SOURCE, estimated=False, heightEvidence=v)
        changes.append(v)
    dropped = {row['previousOutline'] for row in changes if row.get('previousOutline')}
    if dropped:
        model['buildings'] = [row for row in buildings if row['id'] not in dropped]
        model['omitted'] = [*model.get('omitted',[]),*[[fid,'대장·주소 중복 윤곽'] for fid in sorted(dropped)]]
    return report()

"""Check surveyed bridge sections against saved terrain/deck geometry, in metres.

All computations below use the model's local axes. Only the file interface takes
absolute projected positions and elevations. Nothing here changes the TIN or the
existing deck surface used by crosswalks, grade tools or the lower road.
"""
from collections import Counter, defaultdict
import copy
import math

import numpy as np
import shapely as sh

from . import bodies as b
from .supports import Deck, DECK_CLEARANCE
from .terrain_index import Tin
from .supports_bridge import crossing_gaps


def _number(value, lo, hi, label):
    if (type(value) not in (float, int) or not lo <= value <= hi or
            not math.isfinite(value)):
        raise ValueError(f'{label} 범위 또는 단위 확인')
    return float(value)


def _points(seq, offset):
    if not isinstance(seq, list) or not 1 <= len(seq) <= 512:
        raise ValueError('좌표 수 확인')
    out = []
    for pair in seq:
        if not isinstance(pair,list) or len(pair) != 2:
            raise ValueError('EPSG:5186 동·북 좌표 필요')
        out.append([_number(v, -1.e7, 1.e7, '좌표') - z for v,z in zip(pair,offset)])
    return out


def _deck_groups(data):
    info = data.get('detail') or {}
    groups = defaultdict(list)
    approaches = defaultdict(list)
    for row in info.get('deck_sources', []):
        batch = info['decks'][row['start']:row['start']+row['count']]
        if row.get('transition') is not None:
            approaches[row['id']].append(row['transition'])
        else:
            groups[row['id']].extend(batch)
    return groups, approaches


def _edges(rows):
    # Shared interior edges must not count as a tunnel connection.
    edges = Counter()
    for face in rows:
        pts = [tuple(round(v,5) for v in p[:3]) for p in face]
        edges.update(tuple(sorted((x,y))) for x,y in zip(pts,pts[1:]+pts[:1]) if x != y)
    return {edge for edge,n in edges.items() if n==1}


def _underpasses(data):
    groups = defaultdict(list)
    for row in data.get('underpasses',[]):
        groups[row.get('supportId','')].append(row)
    for ident,mouths in groups.items():
        tunnel = _edges([face for row in mouths for face in row.get('tunnel',[])])
        seams = [_edges(row.get('floor',[])) & tunnel for row in mouths]
        through = len(seams)==2 and all(seams) and not seams[0].intersection(seams[1])
        yield dict(id=ident, mouths=len(mouths), matchedMouths=sum(map(bool,seams)),
                   connected=bool(through), status='connected' if through else 'review',
                   reason='두 진입부와 터널의 공통 바닥 경계 확인' if through else '양쪽 터널 바닥 연결 미확인')


def _base_clearance(top, tin, depth, road):
    # The vertical gap is affine on each deck/terrain triangle intersection.
    # Testing the exact clipped vertices catches local ridges missed at centres.
    smallest = None
    measured = 0.
    crossing = 0.
    for i,shape in enumerate(top.shapes):
        for j in tin.tree.query(shape, predicate='intersects'):
            hit = shape.intersection(tin.tree.geometries[j])
            if hit.area < 1.e-7:
                continue
            measured += hit.area
            if not road.is_empty:
                crossing += hit.intersection(road).area
            xy = sh.get_coordinates(hit)
            underside = top.height(xy,np.full(len(xy),i)) - depth
            gap = min(z-tin.height(p,j) for z,p in zip(underside,xy))
            smallest = gap if smallest is None else min(smallest,gap)
    return dict(terrainCoverageM2=round(measured,3),roadBelowM2=round(crossing,3),
                minTerrainGapM=None if smallest is None else round(float(smallest),4))


def _solid(layer, name, color, deck, ident, shape, lift, depth, base=None):
    # Deck.mesh clips even the underside of a bent parapet to all deck creases.
    # A plumb pier takes the exact soffit gradient but has a level surveyed base.
    if not shape.is_valid or shape.area < .0001 or not deck.footprint.covers(shape):
        raise ValueError('구조물 단면이 상판을 벗어남')
    triangles = deck.mesh([shape],lift)
    if not triangles:
        raise ValueError('접합 상판 면적 부족')
    bottoms = None
    if base is not None:
        bottoms = {tuple(p[:2]):base for t in triangles for p in t}
        depth = min(p[2]-base for t in triangles for p in t)
        if not .1 <= depth <= 400:
            raise ValueError('교각 기초고와 상판 하부 높이 충돌')
    parts = list(b.slabs(layer,name,enumerate(triangles),color,depth,ident,base=bottoms))
    if len(parts)!=1:
        raise ValueError('상판 접합 단면이 분리됨')
    part = parts[0]
    points = np.asarray(part['p'])
    tops = points[np.asarray(part['f'][:part['n']]),:2]
    fitted = sh.union_all(sh.polygons(tops))
    # The saved mesh is quantized to micrometres. Bound both the edge offset
    # and the lost area so a narrow, long parapet still has to fit.
    if (fitted.symmetric_difference(shape).area > shape.length * 1.e-6 or
            fitted.hausdorff_distance(shape) > 2.e-6):
        raise ValueError('상판 접합 단면 손실')
    return part


def _pier_shape(outline, offset):
    xy = _points([outline.get('xy')],offset)[0]
    width = _number(outline.get('width'),.12,80,'교각 폭')
    length = _number(outline.get('length'),.12,80,'교각 길이')
    angle = math.radians(_number(outline.get('azimuth'),-360,360,'교각 방위각'))
    u = np.array([math.cos(angle),-math.sin(angle)]) * (width/2)
    v = np.array([math.sin(angle), math.cos(angle)]) * (length/2)
    return sh.Polygon([xy-u-v, xy+u-v, xy+u+v, xy-u+v])


def _blocked(data,road):
    shapes = [road,b._rings(data.get('site',[]))]
    for building in data.get('buildings',[]):
        loops = building.get('loops')
        if loops:
            shapes.append(sh.Polygon(loops[0],loops[1:]))
    for row in data.get('underpasses',[]):
        for kind in ('floor','tunnel'):
            shapes.extend(sh.Polygon(f) for f in row.get(kind,[]))
    return sh.STRtree([sh.force_2d(p) for p in shapes if not p.is_empty])


def _check_pier(poly, base, tin):
    # Reject floating piers and holes in the surveyed ground surface.
    area = 0.
    for idx in tin.tree.query(poly,predicate='intersects'):
        overlap = tin.tree.geometries[idx].intersection(poly)
        if overlap.area < 1.e-8:
            continue
        area += overlap.area
        if min(tin.height(p,idx) for p in sh.get_coordinates(overlap)) < base-.001:
            raise ValueError('기초고가 지형 위에 떠 있음')
    if abs(area-poly.area) > 1.e-5:
        raise ValueError('교각 위치의 지표 범위 불완전')


def _rail_shape(row, offset):
    path = _points(row.get('path'),offset)
    if len(path)<2 or any(math.dist(a,t)<.05 for a,t in zip(path,path[1:])):
        raise ValueError('교량 방호벽 경계선 길이 부족')
    line = sh.LineString(path)
    if not line.is_simple:
        raise ValueError('교량 방호벽 중심선 자기 교차')
    width = _number(row.get('width'),.03,2.,'교량 방호벽 폭')
    height = _number(row.get('height'),.05,6.,'교량 방호벽 높이')
    return line.buffer(width/2,cap_style='flat',join_style='mitre'),height

def _row(row, data, decks, tin, blocks, piers, existing_rails):
    ident = row['id']
    if set(row)-{'id','source','thickness','piers','rails'}:
        raise ValueError('지원하지 않는 교량 단면 항목')
    source = row.get('source')
    if not isinstance(source,str) or not source.strip() or len(source)>120 or any(
            t in source for t in ('/', chr(92), '@', '\n', '\r')):
        raise ValueError('개인정보·경로를 뺀 단면 자료 출처 필요')
    original = decks[ident]
    if abs(sum(t.area for t in original.shapes)-original.footprint.area) > .001:
        raise ValueError('상판의 여러 높이가 평면에서 겹침')
    depth = _number(row.get('thickness'),.05,8.,'상판 두께')
    datum = data['origin'][2]
    offset = data['origin'][:2]
    data_piers, data_rails = row.get('piers',[]),row.get('rails',[])
    if not all(isinstance(items,list) and len(items)<=128 and
               all(isinstance(item,dict) for item in items) for items in [data_piers,data_rails]):
        raise ValueError('교각·방호벽 목록 형식 또는 개수 오류')
    # Do not thicken into a surveyed water/ground surface.
    for entry in data['detail']['deck_sources']:
        if entry['id']==ident and entry.get('waterClearance') is not None and entry['waterClearance']<=depth:
            raise ValueError('상판 하부와 수면 충돌')
    output=[]
    placed=[]
    for i,pier in enumerate(data_piers,1):
        if set(pier)-{'xy','width','length','baseEl','azimuth'}:
            raise ValueError('지원하지 않는 교각 항목')
        shape = _pier_shape(pier,offset)
        if (len(blocks.query(shape,predicate='intersects')) or
                any(key!=ident and shape.intersects(d.footprint) for key,d in decks.items())):
            raise ValueError('교각이 도로·건물·사업대지 또는 다른 입체층에 걸림')
        if any(p.intersects(shape) for p in [*piers,*placed]):
            raise ValueError('교각 단면 중복')
        base = _number(pier.get('baseEl'),-500,3000,'기초 절대표고') - datum
        _check_pier(shape,base,tin)
        output.append(_solid(b.PIER,f'교각 {ident} · {i}','B3B3AB',original,ident,shape,-depth,0,base))
        placed.append(shape)
    walls=[]
    for i,wall in enumerate(data_rails,1):
        if set(wall)-{'path','width','height'}:
            raise ValueError('지원하지 않는 방호벽 항목')
        shape,height=_rail_shape(wall,offset)
        if not original.footprint.boundary.buffer(2.5).covers(shape):
            raise ValueError('방호벽 위치가 상판 외곽과 맞지 않음')
        if any(p.intersection(shape).area > 1.e-6 for p in walls) or any(
                g.dwithin(shape,.06) for g in existing_rails.get(ident,())):
            raise ValueError('상판 가드레일·방호벽 중복')
        output.append(_solid(b.PARAPET,f'교량 방호벽 {ident} · {i}','CDD1CB',original,ident,shape,height,height))
        walls.append(shape)
    piers.extend(placed)
    return output,dict(id=ident,source=source.strip(),thickness=depth,piers=len(placed),rails=len(walls))


def _plan(data, rows):
    if not isinstance(rows,list) or len(rows)>256:
        raise ValueError('bridges는 256개 이하의 교량별 목록이어야 합니다.')
    groups,approaches=_deck_groups(data)
    decks={ident:Deck(faces,[0,0]) for ident,faces in groups.items() if faces}
    on=data.get('elements')
    enabled=on is None or 'decks' in on
    lower=on is None or 'underpass' in on
    status=dict(version=1,enabled=enabled,applied=0,held=0,reason='',accepted=[],issues=[],
                decks=[],underpasses=list(_underpasses(data)) if lower else [],
                piers=0,rails=0,requested=len(rows))
    road = b.road_mask(data) if decks else sh.Polygon()
    tin = Tin(data) if decks and data.get('triangles') else None
    blocks = _blocked(data,road) if decks and rows else None
    checks = {}
    for key,deck in decks.items():
        surface=dict(id=key, areaM2=round(deck.footprint.area,3), approaches=approaches[key],
                     status='disabled' if not enabled else 'review')
        if tin is not None:
            surface.update(_base_clearance(deck,tin,b.THICKNESS[b.DECK],road))
        checks[key]=surface
    gaps=crossing_gaps(decks,{key:b.THICKNESS[b.DECK] for key in decks})
    out=[]
    piers=[]
    existing_rails=defaultdict(list)
    if rows and (on is None or 'guards' in on):
        street=data.get('streets') or {}
        refs=[r for r in street.get('supported_outputs',[]) if r['role']=='guards']
        for ident,items in b._batches((street.get('furniture') or {}).get('guards',[]),refs):
            if ident in decks:
                existing_rails[ident].extend(sh.LineString(v) for v in items if len(v)>=2)
    proposed_depths={}
    for item in rows:
        if isinstance(item,dict) and isinstance(item.get('id'),str):
            amount=item.get('thickness')
            if type(amount) in (float,int) and .05<=amount<=8:
                proposed_depths[item['id']]=max(amount,b.THICKNESS[b.DECK])
    counts=Counter(r.get('id') for r in rows if isinstance(r,dict) and isinstance(r.get('id'),str))
    valid=[]
    for index,row in enumerate(rows,1):
        ident=row.get('id') if isinstance(row,dict) else None
        try:
            if not enabled:
                raise ValueError('상판 요소 꺼짐')
            if data.get('flat') or data.get('regional'):
                raise ValueError('평지·광역 지형에서는 구조 단면 적용 보류')
            if not isinstance(ident,str) or ident not in decks:
                raise ValueError('일치하는 원본 A3 상판 ID 없음')
            if counts[ident] > 1:
                raise ValueError('상판 ID 중복 지정')
            if tin is None:
                raise ValueError('기존 지표면 위치 미확인')
            if row.get('rails') and on is not None and 'guards' not in on:
                raise ValueError('가드레일 요소 꺼짐')
            depth = _number(row.get('thickness'),.05,8.,'상판 두께')
            gap = checks[ident].get('minTerrainGapM')
            minimum=DECK_CLEARANCE if checks[ident].get('roadBelowM2',0)>0 else 0.
            if gap is None or gap + b.THICKNESS[b.DECK] <= depth + minimum:
                raise ValueError('상판 하부와 지형·도로의 이격 미확인')
            for crossing in gaps:
                if ident in crossing['ids'] and (crossing['upper'] is None or
                        (crossing['upper']==ident and crossing['minGapM']+b.THICKNESS[b.DECK]<=depth)):
                    raise ValueError('교차 상판의 상하 순서 또는 적용 단면의 이격 확인 필요')
                if crossing['lower']==ident and isinstance(row.get('rails'),list):
                    upper_depth=proposed_depths.get(crossing['upper'],b.THICKNESS[b.DECK])
                    space=crossing['minGapM']+b.THICKNESS[b.DECK]-upper_depth
                    if any(_number(wall.get('height'),.05,6.,'방호벽 높이')>=space
                           for wall in row['rails'] if isinstance(wall,dict)):
                        raise ValueError('방호벽과 상부 상판의 이격 확인 필요')
            parts,summary=_row(row,data,decks,tin,blocks,piers,existing_rails)
        except (ValueError,sh.errors.GEOSException,OverflowError) as exc:
            status['issues'].append(dict(row=index,id=ident if isinstance(ident,str) and ident in decks else '',
                                         reason=str(exc) if isinstance(exc,ValueError) else '단면 형상 확인 필요'))
            continue
        valid.append(row)
        status['accepted'].append(summary)
        status['piers']+=summary['piers']
        status['rails']+=summary['rails']
        out.extend(parts)
    status.update(applied=len(valid),held=len(status['issues']))
    thickness={row['id']:row['thickness'] for row in status['accepted']}
    status['crossings']=crossing_gaps(decks,{key:thickness.get(key,b.THICKNESS[b.DECK]) for key in decks}) if thickness else gaps
    for key,surface in checks.items():
        default=b.THICKNESS[b.DECK]
        value=thickness.get(key,default)
        surface.update(thickness=value,source='section' if key in thickness else 'default')
        if surface.get('minTerrainGapM') is not None:
            surface['minTerrainGapM']=round(surface['minTerrainGapM']+default-value,4)
        if enabled:
            complete=abs(surface.get('terrainCoverageM2',0)-surface['areaM2'])<.002
            limit=DECK_CLEARANCE if surface.get('roadBelowM2',0)>0 else 0.
            # This is a model consistency diagnostic, not traffic clearance.
            clear=(surface.get('minTerrainGapM') or 0)>limit and complete
            surface['status']='separated' if clear else 'review'
            if not clear:
                surface['reason']='상판 아래 지형 확인 범위 부족' if not complete else '상판 하부와 지형·도로의 이격 재검토'
        status['decks'].append(surface)
    status['reason']=(status['issues'][0]['reason'] if status['issues'] else
                      '상판 요소 꺼짐' if not enabled else
                      '기존 상판 원본 없음' if not decks else
                      '원본 상판과 지정 단면 위치 대조' if valid else
                      '원본 상판 유지 · 별도 단면 자료 없음')
    return status,valid,thickness,out


def prepare(data, rows=None):
    """Record diagnostics even if there are no user-provided survey sections."""
    result,valid,_,_=_plan(data,[] if rows is None else rows)
    # Keep only accepted section fields. The geometry is regenerated from the
    # confirmed source when either writer runs, never trusted from another TIN.
    result['sections']=copy.deepcopy(valid)
    data['civil21']=result
    return result


def details(data):
    stored=(data.get('civil21') or {}).get('sections')
    if not stored:
        return {},[]
    result,_,depth,parts=_plan(data,stored)
    if result['held']:
        raise ValueError('상판·단면 조건 변경 · '+result['reason'])
    return depth,parts

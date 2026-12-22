"""Read-only road and crossing comparison in model-local metres."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import math

import numpy as np
import shapely as sh
from shapely.affinity import translate

from . import diagnostic_crossings as crossing_check, elements, lane_spacing
from .pedestrian import BAND, Reviewer

SHIFT_METRES = (.30, -.30, .60, -.60)
METRIC_TOLERANCE = .015
DISPLAY_PAINT_LIMIT = 96


def _number(value):
    return crossing_check._number(value)


def _coords(points, minimum):
    if not isinstance(points, (list, tuple)) or len(points) < minimum:
        return None
    result = [crossing_check._xy(point) for point in points]
    return result if all(point is not None for point in result) else None


def _polygon(points):
    coords = _coords(points, 3)
    if coords is None:
        return sh.Polygon()
    shape = sh.Polygon(coords)
    return shape if shape.is_valid and shape.area > 1.e-8 else sh.Polygon()


def _line(points):
    coords = _coords(points, 2)
    return sh.LineString(coords) if coords is not None else sh.LineString()


def _rings(geometry):
    return [[[round(x,3),round(y,3)] for x,y in ring] for ring in crossing_check._rings(geometry)]


def _union(items):
    return sh.union_all([item for item in items if not item.is_empty])


def _ground_faces(street, role, faces, color=None):
    if not isinstance(faces, (list, tuple)):
        return []
    skip = set()
    for row in street.get('supported_outputs') or ():
        if (isinstance(row, dict) and row.get('role') == role and row.get('color') == color
                and row.get('support') not in (None, 'ground')):
            first, count = row.get('start'), row.get('count')
            if type(first) is int and type(count) is int and first >= 0 and count > 0:
                skip.update(range(first, min(first+count, len(faces))))
    return (face for index, face in enumerate(faces) if index not in skip)


def _locked(model, street):
    result = {ident for ident, ref in (street.get('references') or {}).items() if isinstance(ref, dict) and 'edit' in ref}
    for row in model.get('mobilityCorrections') or ():
        if isinstance(row, dict) and row.get('id') is not None:
            result.add(str(row['id']))
    return result


def _position(x, y, origin):
    x, y = _number(x), _number(y)
    if origin is not None and x is not None and y is not None:
        return round(x-origin[0], 4), round(y-origin[1], 4)
    return None, None


def _lane_rows(street, origin, source):
    rows = []
    for index, item in enumerate(street.get('lane_audit') or ()):
        if not isinstance(item, (list, tuple)) or len(item) < 7:
            continue
        a,b = map(str,item[:2])
        x,y = _position(*item[2:4],origin)
        before,after = map(_number,item[4:6])
        spot = sh.Point(x,y).buffer(10.) if x is not None else sh.Polygon()
        local_a,local_b = [source.get(char,sh.LineString()).intersection(spot) for char in (a,b)]
        source_gap = None if local_a.is_empty or local_b.is_empty else round(local_a.distance(local_b),4)
        status = 'held' if after is None else ('review' if after < lane_spacing.MIN_PITCH else 'recorded')
        rows.append(dict(id=f'{a}/{b}/{index}', a=a,b=b,x=x,y=y,before=before,after=after,sourceGap=source_gap,
                         generatedGap=None,generatedStatus='판정 불가',status=status,reason=str(item[6]),
                         evidence='생성 감사표의 전후 수치 · 최종 도색 면의 원본 ID 대응은 판정 불가'))
    return rows


class _Spatial:
    def __init__(self, geometries):
        self.tree = sh.STRtree([shape for shape in geometries if not shape.is_empty])

    def near(self, window):
        return self.tree.geometries[self.tree.query(window,predicate='intersects')]

    def coverage(self, window):
        return sh.union_all(self.near(window)).intersection(window)


@dataclass
class _Neighborhood:
    road: object
    hazards: object
    crossings: object
    paint: object
    stop: object
    uturn: object
    centre: object
    layers: dict
    has_stop_source: bool
    has_stop_hint: bool
    omitted_paint: int


def _physical_water(model):
    areas = []
    for entry in (model.get('hydro') or {}).get('surfaces') or ():
        if not isinstance(entry,dict) or not entry.get('loops'):
            continue
        rings = [_polygon(ring) for ring in entry['loops']]
        exterior,holes = rings[0],rings[1:]
        if not exterior.is_empty:
            areas.append(exterior.difference(_union(holes)))
    return areas


def _building(loops):
    exterior = _polygon(loops[0])
    return exterior.difference(_union(_polygon(ring) for ring in loops[1:]))


class _Review:
    def __init__(self, model, street):
        self.street = street
        self.selected = model.get('elements')
        self.groups = street.get('bars_xy') or {}
        merged = [(ident,_union(_polygon(bar) for bar in bars)) for ident,bars in self.groups.items()
                  if isinstance(bars,(list,tuple))]
        self.cross_ids = [ident for ident,shape in merged if not shape.is_empty]
        self.crossings = _Spatial(shape for _,shape in merged)
        self.walk, self.walk_keys = crossing_check._walk_tree(street,[])
        detail = model.get('detail') or {}
        self.source = []
        for index,row in enumerate(detail.get('markings') or ()):
            if not isinstance(row,(list,tuple)) or len(row) < 2:
                continue
            kind,geometry = str(row[0]),_line(row[1])
            if geometry.length <= .05:
                continue
            ids = detail.get('marking_ids') or []
            ident, authoritative = (str(ids[index]), True) if index < len(ids) and ids[index] else (f'검토선 {index+1}',False)
            self.source.append((ident,kind,geometry,authoritative))
        self.source_lines = sh.STRtree([line for _,_,line,_ in self.source])
        source_parts = defaultdict(list)
        for ident,_,line,authoritative in self.source:
            if authoritative:
                source_parts[ident].append(line)
        self.source_by_id = {ident:_union(parts) for ident,parts in source_parts.items()}
        self.road = _Spatial([*(_polygon(row[2]) for row in model.get('parcels') or ()
                                if isinstance(row,(list,tuple)) and len(row)>2 and row[1] is True),
                              *(_polygon(ring) for ring in (detail.get('lines') or {}).get('차도',[]))])
        obstacles = [*(_building(entry['loops']) for entry in model.get('buildings') or ()
                       if isinstance(entry,dict) and entry.get('loops')),
                     *(_polygon(entry.get('rim')) for entry in model.get('underpasses') or () if isinstance(entry,dict)),
                     *_physical_water(model)]
        furniture = street.get('furniture') or {}
        for role, data in (('guards',furniture.get('guards',[])),('median',detail.get('median',[]))):
            obstacles.extend(_line(line).buffer(.15) for line in _ground_faces(street,role,data))
        self.obstacles = _Spatial(obstacles)
        self.paint = {}
        for color in ('white','yellow','blue'):
            hd = (street.get('mark_hd') or {}).get(color,[])
            rule = (street.get('mark_rule') or {}).get(color,[])
            self.paint[color] = _Spatial(_polygon(face) for role,faces in (('mark_hd',hd),('mark_rule',rule))
                                         for face in _ground_faces(street,role,faces,color))

    def active(self, role):
        return not isinstance(self.selected,(list,tuple)) or role in self.selected

    def local(self, window, original, axis, ident):
        road = self.road.coverage(window)
        hazard = self.obstacles.coverage(window)
        neighboring = self.crossings.tree.query(window,predicate='intersects')
        other = sh.union_all([self.crossings.tree.geometries[i] for i in neighboring if self.cross_ids[i]!=ident])
        crossings = sh.union_all(self.crossings.tree.geometries[neighboring])
        white = self.paint['white'].coverage(window).difference(crossings.buffer(.005))
        made = _union([white,self.paint['yellow'].coverage(window),self.paint['blue'].coverage(window)])
        source = [(self.source[i][1],self.source[i][2].intersection(window)) for i in self.source_lines.query(window,predicate='intersects')]
        roles = defaultdict(list)
        for kind,line in source:
            roles[kind].append(line)
        # Existing white meshes lack source IDs and types. A stop-like outline is only a planar hint.
        likely = []
        if self.active('stop') and not roles['530']:
            for part in crossing_check._polygons(white):
                outline = sh.get_coordinates(part.minimum_rotated_rectangle)
                if len(outline) != 5:
                    continue
                vectors = np.diff(outline,axis=0)
                lengths = np.linalg.norm(vectors,axis=1)
                length = lengths.max()
                width = lengths.min()
                if .34 <= width <= .60 and 1.2 <= length and abs(vectors[lengths.argmax()] @ axis) >= .85*length:
                    likely.append(part)
        stop = _union(roles['530'] or likely) if self.active('stop') else sh.Polygon()
        uturn = _union(roles['502']) if self.active('uturn') else sh.Polygon()
        centre = _union(roles['501']) if self.active('centre') else sh.Polygon()
        lines = []
        for _,geometry in source:
            for line in sh.get_parts(geometry):
                if line.geom_type == 'LineString':
                    lines.append([[round(x,3),round(y,3)] for x,y in line.simplify(.025).coords])
        rendered = sorted(crossing_check._polygons(made),key=original.distance)
        hidden = max(0,len(rendered)-DISPLAY_PAINT_LIMIT)
        walk = sh.union_all(self.walk.geometries[self.walk.query(window,predicate='intersects')]).intersection(window)
        layers = dict(roads=_rings(road),hazards=_rings(_union([hazard,other])),
                      walk=_rings(walk.simplify(.025)),sourceLines=lines,generatedMarks=[ring for part in rendered[:DISPLAY_PAINT_LIMIT]
                                                       for ring in _rings(part.simplify(.025))])
        return _Neighborhood(road,hazard,other,made,stop,uturn,centre,layers,bool(roles['530']),bool(likely),hidden)

    def paint_rows(self, origin):
        rows = []
        for index,row in enumerate(self.street.get('paint_audit') or ()):
            if isinstance(row,(list,tuple)) and len(row)>=4:
                x,y = _position(*row[1:3],origin)
                rows.append(dict(id=f'로그 {index+1}',role=str(row[0]),x=x,y=y,status='recorded',
                                 reason=str(row[3]),coverage=None,evidence='생성 감사 로그 · 원본 도형 ID 미기록'))
        for ident,kind,line,authoritative in self.source:
            role = elements.line_key(kind)
            if not self.active(role):
                continue
            if kind in ('501','503','515','530','502'):
                colors = ('yellow',) if kind=='501' else ('white',) if kind in ('503','530','502') else ('white','yellow')
                window = line.buffer(.25,cap_style='flat')
                patches = _union(self.paint[color].coverage(window) for color in colors)
                if 'white' in colors:
                    patches = patches.difference(sh.union_all(self.crossings.near(window)).buffer(.005))
                coverage = round(min(1.,line.intersection(patches.buffer(.18)).length/line.length),3)
                center = line.interpolate(.5, normalized=True)
                rows.append(dict(id=ident,role=role,x=round(center.x,4),y=round(center.y,4),status='held',
                                 reason='최종 면의 개별 원본 대응 판정 불가',coverage=coverage,
                                 evidence='원본 검토선 위 0.18m 근접 투영 비율 · 점선 공백과 다른 도색의 근접 가능성',
                                 sourceId=ident if authoritative else None))
        for role in ('centre','lane_lines','stop','uturn'):
            if self.active(role) and not any(r.get('coverage') is not None and r['role']==role for r in rows):
                rows.append(dict(id=f'자료/{role}',role=role,x=None,y=None,status='held',coverage=None,
                                 reason='원본 선의 유형별 도형·ID 미보존으로 대응 판정 불가',evidence='생성 건수와 원본 검토선은 별개'))
        return rows


def _metrics(polys, hits, local, pedestrian, source):
    shape = _union(polys)
    ends = (pedestrian or {}).get('ends',[])
    height = [_number(end.get('heightDelta')) for end in ends]
    widths = [_number(end.get('width')) for end in ends]
    gaps = [_number(end.get('gap')) for end in ends]
    depths = [_number(end.get('depth')) for end in ends]
    full = [width is not None and width>=BAND and gap is not None and gap<=crossing_check.MAX_GAP
            and depth is not None and depth>=crossing_check.MIN_RUN for width,gap,depth in zip(widths,gaps,depths)]
    clearances = {}
    for name, geometry in [('stopGap',local.stop),('uturnGap',local.uturn),('centreGap',local.centre)]:
        clearances[name] = None if geometry.is_empty else round(shape.distance(geometry),4)
    return dict(landingHits=sum(crossing_check._passing(n) for e in hits for n in e),
                landingByEnd=[sum(crossing_check._passing(n) for n in e) for e in hits],
                centerGaps=[None if e[1] is None else round(e[1],4) for e in hits],
                offRoadArea=None if local.road.is_empty else round(shape.difference(local.road).area,4),
                outsideSourceArea=None if source.is_empty else round(shape.difference(source).area,4),
                hardOverlapArea=round(shape.intersection(local.hazards).area,4),
                crossingOverlapArea=round(shape.intersection(local.crossings).area,4),
                markOverlapArea=round(shape.intersection(local.paint).area,4),
                widths=widths,fullBandByEnd=full,walkGaps=gaps,depths=depths,
                pedestrianByEnd=[str(end.get('status','unknown')) for end in ends],
                supportByEnd=[end.get('support') for end in ends],
                pedestrianObstacles=[sorted({str(item.get('id') or item.get('kind') or '장애물') for item in end.get('obstacles',[])
                                             if isinstance(item,dict)}) for end in ends],
                heightKnown=len(height)==2 and all(v is not None for v in height),
                heightDeltas=height,**clearances)


def _comparison(before, after):
    for key in ('offRoadArea','hardOverlapArea','crossingOverlapArea','markOverlapArea'):
        if before[key] is not None and after[key] is not None and after[key] > before[key]+METRIC_TOLERANCE:
            return False,'도로 밖 또는 기존 시설·도색과의 겹침이 증가'
    if any(new<old for old,new in zip(before['landingByEnd'],after['landingByEnd'])):
        return False,'한쪽 끝의 접속 측선이 악화'
    if any(old and not new for old,new in zip(before['fullBandByEnd'],after['fullBandByEnd'])):
        return False,'기존에 기준을 충족한 한쪽 끝의 연속 보도 띠가 미달'
    for key in ('stopGap','uturnGap'):
        if before[key] is not None and after[key] is not None and after[key]+.10<before[key]:
            return False,'정지선 또는 유턴 표시와 더 가까워짐'
    for old,new in zip(before['widths'],after['widths']):
        if old is not None and (new is None or new+.10<old):
            return False,'한쪽 끝의 연속 보도 폭이 좁아지거나 미확인'
    if before['heightKnown'] and after['heightKnown'] and any(abs(new)>abs(old)+.05 for old,new in zip(before['heightDeltas'],after['heightDeltas'])):
        return False,'한쪽 끝의 높이차가 증가'
    if any(set(new)-set(old) for old,new in zip(before['pedestrianObstacles'],after['pedestrianObstacles'])):
        return False,'이동 후 보행 접속부에 새 장애물 검토 대상이 발생'
    if any(old and new and old!=new for old,new in zip(before['supportByEnd'],after['supportByEnd'])):
        return False,'한쪽 끝이 다른 지지면으로 이동'
    if any(new and not old for old,new in zip(before['fullBandByEnd'],after['fullBandByEnd'])):
        return True,'연속 1.20m 보도 띠 기준을 충족하는 끝 증가'
    if any(old is not None and new is not None and new>old+.20 for old,new in zip(before['widths'],after['widths'])):
        return True,'연속 보도 폭 개선'
    if after['landingHits']>before['landingHits']:
        return True,'좌·중앙·우 측선 일부 개선 · 연속 띠 개선 미확인'
    return False,'0.30·0.60m 이동에서 접속 개선 근거 부족'


def _candidate(review, bars, axis, local, before, reviewer, row, source):
    rejected = Counter()
    options = []
    for distance in SHIFT_METRES:
        offset = np.array([-axis[1],axis[0]])*distance
        shifted = [translate(poly,*offset) for poly in bars]
        xy = [sh.get_coordinates(poly)[:4].tolist() for poly in shifted]
        a,b = [np.asarray(poly.centroid.coords[0]) for poly in (shifted[0],shifted[-1])]
        hits = [crossing_check._analyze_end(label,point,direction,shifted,review.walk,review.walk_keys,('자료 부족',None))['hits']
                for label,point,direction in [('A',a,-axis),('B',b,axis)]]
        ped = reviewer.measure(row['id'],xy) if reviewer is not None else None
        after = _metrics(shifted,hits,local,ped,source)
        improved, reason = _comparison(before,after)
        info = dict(bars=_rings(_union(shifted)),shift=offset.round(4).tolist(),metrics=after,
                    ends=[dict(side=side,x=round(float(point[0]),4),y=round(float(point[1]),4))
                          for side,point in [('A',a),('B',b)]],status='held',reason=reason,improved=improved)
        if improved:
            info['reason'] = '평면 개선 · ' + info['reason']
            missing = []
            if after['offRoadArea'] is None or after['offRoadArea'] > METRIC_TOLERANCE:
                missing.append('차도 외곽 근거 부족 또는 차도 밖 포함')
            if after['outsideSourceArea'] is None:
                missing.append('정밀 횡단 원본 외곽 미확인')
            elif after['outsideSourceArea'] > before['outsideSourceArea'] + METRIC_TOLERANCE:
                missing.append('원본 횡단 외곽을 벗어나는 면적이 증가')
            if after['hardOverlapArea'] > METRIC_TOLERANCE or after['crossingOverlapArea'] > METRIC_TOLERANCE:
                missing.append('시설·인접 횡단과 중첩')
            if after['fullBandByEnd'] != [True,True]:
                missing.append('양끝 연속 보도 띠 기준 미충족 또는 미확인')
            if not before['heightKnown'] or not after['heightKnown']:
                missing.append('원본·후보 양끝 높이 검증 부족')
            if after['pedestrianByEnd'] != ['candidate','candidate'] or any(after['pedestrianObstacles']):
                missing.append('보도 지지면·높이 또는 보행 장애물 추가 확인')
            if (review.active('stop') and not local.has_stop_source) or (review.active('uturn') and after['uturnGap'] is None):
                missing.append('정지선·회전 구간 추가 확인')
            if missing:
                info['reason'] += ' · ' + ' · '.join(missing)
            else:
                info['status'] = 'review'
            options.append(info)
        else:
            rejected[reason] += 1
    if options:
        best = max(options,key=lambda candidate:(candidate['status']=='review',candidate['metrics']['landingHits'],
                                                sum(n or 0. for n in candidate['metrics']['widths']),
                                                -math.hypot(*candidate['shift'])))
        return best,best['reason']
    return None,' · '.join(f'{reason} {count}안' for reason,count in rejected.items())


def analyze(model, crossings, pedestrian, *, reviewer=None):
    """Compare generated geometry and constrained review alternatives, without writing."""
    street = model.get('streets') or {}
    if not isinstance(street,dict):
        street = {}
    origin = crossing_check._xy(model.get('origin'))
    review = _Review(model,street)
    locked = _locked(model,street)
    lane_rows = _lane_rows(street,origin,review.source_by_id)
    paint_rows = review.paint_rows(origin)
    ped_rows = {row['id']:row for row in (pedestrian or {}).get('rows',[]) if isinstance(row,dict) and 'id' in row}
    if reviewer is None and review.active('walk') and review.active('crosswalk'):
        reviewer = Reviewer(model)
    lane_points = [sh.Point(item['x'],item['y']) for item in lane_rows if item['x'] is not None]
    lane_tree = sh.STRtree(lane_points)
    rows = []
    crossing_rows = (crossings or {}).get('rows',[]) if review.active('crosswalk') else []
    for row in sorted(crossing_rows,key=lambda item:item['level']):
        ident = row['id']
        raw = review.groups.get(ident,[])
        bars = [_polygon(bar) for bar in raw] if isinstance(raw,(list,tuple)) else []
        base = dict(id=ident,x=row['x'],y=row['y'],level=row['level'],candidate=None,layers={},findings=[],
                    sourceFindings=[],reviewRequired=False)
        if len(bars)<2 or any(bar.is_empty for bar in bars):
            rows.append(dict(base,status='locked' if ident in locked else 'held',reason='보정 기록 잠금' if ident in locked else '횡단 막대 자료 부족',original=dict(bars=[],metrics={})))
            continue
        original = _union(bars)
        axis = np.subtract(bars[-1].centroid.coords[0],bars[0].centroid.coords[0])
        distance = np.linalg.norm(axis)
        if distance < 1.:
            rows.append(dict(base,status='held',reason='횡단 방향 자료 부족',original=dict(bars=_rings(original),metrics={})))
            continue
        axis /= distance
        window = sh.box(*original.buffer(6.).bounds)
        local = review.local(window,original,axis,ident)
        reference = (street.get('references') or {}).get(ident) or {}
        source = _union(_polygon(ring) for ring in reference.get('rings',[]))
        metrics = _metrics(bars,[end['hits'] for end in row['ends']],local,ped_rows.get(ident),source)
        base.update(original=dict(bars=_rings(original),metrics=metrics,
                                  ends=[dict(side=end['side'],x=end.get('x'),y=end.get('y')) for end in row['ends']]),layers=local.layers)
        base['original']['sourceBars'] = _rings(source)
        if local.has_stop_source or local.has_stop_hint:
            base['sourceFindings'].append('원본 정지선 검토선' if local.has_stop_source else '정지선 유사 형상 · ID 미확인')
        if local.omitted_paint:
            base['sourceFindings'].append(f'도식 도색 {local.omitted_paint}개 생략 · 거리·면적에는 전체 반영')
        if metrics['offRoadArea'] is None:
            base['sourceFindings'].append('인근 차도 외곽 확인 불가')
        elif metrics['offRoadArea'] > METRIC_TOLERANCE:
            base['findings'].append('지적·정밀 차도 외곽과 평면 차이')
        if metrics['hardOverlapArea'] > METRIC_TOLERANCE:
            base['findings'].append('보호 영역·시설과 평면 중첩')
        if metrics['crossingOverlapArea'] > METRIC_TOLERANCE:
            base['findings'].append('인접 횡단과 평면 중첩')
        if metrics['markOverlapArea'] > METRIC_TOLERANCE:
            base['findings'].append('현재 도색 면과 평면 중첩')
        if metrics['stopGap'] is not None and metrics['stopGap']<1.:
            base['findings'].append('정지선 또는 유사 도색까지 1m 미만 · 좌표 검토')
        if not metrics['heightKnown']:
            base['sourceFindings'].append('양끝 높이 근거 미확인')
        nearby = lane_tree.query(original,predicate='dwithin',distance=6.)
        if len(nearby):
            base['sourceFindings'].append(f'6m 안 기존 차로 간격 검토점 {len(nearby)}곳 · 유형별 최종 면 대응 미확인')
        base['reviewRequired'] = bool(base['findings'])
        if ident in locked:
            rows.append(dict(base,status='locked',reason='수동 보정 적용 또는 잠금 항목'))
        elif row['level'] == 4 or not review.active('walk'):
            rows.append(dict(base,status='held',reason='최종 보도 또는 기존 판정 자료 부족'))
        elif row['level'] < 3:
            alternative,reason = _candidate(review,bars,axis,local,metrics,reviewer,row,source)
            rows.append(dict(base,status=alternative['status'] if alternative else 'held',reason=reason,candidate=alternative))
        else:
            status = 'review' if base['reviewRequired'] else 'kept'
            rows.append(dict(base,status=status,reason='현재 배치의 접속·겹침 기록 유지'))
    warnings = ['노면의 선 유형·원본 ID와 최종 면의 개별 대응을 확인할 수 없는 항목은 판정을 보류했습니다.']
    if not review.active('crosswalk'):
        warnings.append('횡단보도 생성 꺼짐')
    summary = dict(Counter(row['status'] for row in rows))
    stored_counts = street.get('marking_pieces') or {}
    source_counts = Counter(elements.line_key(kind) for _,kind,_,_ in review.source)
    roles = ('centre','lane_lines','stop','uturn')
    mark_counts = {role:dict(enabled=review.active(role),sourceSections=source_counts[role] or None,
                             generatedPieces=stored_counts.get(role)) for role in roles}
    summary.update(total=len(rows),alternatives=sum(row['candidate'] is not None for row in rows),
                   laneAudit=len(lane_rows),paintReview=len(paint_rows),marks=mark_counts)
    return dict(rows=rows,laneRows=lane_rows,paintRows=paint_rows,summary=summary,warnings=warnings)

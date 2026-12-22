"""Read the exported DXF and saved/reopened SketchUp evidence before publish."""
from collections import Counter

from .auto_history import fingerprint


def _point(value):
    return tuple(round(float(item),4) for item in value)


def _ring(vertices):
    return tuple(_point(p) for p in vertices)


def _face(points):
    ring = _ring(points)
    if len(ring)==4 and ring[-1]==ring[-2]:
        ring = ring[:3]
    return min(ring[index:]+ring[:index] for index in range(len(ring)))


def _support(entity):
    return tuple(tag.value for tag in entity.get_xdata('SITEPLAN_SITE')) if entity.has_xdata('SITEPLAN_SITE') else ()


def _entity(entity):
    kind = entity.dxftype()
    v = entity.dxf
    if kind=='3DFACE':
        return _face([v.vtx0,v.vtx1,v.vtx2,v.vtx3])
    if kind=='POLYLINE':
        return (_ring(vertex.dxf.location for vertex in entity.vertices),bool(entity.is_closed))
    if kind=='LINE':
        return _ring([v.start,v.end])
    if kind=='POINT':
        return _point(v.location)
    if kind=='CIRCLE':
        return (_point(v.center),round(v.radius,4))
    if kind=='TEXT':
        return (v.text,_point(v.insert),round(v.height,4))
    raise ValueError(f'3D DXF의 검사 미지원 객체 {kind}')


def dxf(folder, data, *, compare_paint=True):
    import ezdxf
    from .export_cad import ground_paint

    doc = ezdxf.readfile(folder/'대지지형_3D.dxf')
    if doc.units!=4:
        raise ValueError('3D DXF 단위가 밀리미터가 아닙니다.')
    east,north,z = data['origin']
    x0,y0 = data['cadOrigin']
    def locate(p):
        return ((p[0]+east-x0)*1000,(p[1]+north-y0)*1000,(p[2]+z)*1000)
    expected = Counter((layer,_face(locate(p) for p in face)) for layer,_,faces in ground_paint(data.get('streets') or {})
                       for face in faces) if compare_paint else Counter()
    actual = Counter()
    preserved = Counter()
    site = Counter()
    disabled = set()
    if data.get('elements') is not None:
        for option,layers in [('decks',('ELEVATED_EST','ELEVATED_MARK','ELEVATED_WALK','ELEVATED_GUARD')),
                              ('underpass',('UNDERPASS_RAMP','UNDERPASS_WALL','UNDERPASS_PORTAL','UNDERPASS_ROAD','UNDERPASS_LINING')),
                              ('water_surface',('WATER_SURFACE','WATER_BANK_JOIN')),('water_shore',('WATER_SHORE',))]:
            if option not in data['elements']:
                disabled.update(layers)
    for entity in doc.modelspace():
        layer = entity.dxf.layer
        shape = _entity(entity)
        support = _support(entity)
        if layer in disabled:
            raise ValueError(f'꺼진 요소가 3D DXF에 있습니다 ({layer}).')
        if layer.startswith('AUTO_PAINT_'):
            if entity.dxftype()!='3DFACE' or support!=('ground','paint'):
                raise ValueError('파생 도색의 DXF 지지면 또는 면 유형이 잘못됐습니다.')
            actual[layer,shape] += 1
        else:
            preserved[layer,entity.dxftype(),support,shape] += 1
            if layer=='SITE_BOUNDARY':
                site[shape] += 1
    if actual!=expected:
        raise ValueError('저장한 3D DXF 파생 도색 좌표 또는 면 수가 입력과 다릅니다.')
    if site!=Counter((_ring(locate(p) for p in line[:-1]),True) for line in data['site']):
        raise ValueError('3D DXF 사업지 경계 또는 원점 좌표가 입력과 다릅니다.')
    layers = sorted((layer.dxf.name,layer.dxf.color,layer.dxf.linetype,layer.is_frozen()) for layer in doc.layers
                    if not layer.dxf.name.startswith('AUTO_PAINT_'))
    return dict(preserved=fingerprint(sorted((str(key),value) for key,value in preserved.items())),
                paint=fingerprint(sorted(str(key) for key in actual)),layers=fingerprint(layers),paintFaces=sum(actual.values()))


def final_dxf(folder,data,evidence):
    import ezdxf

    target = folder/'대지지형_3D.dxf'
    doc = ezdxf.readfile(target)
    space = doc.modelspace()
    for entity in list(space):
        if entity.dxf.layer.startswith('AUTO_PAINT_'):
            space.delete_entity(entity)
    for layer in list(doc.layers):
        if layer.dxf.name.startswith('AUTO_PAINT_'):
            doc.layers.remove(layer.dxf.name)
    doc.saveas(target)
    final = dxf(folder,data,compare_paint=False)
    if final['preserved']!=evidence['preserved'] or final['layers']!=evidence['layers']:
        raise ValueError('정식 DXF에서 필수 좌표 또는 레이어가 달라졌습니다.')


def native(built, reopened, data):
    for report in (built,reopened):
        if (report.get('origin')!=data['origin'] or not isinstance(report.get('autoGeometry'),dict)
                or report['autoGeometry'].get('units')!=4 or report['autoGeometry'].get('cadOrigin')!=data['cadOrigin']
                or report['autoGeometry'].get('elements')!=data.get('elements')
                or report.get('solid')!=len(data['buildings']) or report.get('triangles')!=len(data['triangles'])):
            raise ValueError('SketchUp 원점·단위·요소 선택 또는 필수 지형·건물 검증 실패')
    fields = ('groups','water','supports','solid','triangles','autoGeometry','streets')
    snapshots = [{name:report.get(name) for name in fields} for report in (built,reopened)]
    if snapshots[0]!=snapshots[1]:
        raise ValueError('SketchUp 저장과 재열기 사이에 모델 증거가 달라졌습니다.')
    evidence = snapshots[1]
    evidence['streets'] = {key:value for key,value in (evidence['streets'] or {}).items() if key!='23'}
    return evidence


def compare(before, after, count):
    if before['skp']!=after['skp']:
        raise ValueError('원본과 후보의 SKP 도색·재질·지지면 또는 필수 형상이 다릅니다.')
    for key in ('preserved','paint','layers'):
        if before['dxf'][key]!=after['dxf'][key]:
            raise ValueError('원본과 후보의 DXF 형상·레이어·유효 좌표가 다릅니다.')
    if before['dxf']['paintFaces']-after['dxf']['paintFaces']!=count:
        raise ValueError('DXF의 제거 수량이 승인된 중복 면 수와 다릅니다.')


def cost(full, balanced, plan):
    """Require identical protected geometry and individual placement identities."""
    for key in ('origin','buildings','solid','triangles','site_area_m2','groups','water','supports'):
        if full.get(key)!=balanced.get(key):
            raise ValueError(f'SketchUp 보호 객체 읽기 결과 불일치 ({key})')
    previous = full['costGeometry']
    candidate = balanced['costGeometry']
    if previous.get('protected')!=candidate.get('protected'):
        raise ValueError('상세 대비 지형·건물·보호 그룹의 실제 외곽이 달라졌습니다.')
    merged_faces = _cost_surfaces(previous,candidate,len(plan.get('merges') or ()))
    selections = plan.get('repetitions') or {}
    for name,first in previous['placed'].items():
        following = candidate['placed'][name]
        if first['count']!=following['count']:
            raise ValueError(f'배치 개수 누락 ({name})')
        chosen = set(selections.get(name,[]))
        if not chosen.issubset({row[0] for row in first['rows']}):
            raise ValueError(f'존재하지 않는 반복물 배치 지시 ({name})')
        for a,b in zip(first['rows'],following['rows']):
            slot,_,transform,support,material,bounds,faces = a
            if b[:5]!=[slot,slot in chosen,transform,support,material]:
                raise ValueError(f'배치 좌표·방향·재질 또는 선택 인덱스 불일치 ({name} {slot})')
            actual = b[5]
            if slot not in chosen and actual!=bounds:
                raise ValueError(f'상세 보호 객체의 외곽 불일치 ({name} {slot})')
            if slot in chosen:
                expected = 8 if name=='lights' else 12
                if b[6]!=expected or b[6]>=faces:
                    raise ValueError(f'원거리 반복물 정의의 면 수 불일치 ({name} {slot})')
                tolerance = (.003,.065,.003)*2 if name=='lights' else (.003,)*6
                if any(abs(x-y)>limit for x,y,limit in zip(bounds,actual,tolerance)):
                    raise ValueError(f'원거리 반복물 정의의 외곽 불일치 ({name} {slot})')
    return merged_faces


def _cost_surfaces(previous,candidate,merges):
    a_surfaces,b_surfaces = previous.get('surfaces',[]),candidate.get('surfaces',[])
    if [key for key,_ in a_surfaces]!=[key for key,_ in b_surfaces]:
        raise ValueError('보도·연석 또는 도색의 실제 재질·지지면이 달라졌습니다.')
    removed = 0
    for (_,a),(_,b) in zip(a_surfaces,b_surfaces):
        removed += a[0]-b[0]
        scales = (.002,.002,.002,.002,.005,.02,.02,.02,.2,.2,.2)
        if any(abs(x-y)>max(limit,abs(x)*.000001) for x,y,limit in zip(a[1:],b[1:],scales)):
            raise ValueError('보도·연석·도색의 실제 면적, 투영 면적 또는 외곽 경계가 달라졌습니다.')
    if abs(removed-merges)>max(3,merges*.025):
        raise ValueError(f'예정 병합 {merges}개와 실제 면 감소 {removed}개의 차이가 허용값을 넘습니다.')
    return removed


def cost_reopen(built,reopened):
    first,second = [report.get('costGeometry') for report in (built,reopened)]
    if not first or not second:
        raise ValueError('SKP 실제 저장·재열기 비용 계측 자료가 없습니다.')
    for key in ('definitionFaces','definitionEdges','expandedFaces','expandedEdges','placed','protected'):
        if first[key]!=second[key]:
            raise ValueError(f'SKP 저장·재열기 사이에 비용 또는 보호 객체가 달라졌습니다 ({key}).')
    if _cost_surfaces(first,second,0):
        raise ValueError('SKP 저장·재열기 사이에 보도·도색 면 수가 달라졌습니다.')

"""Provenance of the principal quantity, independent of display materials.

The quantity is height for buildings, placement for fixtures, geometry for civil
features.  An administrative record is not a claim of survey-grade accuracy.
"""
from . import bodies as b

LEVELS={'record':('등록 자료','1C9568'),'derived':('자료 보간·가공','3279CE'),
        'estimate':('규칙 추정','ED911E'),'review':('확인 필요','D04B53')}


def building(row):
    if row.get('clipped') or row.get('review') or not row.get('height'):
        return 'review'
    if row.get('estimated'):
        return 'estimate'
    return 'record'


def civil(row, data):
    layer=row['layer']
    if layer in b.GROUND or layer==b.EXTRACT:
        return 'review' if data.get('flat') or data.get('regional') else 'derived'
    if layer==b.BORDER:
        return 'derived'
    if layer==b.PAINT:
        return 'derived' if row.get('role')=='mark_hd' else 'estimate'
    if layer==b.WALK:
        return 'estimate' if '폭원 규칙' in row['name'] else 'derived'
    if layer in (b.PIER,b.PARAPET) or (layer==b.DECK and row.get('name')=='교량 상판 · 지정 두께'):
        return 'derived'
    if layer in (b.FENCE,b.BUMP,b.MEDIAN):
        return 'derived'
    if layer==b.WATER:
        matching=next((r for r in data.get('hydro',{}).get('surfaces',[]) if r.get('id')==row['support']),{})
        if matching.get('heightEl') is None:
            return 'review'
        return 'derived' if '관측' in str(matching.get('heightBasis','')) else 'estimate'
    if layer in (b.SKIRT,b.DECK,b.UNDER):
        return 'estimate'
    return 'review'


def metadata(level, inferred=False):
    return dict(confidence=level, inferred='1' if inferred or level=='estimate' else '0')


def describe(model):
    buildings=model.get('buildings',[])
    classified=[building(b) for b in buildings]
    total=len(classified)
    records=classified.count('record')
    review=classified.count('review')
    return [f'건물 높이 · 등록 {records:,}동, 층수 추정 {classified.count("estimate"):,}동, 확인 필요 {review:,}동 / 총 {total:,}동',
            '신뢰도 색상 · 녹색 등록 자료, 파랑 자료 보간·가공, 주황 규칙 추정, 빨강 확인 필요',
            '건물은 높이, 수목·등주는 위치, 도로 시설과 지형은 형상 근거를 표시합니다. 등록 위치가 치수의 실측을 뜻하지 않습니다.',
            '잘린 건물과 주소 불일치 건물은 확인을 우선합니다. 추정 숨김은 이 중 층수 추정도 감춥니다.']


def spot_check(data):
    # Internal consistency, not a separate ground-truth survey.
    from .terrain_index import Tin
    import shapely as sh
    rows=data.get('spots') or []
    if not rows or not data.get('triangles') or data.get('flat'):
        return []
    water=[sh.Polygon(r['loops'][0],r['loops'][1:]) for r in data.get('hydro',{}).get('surfaces',[])
           if r.get('loops') and r.get('heightEl') is not None]
    tin=Tin(data)
    result=[]
    for x,y,z in rows:
        wet=any(w.covers(sh.Point(x,y)) for w in water)
        h=None if wet else tin.sample([x,y])
        delta=None if h is None else round(h-z,4)
        flag='수면 제외' if wet else ('지형 밖' if delta is None else '확인 필요' if abs(delta)>.05 else '일치')
        result.append(dict(x=x,y=y,spotEl=round(z+data['origin'][2],4),differenceM=delta,status=flag))
    return result

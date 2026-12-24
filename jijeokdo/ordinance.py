# -*- coding: utf-8 -*-
"""지자체 조례 표. 토지이음에서 본 값을 한 번만 적어두면 같은 지자체에서 재사용된다.

두 가지를 담는다.
  - 용도지역별 건폐율·용적률
  - **대지안의 공지** (건축선 / 인접대지경계선). 자동은 토지이음 건축 조례 별표,
    직접 선택은 사용자가 등록한 조례 표를 쓴다.

지자체 이름은 줄임말도 맞춘다: '서울시'로 등록해도 주소의 '서울특별시'에 걸린다
(2026-10-06 — 그 전에는 글자 그대로 들어 있어야만 맞아서 연동이 안 되는 것처럼 보였다).
"""
import math, os, re, yaml
from http.client import HTTPException

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _path():
    """조례 표 위치. 정식 설치에서는 도구 폴더의 config(버전을 바꿔도 남는다)."""
    from . import config_dir
    return os.path.join(config_dir(), '조례.yaml')
SETBACK_KEY = '대지안의공지'

# 광역 지자체 이름의 여러 표기를 한 가지로. 주소와 등록 이름 양쪽에 똑같이 적용한다.
_METRO = r'(서울|부산|대구|인천|광주|대전|울산|세종)(특별자치시|특별시|광역시|시)?'
_PROV = {'경기도': '경기', '강원도': '강원', '강원특별자치도': '강원',
         '충청북도': '충북', '충청남도': '충남', '전라북도': '전북', '전북특별자치도': '전북',
         '전라남도': '전남', '경상북도': '경북', '경상남도': '경남',
         '제주도': '제주', '제주특별자치도': '제주'}


def norm(s):
    """'서울특별시 강동구' → '서울 강동구'. 비교할 때만 쓴다(저장 이름은 그대로)."""
    out = []
    for t in (s or '').split():
        m = re.fullmatch(_METRO, t)
        if m:
            t = m.group(1)
        t = _PROV.get(t, t)
        out.append(t)
    return ' '.join(out)


def load(path=None):
    p = path or _path()
    if not os.path.exists(p):
        return {}
    with open(p, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def match_key(addr, d=None, path=None):
    """주소에 들어 있는 등록 지자체 중 가장 구체적인 것(이름이 긴 것)."""
    d = load(path) if d is None else d
    a = ' ' + norm(addr) + ' '
    keys = sorted(d.keys(), key=lambda k: len(norm(k)), reverse=True)
    for key in keys:                       # 낱말 단위로 (서울시 = 서울특별시)
        k = norm(key)
        if k and (' ' + k + ' ') in a:
            return key
    for key in keys:                       # 예전처럼 글자 그대로 들어 있는 경우
        if key and key in (addr or ''):
            return key
    return None


def _pick(d, addr, force):
    """force(지자체 이름)를 주면 그것, 아니면 주소로 찾은 것."""
    if force:
        if force in d:
            return force
        hit = [k for k in d if norm(k) == norm(force)]
        return hit[0] if hit else None
    return match_key(addr, d)


def lookup(addr, zone, path=None, force=None):
    """지자체의 해당 용도지역 건폐율·용적률."""
    d = load(path)
    if not d or not zone:
        return None
    key = _pick(d, addr, force)
    v = ((d.get(key) or {}).get(zone)) if key else None
    if not v:
        return None
    out = dict(v)
    out['지자체'] = key
    return out


def lookup_setback(addr, use='공동주택', path=None, force=None):
    """지자체의 대지안의 공지(건축선, 인접대지)."""
    d = load(path)
    key = _pick(d, addr, force)
    v = (((d.get(key) or {}).get(SETBACK_KEY) or {}).get(use)) if key else None
    if not v:
        return None
    out = dict(v)
    out['지자체'], out['용도'] = key, use
    return out


def setback_lines(pair):
    if pair is None:
        return ['대지안의 공지 : 확인 필요 (공지선 생략)']
    return [f'건축선으로부터 대지안의 공지 {pair[0]}m',
            f'인접대지경계선으로부터 대지안의 공지 {pair[1]}m']


def distances(values):
    if len(values)!=2 or any(v is None or isinstance(v,bool) for v in values):
        raise ValueError('두 거리를 모두 확인하세요.')
    pair = tuple(float(v) for v in values)
    if not all(math.isfinite(v) and v>=0 for v in pair):
        raise ValueError('거리는 0 이상의 유한한 숫자로 입력하세요.')
    return tuple(int(v) if v.is_integer() else v for v in pair)


def resolve_setback(addr,pnu,site,data,*,use,force=None,manual=None,online=True):
    """Return one sourced pair or no geometry. Never use generic configuration distances."""
    from . import core,eum
    if manual is not None:
        parts = manual.split(',')
        return distances(parts*2 if len(parts)==1 else parts), '직접 입력'
    if force:
        saved = lookup_setback(addr,force=force)
        if saved:
            return distances([saved.get('건축선'),saved.get('인접대지경계선')]),f'{force} 등록값 · 목록 선택'
        return None,'선택한 조례에 공지 미등록'
    if not online or not addr or not pnu:
        return None,'대표필지 또는 토지이음 조회 정보 부족'
    if any((r.get('PNU') or '')[:5]!=pnu[:5] for r,g in data['parcels']
           if site.contains(g.representative_point())):
        return None,'복수 관할 또는 필지 정보 부족'
    from shapely.ops import unary_union
    zones = {}
    by_name = {v:k for k,v in core.ZONE_NAME.items()}
    for record,geom in data.get('zones',[]):
        if not geom.intersects(site):
            continue
        clipped = geom.intersection(site)
        if clipped.area > 1:  # CAD square millimetres
            zones.setdefault(by_name.get(core.zone_label(record)),[]).append(clipped)
    if len(zones)!=1 or next(iter(zones)) not in eum.RESIDENTIAL:
        return None,'복수 용도지역 또는 주거지역 단일 기준 확인 불가'
    code, shapes = next(iter(zones.items()))
    if site.difference(unary_union(shapes)).area > 1:
        return None,'대지 전체의 용도지역 확인 필요'
    try:
        found = eum.fetch_setback(pnu,addr,code,use)
    except (OSError,ValueError,HTTPException) as exc:
        return None,f'토지이음 공지 조회 실패 ({type(exc).__name__})'
    if not found:
        return None,f'토지이음 {use} 별표 또는 적용 조건 확인 필요'
    pair,source = found
    return distances(pair),source


def entries(use='공동주택', path=None):
    """앱의 조례 목록. 지자체마다 한 줄."""
    rows = []
    for key, v in (load(path) or {}).items():
        v = v or {}
        sb = (v.get(SETBACK_KEY) or {}).get(use) or {}
        zones = {z: x for z, x in v.items() if z != SETBACK_KEY and isinstance(x, dict)}
        rows.append({
            '지자체': key,
            '건축선': sb.get('건축선'), '인접대지경계선': sb.get('인접대지경계선'),
            '용도지역': ' · '.join(f"{z} {x.get('건폐율')}/{x.get('용적률')}"
                               for z, x in zones.items()),
            '기준일': sb.get('기준일') or next((x.get('기준일') for x in zones.values()), ''),
            '근거': sb.get('근거') or next((x.get('근거') for x in zones.values()), ''),
        })
    return rows


def save_setback(sido, road_m, other_m, use='공동주택', note='', asof='', who='', path=None):
    p = path or _path()
    d = load(p)
    d.setdefault(sido, {}).setdefault(SETBACK_KEY, {})[use] = {
        '건축선': road_m, '인접대지경계선': other_m,
        '근거': note, '기준일': asof, '확인자': who}
    _write(d, p)
    return p


def _write(d, p):
    with open(p, 'w', encoding='utf-8') as f:
        f.write('# 지자체 조례 표 (도구가 자동 갱신)' + chr(10))
        yaml.safe_dump(d, f, allow_unicode=True, sort_keys=False)


def save(sido, zone, bcr, far, note='', asof='', who='', path=None):
    p = path or _path()
    d = load(p)
    d.setdefault(sido, {})[zone] = {'건폐율': bcr, '용적률': far,
                                    '근거': note, '기준일': asof, '확인자': who}
    _write(d, p)
    return p

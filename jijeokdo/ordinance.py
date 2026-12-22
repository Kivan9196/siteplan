# -*- coding: utf-8 -*-
"""지자체 조례 표. 토지이음에서 본 값을 한 번만 적어두면 같은 지자체에서 재사용된다.

두 가지를 담는다.
  - 용도지역별 건폐율·용적률
  - **대지안의 공지** (건축선 / 인접대지경계선). 건축조례라 API에 없고 건축물
    용도별로 다르다. 이 프로젝트는 **공동주택**으로 고정이다.

지자체 이름은 줄임말도 맞춘다: '서울시'로 등록해도 주소의 '서울특별시'에 걸린다
(2026-10-06 — 그 전에는 글자 그대로 들어 있어야만 맞아서 연동이 안 되는 것처럼 보였다).
"""
import os, re, yaml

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

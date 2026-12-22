# -*- coding: utf-8 -*-
"""VWorld 2D데이터 API로 지적·용도지역·도시계획시설을 직접 받는다.

인증키는 현재 사용자의 설정에서 읽고 자식 프로세스 환경에 저장하지 않는다.
"""
import os, re, json, time, urllib.request, urllib.parse
from shapely.geometry import shape

API = 'https://api.vworld.kr/req/data'
LAYER = {
    'parcel': 'LP_PA_CBND_BUBUN',   # 연속지적도 (pnu, jibun, addr)
    'zone':   'LT_C_UQ111',         # 용도지역 (uname = 한글 이름)
    'facil':  'LT_C_UPISUQ151',     # 도시계획시설 교통 (lclas_cl = UQS 코드)
}
# 시설은 계열별로 레이어가 나뉘어 있다. 한 번에 다 받아야 철도·공원 등이 빠지지 않는다.
FACIL_LAYERS = ['LT_C_UPISUQ151', 'LT_C_UPISUQ152', 'LT_C_UPISUQ153',
                'LT_C_UPISUQ154', 'LT_C_UPISUQ155', 'LT_C_UQ162']
PAGE = 1000


class VWorldError(RuntimeError):
    pass


def _key():
    from . import preferences
    k = preferences.current()['key'].strip()
    if not k or k.lower().startswith('여기에'):
        raise VWorldError(
            "브이월드 인증키가 설정되지 않았습니다.\n"
            "  앱 하단 [데이터 설정]에서 본인의 인증키를 입력하세요.\n"
            "  (2D데이터 API가 활용API에 체크돼 있어야 하고, 서비스URL을 등록해야 합니다)")
    return k


def fetch(kind, bbox5186, domain=None, crs='EPSG:5186', retries=2, pause=0.3, layer=None):
    """bbox5186=(minx,miny,maxx,maxy) m. [(속성dict, shapely geom)] 로 돌려준다."""
    data_id = layer or LAYER[kind]
    dom = domain or os.environ.get('VWORLD_DOMAIN') or 'http://localhost'
    box = ','.join(f'{v:.2f}' for v in bbox5186)
    out, page = [], 1
    while True:
        q = {'service': 'data', 'request': 'GetFeature', 'format': 'json',
             'key': _key(), 'domain': dom, 'size': PAGE, 'page': page,
             'data': data_id, 'geometry': 'true', 'attribute': 'true',
             'crs': crs, 'geomFilter': f'BOX({box})'}
        url = API + '?' + urllib.parse.urlencode(q, safe='(),:')
        last = None
        for _ in range(retries + 1):
            try:
                req = urllib.request.Request(url, headers={'Referer': dom, 'User-Agent': 'jijeokdo/0.1'})
                with urllib.request.urlopen(req, timeout=60) as r:
                    j = json.loads(r.read().decode('utf-8'))
                break
            except Exception as e:
                last = e
                time.sleep(1.0)
        else:
            raise VWorldError(f"{data_id} 조회 실패: {last}")
        resp = j.get('response', {})
        if resp.get('status') == 'NOT_FOUND':
            break
        if resp.get('status') != 'OK':
            msg = (resp.get('error') or {}).get('text', resp.get('status'))
            raise VWorldError(f"{data_id} 조회 오류: {msg}")
        feats = resp['result']['featureCollection']['features']
        for f in feats:
            try:
                g = shape(f['geometry']).buffer(0)
            except Exception:
                continue
            if g.is_empty:
                continue
            p = f.get('properties', {})
            rec = {}
            if kind == 'parcel':
                rec['JIBUN'] = p.get('jibun', '')
                rec['PNU'] = p.get('pnu', '')
                rec['addr'] = p.get('addr', '')
            elif kind == 'zone':
                rec['zone_name'] = p.get('uname', '')
            else:
                # 가장 세분된 코드를 쓴다. lclas_cl 은 대분류(UQS001 '교통시설 미분류')뿐이라
                # 그것만 읽으면 일반 도로가 전부 '미분류'가 되어 따로 칠해졌다(2026-09-29 수정).
                rec['code'] = (p.get('atrb_se') or p.get('sclas_cl') or p.get('mlsfc_cl')
                               or p.get('lclas_cl') or '').strip()
                rec['layer'] = data_id
                nm_ = (p.get('dgm_nm') or p.get('atr_nam') or p.get('uname') or '').strip()
                if nm_:
                    rec['facil_name'] = nm_
                if p.get('exc_nam'):
                    rec['exec'] = p['exc_nam'].strip()      # 미집행 / 부분집행 / 집행완료
            for q_ in ([g] if g.geom_type == 'Polygon' else list(g.geoms)):
                if q_.geom_type == 'Polygon' and not q_.is_empty:
                    out.append((rec, q_))
        rp = resp.get('record', {})
        try:
            total, cur = int(rp.get('total', 0)), int(rp.get('current', 0))
        except (TypeError, ValueError):
            break
        if cur < PAGE or page * PAGE >= total:
            break
        page += 1
        time.sleep(pause)
    return out


def fetch_all(bbox5186, domain=None):
    out = {k: fetch(k, bbox5186, domain) for k in ('parcel', 'zone')}
    facil, failed = [], []
    for lay in FACIL_LAYERS:
        try:
            facil += fetch('facil', bbox5186, domain, layer=lay)
        except VWorldError:
            failed.append(lay)
    if failed:
        raise VWorldError('도로·시설 자료를 모두 받지 못했습니다: ' + ', '.join(failed)
                          + '. 도면 생성을 중단합니다. 연결·인증 상태를 확인한 뒤 다시 실행하십시오.')
    out['facil'] = facil
    return out


def geocode(address, domain=None):
    """주소 → EPSG:5186 좌표. 지번주소(PARCEL) 우선, 실패하면 도로명(ROAD)."""
    dom = domain or os.environ.get('VWORLD_DOMAIN') or 'http://localhost'
    for typ in ('PARCEL', 'ROAD'):
        q = {'service': 'address', 'request': 'getcoord', 'format': 'json', 'crs': 'EPSG:5186',
             'key': _key(), 'domain': dom, 'type': typ, 'address': address}
        url = 'https://api.vworld.kr/req/address?' + urllib.parse.urlencode(q)
        try:
            req = urllib.request.Request(url, headers={'Referer': dom})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read().decode('utf-8'))
            resp = j.get('response', {})
            if resp.get('status') == 'OK':
                pt = resp['result']['point']
                return float(pt['x']), float(pt['y']), resp.get('refined', {}).get('text', address)
        except Exception:
            pass
    return None


def find_parcel(jibun, bbox5186, domain=None):
    """지번으로 필지를 찾는다. '123-1' 처럼 지목 없이 줘도 된다."""
    want = jibun.replace(' ', '')
    for rec, g in fetch('parcel', bbox5186, domain):
        if (rec.get('JIBUN') or '').replace(' ', '').startswith(want):
            return rec, g
    return None, None


# ── 규제 레이어: 대지와 겹치는 것을 자동으로 모은다 ──────────────
REG_LAYERS = [
    ('용도지역', 'LT_C_UQ111', 'uname'),
    ('용도지구', 'LT_C_UQ112', 'uname'),
    ('용도지구', 'LT_C_UQ113', 'uname'),
    ('용도지구', 'LT_C_UQ114', 'uname'),
    ('용도구역', 'LT_C_UD801', 'uname'),
    ('기타 구역', 'LT_C_UQ141', 'uname'),
    ('도시계획시설', 'LT_C_UQ162', 'uname'),
    ('교육환경 등', 'LT_C_UO101', 'remark'),
]


def fetch_regulations(site5186, domain=None):
    """대지(EPSG:5186 shapely)와 겹치는 규제와 못 받은 레이어 목록을 돌려준다."""
    b = site5186.bounds
    bbox = (b[0] - 50, b[1] - 50, b[2] + 50, b[3] + 50)
    out, failed = {}, []
    for label, layer, field in REG_LAYERS:
        try:
            feats = _fetch_raw(layer, bbox, domain, field)
        except Exception:
            failed.append(layer)
            continue
        for name, g in feats:
            if not name or not g.intersects(site5186):
                continue
            a = g.intersection(site5186).area
            if a < 1.0:
                continue
            d = out.setdefault(label, {})
            d[name] = d.get(name, 0.0) + a
    return out, failed


def _fetch_raw(layer, bbox, domain, field):
    dom = domain or os.environ.get('VWORLD_DOMAIN') or 'http://localhost'
    q = {'service': 'data', 'request': 'GetFeature', 'format': 'json',
         'key': _key(), 'domain': dom, 'size': 1000, 'page': 1, 'data': layer,
         'geometry': 'true', 'attribute': 'true', 'crs': 'EPSG:5186',
         'geomFilter': 'BOX(' + ','.join(f'{v:.2f}' for v in bbox) + ')'}
    url = API + '?' + urllib.parse.urlencode(q, safe='(),:')
    req = urllib.request.Request(url, headers={'Referer': dom})
    with urllib.request.urlopen(req, timeout=40) as r:
        j = json.loads(r.read().decode('utf-8'))
    resp = j.get('response', {})
    if resp.get('status') == 'NOT_FOUND':
        return []
    if resp.get('status') != 'OK':
        msg = (resp.get('error') or {}).get('text') or resp.get('status') or '응답 상태 없음'
        raise VWorldError(f"{layer} 규제 조회 오류: {msg}")
    out = []
    for f in resp['result']['featureCollection']['features']:
        try:
            g = shape(f['geometry']).buffer(0)
        except Exception:
            continue
        out.append(((f.get('properties', {}).get(field) or '').strip(), g))
    return out


def _share(area, total):
    if total <= 0:
        return '비율 미확인'
    pct = 100 * area / total
    if 0 < pct < 0.1:
        return '0.1% 미만'
    if 99.9 < pct < 100:
        return '99.9% 초과'
    return f'{pct:.1f}%'


def rate_lines(zones, records):
    """건폐율과 용적률을 독립적으로 표시한다. 근거는 상세표에 남긴다."""
    lines = []
    for index, key in enumerate(('건폐율', '용적률')):
        values = []
        for zone in zones:
            row = (records or {}).get(zone) or {}
            value = row.get(key)
            if key in row.get('충돌', ()):
                label = '자료 불일치'
            elif value:
                label = f'{float(value):g}%'
            else:
                label = '조례 확인 필요'
                if zone in LAW_LIMIT:
                    what = '시행령' if index else '시행령 상한'
                    label += f' ({what} {LAW_LIMIT[zone][index]}%)'
            values.append((zone + ' ' if len(zones) > 1 else '') + label)
        lines += _wrap(key, values or ['조례 확인 필요'])
    sources = sorted({r.get('근거', '조례') for r in (records or {}).values() if r})
    if sources:
        lines += _wrap('  근거', sources)
    return lines


def regulation_lines(reg, site_area_m2, facil_hit=None, addr=None, setback=(6, 3), today=None,
                     land_use=None, land_char=None, ordn=None, zone_rates=None):
    """토지이음 항목을 도곽 우측 문구로. 자동으로 못 얻는 값은 '확인 필요'로 남긴다."""
    import datetime
    d = today or datetime.date.today().isoformat()
    L = ['[토지이용계획]']
    L.append('소재지 : ' + (addr or '확인 필요'))
    L.append(f'사업대상지 면적 : {site_area_m2:,.2f} ㎡ (CAD 실측)')
    lu = land_use or []
    if lu:
        zones = [n for n, c in lu if n.endswith('지역') and '구역' not in n]
        etc = [n for n, c in lu if n not in zones and '도로' not in n]
        hit2 = [n for n, c in lu if c and '저촉' in str(c)]
        L.append('용도지역 : ' + (' / '.join(zones) if zones else '확인 필요'))
        if etc:
            L.append('지역·지구등 : ' + ' / '.join(etc))
        L.append('저촉 : ' + (' / '.join(hit2) if hit2 else '없음'))
        if land_char:
            bits = [f"{k} {v}" for k, v in (('지목', land_char.get('지목')),
                                            ('도로접면', land_char.get('도로접면')),
                                            ('지형', land_char.get('지형고저'))) if v]
            if bits:
                L.append('토지특성 : ' + ' · '.join(bits))
        if zone_rates is None and ordn and len(zones) == 1:
            zone_rates = {zones[0]: ordn}
        L += rate_lines(list(zone_rates or {}) or zones, zone_rates)
        L.append(f'건축선으로부터 대지안의 공지 {setback[0]}m')
        L.append(f'인접대지경계선으로부터 대지안의 공지 {setback[1]}m')
        L.append(f'※ 출처 : 국토교통부 토지이용계획 API, 조회 {d}. 법적 확정값 아님')
        return L
    z = reg.get('용도지역', {})
    if z:
        tot = sum(z.values())
        parts = [f"{n} {_share(v, tot)}" if len(z) > 1 else n
                 for n, v in sorted(z.items(), key=lambda kv: -kv[1])]
        L.append('용도지역 : ' + ' / '.join(parts))
    else:
        L.append('용도지역 : 확인 필요')
    for key in ('용도지구', '용도구역', '기타 구역'):
        if reg.get(key):
            L.append(f'{key} : ' + ' / '.join(sorted(reg[key])))
    if facil_hit:
        L.append('도시계획시설 저촉 : ' + ' / '.join(facil_hit))
    else:
        L.append('도시계획시설 저촉 : 없음')
    if reg.get('교육환경 등'):
        L.append('교육환경 등 : ' + ' / '.join(sorted(reg['교육환경 등'])[:2]))
    L.append('지구단위계획 : 확인 필요 (토지이음)')
    L += rate_lines(list(zone_rates or {}) or list(z), zone_rates)
    L.append(f'건축선으로부터 대지안의 공지 {setback[0]}m')
    L.append(f'인접대지경계선으로부터 대지안의 공지 {setback[1]}m')
    L.append(f'※ 출처 : 브이월드 공간정보, 조회 {d}. 법적 확정값 아님')
    return L


# ── 대지 전체의 토지이용계획 → 토지이음 양식 개요 (0.8.1) ────────────────
# 토지이음 '지역·지구등 지정여부'는 「국토의 계획 및 이용에 관한 법률」에 따른 것과 다른 법령에 따른 것으로 나뉜다.
# 토지이용계획 API 코드가 UQ 로 시작하면 국토계획법이다. 토지거래계약에관한허가구역(UQQ)만 코드와 달리
# 토지이음이 다른 법령(부동산 거래신고 등에 관한 법률)으로 적는다.
OTHER_LAW_PREFIX = ('UQQ',)
# 국토의 계획 및 이용에 관한 법률 시행령 제84조·제85조의 상한. 조례가 등록돼 있지 않을 때 참고로만 적는다.
LAW_LIMIT = {
    '제1종전용주거지역': (50, '50~100'), '제2종전용주거지역': (50, '50~150'),
    '제1종일반주거지역': (60, '100~200'), '제2종일반주거지역': (60, '100~250'),
    '제3종일반주거지역': (50, '100~300'), '준주거지역': (70, '200~500'),
    '중심상업지역': (90, '200~1500'), '일반상업지역': (80, '200~1300'),
    '근린상업지역': (70, '200~900'), '유통상업지역': (80, '200~1100'),
    '전용공업지역': (70, '150~300'), '일반공업지역': (70, '150~350'), '준공업지역': (70, '150~400'),
    '보전녹지지역': (20, '50~80'), '생산녹지지역': (20, '50~100'), '자연녹지지역': (20, '50~100'),
    '보전관리지역': (20, '50~80'), '생산관리지역': (20, '50~80'), '계획관리지역': (40, '50~100'),
    '농림지역': (20, '50~80'), '자연환경보전지역': (20, '50~80')}
# 지적도의 지목 부호(공간정보관리법 시행규칙) → 이름
JIMOK_FULL = {'과': '과수원', '목': '목장용지', '임': '임야', '광': '광천지', '염': '염전', '장': '공장용지',
              '학': '학교용지', '차': '주차장', '주': '주유소용지', '창': '창고용지', '도': '도로', '철': '철도용지',
              '제': '제방', '천': '하천', '구': '구거', '유': '유지', '양': '양어장', '수': '수도용지', '공': '공원',
              '체': '체육용지', '원': '유원지', '종': '종교용지', '사': '사적지', '묘': '묘지', '잡': '잡종지'}
ROAD_FACIL = re.compile(r'(광로|대로|중로|소로)\s*\d')


def land_use_many(pnus, domain=None, workers=8):
    """여러 필지의 토지이용계획을 모은다.

    돌려주는 것: ({이름: {'code', '포함', '저촉', '접함'}}, 조회한 필지 수, 실패 필지 수).
    '포함'·'저촉'·'접함'은 그 항목이 그렇게 걸린 필지 수다. 시험 구역 360필지 약 5초(8개 동시).
    """
    from concurrent.futures import ThreadPoolExecutor
    pnus = [p for p in dict.fromkeys(pnus) if p]

    def one(pnu):
        try:
            j = _ned('getLandUseAttr', pnu, domain)
        except Exception:
            return None
        got = {}
        for r in (j.get('landUses') or {}).get('field') or []:
            nm = (r.get('prposAreaDstrcCodeNm') or '').strip()
            if not nm:
                continue
            cf = (r.get('cnflcAtNm') or '').strip() or {'1': '포함', '2': '저촉', '3': '접함'}.get(str(r.get('cnflcAt')), '포함')
            k = '저촉' if '저촉' in cf else '접함' if '접함' in cf else '포함'
            old = got.get(nm)
            rank = {'접함': 0, '포함': 1, '저촉': 2}
            if old is None or rank[k] > rank[old[1]]:
                got[nm] = ((r.get('prposAreaDstrcCode') or '').strip(), k)
        return got
    # 일시적인 필지 누락으로 용도지역이 빠지지 않도록 실패한 요청만 한 번 더 조회한다.
    out, pending = {}, pnus
    for batch_size in (workers, min(workers, 3)):
        if not pending:
            break
        missing = []
        with ThreadPoolExecutor(max_workers=batch_size) as ex:
            for pnu, got in zip(pending, ex.map(one, pending)):
                if not got:
                    missing.append(pnu)
                    continue
                for nm, (code, k) in got.items():
                    d = out.setdefault(nm, {'code': code, '포함': 0, '저촉': 0, '접함': 0})
                    d[k] += 1
        pending = missing
    bad = len(pending)
    return out, len(pnus) - bad, bad


def _wrap(label, items, width=46):
    """'라벨 : a / b / c' 가 길면 ' / ' 에서 끊어 다음 줄을 들여 쓴다. 개요는 한 줄 글자(TEXT)라 넘친다."""
    head = f'{label} : '
    lines, cur = [], head
    for i, it in enumerate(items):
        piece = it if i == 0 else ' / ' + it
        if len(cur) + len(piece) > width and cur.strip() not in (head.strip(),):
            lines.append(cur)
            cur = ' ' * 4 + it
        else:
            cur += piece
    lines.append(cur)
    return lines


def site_lines(lus, n_ok, n_fail, site_area_m2, addr, zone_area=None, jimok=None, ordn=None,
               setback=(6, 3), today=None, zone_names=()):
    """대지 안 모든 필지의 토지이용계획(land_use_many)으로 토지이음 양식 개요를 만든다.

    - 용도지역: 공간정보 면적 비율이 있으면 그것(대지와 겹친 면적), 없으면 API 이름.
    - 대지 일부에만 걸리면 '(일부)': 안 걸린 필지가 있거나, 경계에 걸친(저촉) 필지가 5%를 넘을 때.
      대지 경계에 몇 필지만 걸친 것은 대지 전체로 본다(시험 구역 토지거래허가구역 360필지 중 저촉 3).
      접하기만 한 것은 뺀다(도로는 '(접함)').
    - 건폐율·용적률: 조례 표(ordn: {용도지역: 조례}) → 없으면 '조례 확인 필요'와 시행령 상한(참고).
    """
    import datetime
    d = today or datetime.date.today().isoformat()
    n = max(n_ok, 1)
    zone_set = set(zone_names) or set(LAW_LIMIT)

    def tag(nm, v):
        on = v['포함'] + v['저촉']
        return nm + ('(일부)' if on < n or v['저촉'] > 0.05 * n else '')
    zones, plan, other = [], [], []
    for nm, v in lus.items():
        on = v['포함'] + v['저촉']
        if nm in zone_set:
            if on:
                zones.append(nm)
            continue
        if not on:
            if ROAD_FACIL.search(nm):
                plan.append(nm + '(접함)')
            continue
        if v['code'].startswith('UQ') and not v['code'].startswith(OTHER_LAW_PREFIX):
            plan.append(tag(nm, v))
        else:
            other.append(tag(nm, v))
    L = ['[토지이용계획]']
    loc = addr or '확인 필요'
    if n_ok + n_fail > 1 and addr:
        parts = addr.split()
        while parts and any(ch.isdigit() for ch in parts[-1]):
            parts.pop()
        loc = ' '.join(parts) + f' 일원 (대지 안 {n_ok + n_fail}필지)'
    L.append('소재지 : ' + loc)
    L.append(f'사업대상지 면적 : {site_area_m2:,.2f} ㎡ (CAD 실측)')
    za = {k: v for k, v in (zone_area or {}).items() if n_fail or not zones or k in zones}
    if za:
        tot = sum(za.values())
        zl = [f"{k} {_share(v, tot)}" if len(za) > 1 else k
              for k, v in sorted(za.items(), key=lambda kv: -kv[1])]
    else:
        zl = zones
    L += _wrap('용도지역', zl or ['확인 필요'])
    if plan:
        L += _wrap('「국토계획법」 지역·지구등', plan)
    if other:
        L += _wrap('다른 법령 지역·지구등', other)
    found = any('지구단위계획' in p for p in plan + other)
    L.append('지구단위계획 : ' + ('해당' if found else ('확인 필요' if n_fail else '해당없음')))
    if jimok:
        L += _wrap('지목', [f'{JIMOK_FULL.get(k, k)} {c}필지' for k, c in jimok.most_common()])
    zs = [z for z, _ in sorted(za.items(), key=lambda kv: -kv[1])] if za else zones
    L += rate_lines(zs, ordn)
    L.append(f'건축선으로부터 대지안의 공지 {setback[0]}m')
    L.append(f'인접대지경계선으로부터 대지안의 공지 {setback[1]}m')
    miss = f', {n_fail}필지 조회 실패' if n_fail else ''
    L.append(f'※ 출처 : 국토교통부 토지이용계획 API(조회 성공 {n_ok}필지{miss}), 조회 {d}. 법적 확정값 아님')
    return L


# ── 국토정보(NED) API: 토지이용계획 · 토지특성 ────────────────
NED = 'https://api.vworld.kr/ned/data/'


def _ned(op, pnu, domain=None, rows=100):
    dom = domain or os.environ.get('VWORLD_DOMAIN') or 'http://localhost'
    q = {'key': _key(), 'domain': dom, 'format': 'json', 'pnu': pnu, 'numOfRows': rows}
    url = NED + op + '?' + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={'Referer': dom})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode('utf-8'))


def land_use_attr(pnu, domain=None):
    """토지이용계획: [(지역지구명, 저촉여부)] — 토지이음 '지역·지구등 지정여부'와 같은 내용."""
    try:
        j = _ned('getLandUseAttr', pnu, domain)
    except Exception as e:
        raise VWorldError(f"토지이용계획 조회 실패: {e}")
    rows = (j.get('landUses') or {}).get('field') or []
    # API 는 같은 구역을 여러 줄로 준다(학교가 여러 곳이면 상대보호구역이 학교마다 한 줄).
    # 이름마다 한 번만 남긴다. 순서는 처음 나온 대로, 하나라도 저촉이면 저촉.
    # (전에는 그대로 이어 붙여 개요에 '상대보호구역 / 상대보호구역 / …' 로 나왔다. 2026-10-07)
    seen = {}
    for r in rows:
        nm = (r.get('prposAreaDstrcCodeNm') or '').strip()
        if not nm:
            continue
        cf = (r.get('cnflcAtNm') or r.get('cnflcAt') or '').strip()
        if nm not in seen or ('저촉' in cf and '저촉' not in seen[nm]):
            seen[nm] = cf
    return list(seen.items())


def land_characteristics(pnu, domain=None):
    """토지특성: 지목·이용상황·지형·도로접면·공시지가·면적."""
    try:
        j = _ned('getLandCharacteristics', pnu, domain)
    except Exception as e:
        raise VWorldError(f"토지특성 조회 실패: {e}")
    rows = (j.get('landCharacteristicss') or {}).get('field') or []
    if not rows:
        return {}
    r = sorted(rows, key=lambda x: x.get('stdrYear', ''), reverse=True)[0]
    return {'지목': r.get('lndcgrCodeNm'), '이용상황': r.get('ladUseSittnNm'),
            '지형고저': r.get('tpgrphHgCodeNm'), '지형형상': r.get('tpgrphFrmCodeNm'),
            '도로접면': r.get('roadSideCodeNm'), '공시지가': r.get('pblntfPclnd'),
            '면적': r.get('lndpclAr'), '기준연도': r.get('stdrYear')}

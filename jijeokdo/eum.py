# -*- coding: utf-8 -*-
"""토지이음 붙여넣기 → 도곽 개요 텍스트.
건폐율과 용적률은 토지이음 표와 조문을 조회한다. 붙여넣은 자료는 우선한다."""
import re, sys, io, json, datetime

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

ZONE_WORDS = ['제1종전용주거지역', '제2종전용주거지역', '제1종일반주거지역', '제2종일반주거지역',
              '제3종일반주거지역', '준주거지역', '중심상업지역', '일반상업지역', '근린상업지역',
              '유통상업지역', '전용공업지역', '일반공업지역', '준공업지역',
              '보전녹지지역', '생산녹지지역', '자연녹지지역',
              '계획관리지역', '생산관리지역', '보전관리지역', '농림지역', '자연환경보전지역']
DISTRICT_HINT = ['지구단위계획구역', '고도지구', '방화지구', '경관지구', '미관지구', '개발제한구역',
                 '정비구역', '재정비촉진지구', '학교환경위생정화구역', '교육환경보호구역',
                 '상대보호구역', '절대보호구역', '문화재보호구역', '비행안전구역',
                 '가축사육제한구역', '토지거래계약에관한허가구역']
ROAD_RE = re.compile(r'((?:광로|대로|중로|소로)\s*\d류(?:\([^)]*\))?)')

def parse(text):
    t = re.sub(r'[ \t]+', ' ', text)
    out = {'용도지역': [], '용도지구': [], '도시계획시설': [], '기타법령': [],
           '건폐율': None, '용적률': None, '지목': None, '면적': None, '소재지': None,
           '지구단위계획': None, '원문줄수': len([l for l in text.splitlines() if l.strip()])}
    for w in ZONE_WORDS:
        if w in t and w not in out['용도지역']:
            out['용도지역'].append(w)
    def mentioned(word):
        """단어가 나오되 바로 뒤가 '해당없음/미해당/없음'이면 아닌 것으로 본다."""
        hit = False
        for m in re.finditer(re.escape(word), t):
            tail = t[m.end():m.end() + 20]
            if re.match(r'\s*(등)?\s*(:|：)?\s*(해당\s*없음|미해당|없음|아님|해당하지)', tail):
                continue
            hit = True
        return hit
    for w in DISTRICT_HINT:
        if w not in t:
            continue
        if w == '지구단위계획구역':
            out['지구단위계획'] = '해당' if mentioned(w) else '해당없음'
        elif mentioned(w):
            out['용도지구'].append(w)
    for m in ROAD_RE.finditer(t):
        s = re.sub(r'\s+', '', m.group(1))
        if s not in out['도시계획시설']:
            out['도시계획시설'].append(s)
    if '도로' in t and not out['도시계획시설'] and re.search(r'도로\s*\(?(접함|저촉)', t):
        out['도시계획시설'].append('도로 ' + re.search(r'도로\s*\(?(접함|저촉)', t).group(1))
    m = re.search(r'건폐율[^0-9%]{0,12}(\d{1,3}(?:\.\d+)?)\s*%', t)
    if m:
        out['건폐율'] = m.group(1)
    m = re.search(r'용적률[^0-9%]{0,12}(\d{1,4}(?:\.\d+)?)\s*%', t)
    if m:
        out['용적률'] = m.group(1)
    m = re.search(r'지목\s*[:：]?\s*([가-힣]{1,4})', t)
    if m:
        out['지목'] = m.group(1)
    m = re.search(r'면적\s*[:：]?\s*([\d,]+(?:\.\d+)?)\s*(?:㎡|m2|m²)', t)
    if m:
        out['면적'] = m.group(1)
    m = re.search(r'(([가-힣]+(?:시|도)\s+)?[가-힣]+(?:시|군|구)\s+[가-힣]+(?:동|읍|면|리)\s+산?\s?\d+(?:-\d+)?)', t)
    if m:
        out['소재지'] = m.group(1).strip()
    if out['지구단위계획'] is None:
        out['지구단위계획'] = '확인 필요'
    return out

# 토지이음 '행위제한내용설명 > 건폐율·용적률' 탭이 부르는 주소. 용도지역 코드와 시군구(PNU 앞 5자리)만 있으면
# 그 지자체 조례의 건폐율·용적률과 근거 조문을 준다. 로그인 필요 없음(2026-10-30 시험 구역으로 확인).
GY_URL = 'https://www.eum.go.kr/web/ar/lu/luLandDetUseGYAjax.jsp'
_SIDO = r'[가-힣]+(?:특별시|광역시|특별자치시|특별자치도|도)'


def _read(url, timeout):
    from urllib.request import Request, urlopen
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0',
                                'Referer': 'https://www.eum.go.kr/web/ar/lu/luLandDet.jsp'})
    with urlopen(req, timeout=timeout) as response:
        return response.read().decode('cp949', 'replace')


def _plain(t):
    import html
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]*>', ' ', t))).strip()


def _links(t, pnu, codes):
    """용도지역 기본 조문만 선택한다. 완화·특례·타 지역 링크는 사용하지 않는다."""
    from urllib.parse import urlencode
    for block in re.findall(r'<p\b[^>]*>.*?</p>', t, re.S | re.I):
        call = re.search(r'show_detail\(this,\s*([^)]+)\)', block)
        if not call:
            continue
        args = re.findall(r"'(\w*)'", call[1])
        if len(args) != 8 or args[6] != 'CAR' or args[5] not in codes:
            continue
        law, jo, _, _, _, code, _, kind = args
        label = {'G': '건폐율', 'Y': '용적률'}.get(kind)
        if not label or not jo.isdigit() or len(jo) != 6 or jo[-2:] != '00':
            continue
        if len(law) < 5 or law[:5] not in (pnu[:5], pnu[:4]+'0', pnu[:2]+'000'):
            continue
        title = '제%d조' % int(jo[:4])
        body = _plain(block)
        if not re.search(r'도시계획\s*조례\s*'+title+r'\b', body):
            continue
        if not re.search(r'\(용도지역\s*안에서의\s*'+label+r'\)', body):
            continue
        keys = 'law_cd jo_no byul_yn exec_dt order_no ucode tbl_gbn car_gbn'.split()
        yield code, label, title, GY_URL.replace('UseGY', 'LawCont')+'?'+urlencode(dict(zip(keys, args)))


def article_rate(t, zone, label, title):
    """일치하는 조문에서 해당 지역의 단일 기본 비율만 읽는다."""
    text = _plain(t)
    if not re.search(title + r'\s*\(용도지역\s*안에서의\s*'+label+r'\)', text):
        return None
    hits = re.findall(r'(?:^|\s)\d+\.\s*'+re.escape(zone)+
                      r'\s*[:：]\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:퍼센트|%)', text)
    values = {float(v.replace(',', '')) for v in hits}
    if len(values) == 1:
        n = values.pop()
        if 0 < n <= (100 if label == '건폐율' else 5000):
            return n


HOUSING = ('아파트', '연립주택', '다세대주택')
RESIDENTIAL = ('UQA111', 'UQA112', 'UQA121', 'UQA122', 'UQA123', 'UQA130')


def _setback_row(table, use):
    """Read one ordinary housing row, preserving the table columns across wrapped lines."""
    import html
    values = []
    for block in re.split(r'[├└]', html.unescape(table)):
        rows = [line.split('│')[1:-1] for line in block.splitlines() if line.count('│') >= 3]
        if not rows:
            continue
        if len({len(row) for row in rows}) != 1:
            return None
        columns = [re.sub(r'\s+', '', ''.join(col)) for col in zip(*rows)]
        label, amounts = columns[0], columns[-1]
        if not re.match(r'^(?:[가-힣]\.)?공동주택', label):
            continue
        # Commercial area exemptions are irrelevant only in the residential zones
        # accepted by fetch_setback. Never interpret floor/area thresholds as distances.
        if any(columns[1:-1]) or not re.fullmatch(
                r'(?:[가-힣]\.)?공동주택(?:\(기숙사를?제외한다\)|[.(,]?다만,?상업지역[^0-9]*(?:제외한다|제외)[.)]*|\(상업지역[^0-9]*제외한다\))?',label):
            return None
        amounts = amounts.replace('·','ㆍ').replace('•','ㆍ')
        cells = re.split(r'(?=(?:아파트|연립주택|다세대주택)[:：])', amounts)
        for cell in cells:
            part = cell.strip('ㆍ')
            if not part.startswith(use):
                continue
            # The UI's apartment option explicitly excludes urban-type housing.
            if use=='아파트':
                part=re.sub(r'단,도시형생활주택\(아파트형\)은\d+(?:\.\d+)?미터이상$','',part)
            hit = re.fullmatch(use + r'[:：](\d+(?:\.\d+)?)(?:미터|m)(?:이상)?',part)
            if not hit:
                return None
            values.append(float(hit[1]))
    if len(values) == 1 and 0 < values[0] <= 6:
        return values[0]


def parse_setback(text, annex, use):
    """Require both separately headed tables in the same municipal annex."""
    if use not in HOUSING:
        return None
    title = re.sub(r'\s+','',_plain(text.split('<PRE>')[0]))
    if not re.search(r'별표0*' + str(int(annex)) + r'(?!\d|의)', title) or '대지안의공지' not in title:
        return None
    tables = re.findall(r'<p\b[^>]*>([^<>]{1,180})\s*<div\b[^>]*>\s*<pre>(.*?)</pre>',text,re.I|re.S)
    pair = []
    for heading, table in tables:
        expected = ('1.건축선으로부터','2.인접대지경계선으로부터')
        if len(pair)>=2 or not re.sub(r'\s+','',heading).startswith(expected[len(pair)]):
            return None
        value = _setback_row(table,use)
        if value is None:
            return None
        pair.append(value)
    return tuple(pair) if len(pair)==2 else None


def fetch_setback(pnu, addr, zone, use, timeout=7):
    """Follow only matching 토지이음 건축선 → 대지안의 공지 (K2) annex links."""
    from urllib.parse import urlencode
    from .ordinance import norm
    if not re.fullmatch(r'[0-9]{19}',pnu or '') or zone not in RESIDENTIAL or use not in HOUSING:
        return None
    q = urlencode(dict(ucodes=zone,sggcd=pnu[:5],pnu=pnu,carGbn='K2'))
    index = _read(GY_URL.replace('UseGY','UseKD')+'?'+q,timeout)
    choices = {}
    for block in re.findall(r'<p\b[^>]*>.*?</p>',index,re.S|re.I):
        call = re.search(r'show_detail\(this,\s*([^)]+)\)',block)
        args = re.findall(r"'(\w*)'",call[1]) if call else []
        if len(args)!=8 or args[2]!='1' or args[5:]!=[zone,'CAR','K2']:
            continue
        law, jo, _, date = args[:4]
        if not re.fullmatch(r'\d{14}',law) or law[:5] not in (pnu[:5],pnu[:4]+'0',pnu[:2]+'000'):
            continue
        if not re.fullmatch(r'\d{4}00',jo) or not re.fullmatch(r'\d{8}',date):
            continue
        title = _plain(block)
        local = re.search(r'([가-힣]+(?:시|군|구))\s*건축\s*조례\s*별표\s*(\d+)\b',title)
        if not local or int(local[2])!=int(jo[:4]) or not re.search(r'대지\s*안의\s*공지',title):
            continue
        if norm(local[1]) not in norm(addr).split():
            continue
        choices[tuple(args)] = local[1]
    if len({(a[0],a[1]) for a in choices})!=1:
        return None
    latest = max(a[3] for a in choices)
    current = [a for a in choices if a[3]==latest]
    if len(current)!=1:
        return None
    args = current[0]
    keys = 'law_cd jo_no byul_yn exec_dt order_no ucode tbl_gbn car_gbn'.split()
    url = GY_URL.replace('UseGY','LawCont')+'?'+urlencode(dict(zip(keys,args)))
    annex = int(args[1][:4])
    pair = parse_setback(_read(url,timeout),annex,use)
    if pair:
        source = f'토지이음 {choices[args]} 건축 조례 별표 {annex} · {use} · {latest[:4]}.{latest[4:6]}.{latest[6:]}'
        return pair,source


def fetch_gy(pnu, zone_codes, timeout=20):
    """요약표와 같은 지역의 기본 조문을 항목별로 대조한다."""
    from http.client import HTTPException
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlencode
    from .core import ZONE_NAME
    codes = list(dict.fromkeys(c for c in zone_codes if c in ZONE_NAME))
    if not pnu or not codes:
        return {}
    q = urlencode(dict(ucodes=';'.join(codes), sggcd=pnu[:5], pnu=pnu, carGbn='GY'))
    t = _read(GY_URL+'?'+q, timeout)
    echoed = re.search(r"prevMapPnu\s*=\s*'(\d+)'", t)
    if echoed and echoed[1] != pnu:
        return {}
    rows = {z: r for z, r in parse_gy(t, keep_empty=True).items()
            if r['code'] in codes and ZONE_NAME[r['code']] == z}

    def lookup(link):
        c, key, title, url = link
        try:
            return c, key, article_rate(_read(url, min(timeout, 6)), ZONE_NAME[c], key, title)
        except (OSError, ValueError, HTTPException):
            return c, key, None

    links = list(dict.fromkeys(_links(t, pnu, codes)))
    checks = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for c, key, value in pool.map(lookup, links):
            if value is not None:
                checks.setdefault((c, key), set()).add(value)
    for z, row in rows.items():
        sources = []
        conflicts = []
        for key in ('건폐율', '용적률'):
            vals = checks.get((row['code'], key), set())
            base = row.get(key)
            if len(vals) > 1 or (base and vals and base not in vals):
                conflicts.append(key)
                row[key] = None
                src = '불일치 ' + ', '.join(f'{n:g}%' for n in sorted(vals | ({base} if base else set())))
            elif vals:
                row[key] = next(iter(vals))
                src = '표·조문 일치' if base else '조문 보완'
            else:
                src = '요약표' if base else '미조회'
            sources.append(key+' '+src)
        row['충돌'] = conflicts
        row['근거'] = f"토지이음 {z} · {row['근거']} " + row['기준일'] + ' · ' + ', '.join(sources)
    return rows


def combine_rates(remote, local):
    merged = dict(remote or {})
    for key in ('건폐율', '용적률'):
        if not merged.get(key) and key not in merged.get('충돌', []) and (local or {}).get(key):
            merged[key] = local[key]
            merged['근거'] = (merged.get('근거', '') + ' · ' + key + ' 등록표 ' +
                            local.get('근거', local.get('지자체', ''))).strip(' ·')
    return merged


def parse_gy(t, keep_empty=False):
    """토지이음 건폐율·용적률 응답(HTML) → {용도지역명: {...}}."""
    import html as html_mod
    val = lambda k, c: (re.search(r'id="%s_%s"\s+value="\s*([^"]*?)\s*"' % (k, c), t) or [None, ''])[1]
    plain = re.sub(r'\s+', ' ', html_mod.unescape(re.sub(r'<[^>]+>', ' | ', re.sub(r'<script.*?</script>', '', t, flags=re.S))))
    law = lambda what: re.search(r'([가-힣 ]*도시계획\s*조례)[ |]+(제\d+조)[^(]{0,40}\(용도지역\s*안에서의\s*%s\)' % what, plain)
    g, y = law('건폐율'), law('용적률')
    basis = ''
    if g or y:
        name = (g or y).group(1).strip()
        arts = '·'.join(m.group(2) for m in (g, y) if m)
        basis = f'{name} {arts}'
    day = (re.search(r'규제 법령 기준일\s*:\s*([\d.]+)', plain) or [None, ''])[1]
    out = {}
    for c in dict.fromkeys(re.findall(r'id="car_ucode"\s+value="(\w+)"', t)):
        nm, gv, yv = val('car_uname', c), val('gun_basic', c), val('yong_basic', c)
        def number(v, upper):
            if re.fullmatch(r'\d+(?:\.\d+)?', v) and 0 < float(v) <= upper:
                return float(v)
        gv, yv = number(gv, 100), number(yv, 5000)
        if nm and (gv or yv or keep_empty):
            out[nm] = {'건폐율': gv, '용적률': yv, '근거': basis or '토지이음', '기준일': day, 'code': c}
    return out


def to_cad_lines(p, site_area_m2=None, today=None, setback=None):
    """도곽 우측에 넣을 줄 목록. 확인이 안 된 값은 그대로 '확인 필요'로 남긴다."""
    d = today or datetime.date.today().isoformat()
    L = ['[토지이용계획]']
    L.append('소재지 : ' + (p['소재지'] or '확인 필요'))
    if site_area_m2:
        L.append(f'사업대상지 면적 : {site_area_m2:,.2f} ㎡ (CAD 실측)')
    if p['면적']:
        L.append(f'토지이음 면적 : {p["면적"]} ㎡')
    L.append('용도지역 : ' + (' / '.join(p['용도지역']) if p['용도지역'] else '확인 필요'))
    if p['용도지구']:
        L.append('용도지구·구역 : ' + ' / '.join(p['용도지구']))
    L.append('지구단위계획 : ' + p['지구단위계획'])
    L.append('도시계획시설 : ' + (' / '.join(p['도시계획시설']) if p['도시계획시설'] else '해당없음(확인 필요)'))
    L.append('건폐율 : ' + (f'{p["건폐율"]}%' if p['건폐율'] else '조례 확인 필요'))
    L.append('용적률 : ' + (f'{p["용적률"]}%' if p['용적률'] else '조례 확인 필요'))
    from .ordinance import setback_lines
    L.extend(setback_lines(setback))
    L.append(f'※ 출처 : 토지이음, 조회 {d}. 법적 확정값 아님')
    return L

SAMPLE = """소재지 예시시 예시구 예시동 123-1
지목 대
면적 1,234.5 ㎡
「국토의 계획 및 이용에 관한 법률」에 따른 지역·지구등
 제2종일반주거지역, 지구단위계획구역, 중로2류(폭 15m~20m)(접함), 소로3류(접함)
다른 법령 등에 따른 지역·지구등
 상대보호구역<교육환경 보호에 관한 법률>, 가축사육제한구역
행위제한내용
 건폐율 60% 이하, 용적률 250% 이하
"""

if __name__ == '__main__':
    src = sys.argv[1] if len(sys.argv) > 1 else None
    text = open(src, encoding='utf-8').read() if src else SAMPLE
    p = parse(text)
    print("── 추출 결과 ──")
    for k, v in p.items():
        print(f"  {k:12} {v}")
    print("\n── 도곽 우측 문구 ──")
    for line in to_cad_lines(p, 81522.7, '2026-09-28'):
        print("  " + line)
    json.dump(p, open('eum_parsed.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

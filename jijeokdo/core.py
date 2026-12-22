# -*- coding: utf-8 -*-
"""자료 읽기 · 기하 계산 · 축척/회전 산정."""
import os, math, json, glob
import shapefile                      # pyshp
from shapely.geometry import shape, Polygon, Point, LineString
from shapely.ops import unary_union, linemerge
from shapely.affinity import affine_transform, rotate as _rot

S = 1000.0                            # m -> mm
RAIL_CODES = {'UQS500', 'UQS510', 'UQS520'}
CODE_GROUP = [('UQS1', '도로'), ('UQS2', '광장·주차'), ('UQS3', '자동차정류장'),
              ('UQS4', '운하·궤도'), ('UQS5', '철도'), ('UQS0', '교통시설'),
              ('UQT', '공간시설(공원·녹지)'), ('UQU', '유통·공급시설'),
              ('UQV', '공공·문화체육시설'), ('UQW', '방재시설'),
              ('UQX', '보건위생시설'), ('UQY', '환경기초시설'), ('UQQ', '기타 도시계획시설')]


def facil_label(rec_or_code):
    """시설 코드를 사람이 읽는 이름으로. 모르면 계열 이름 + 코드로 남긴다."""
    if isinstance(rec_or_code, dict):
        if rec_or_code.get('facil_name'):
            return rec_or_code['facil_name']
        code = rec_or_code.get('code', '')
    else:
        code = rec_or_code or ''
    if code in FACIL_NAME:
        return FACIL_NAME[code]
    for pre, nm in CODE_GROUP:
        if code.startswith(pre):
            return f'{nm}'
    return '미확인시설'
ROAD_JIMOK = {'도', '구', '천', '제', '철', '수'}

ZONE_NAME = {
    'UQA111': '제1종전용주거지역', 'UQA112': '제2종전용주거지역', 'UQA121': '제1종일반주거지역',
    'UQA122': '제2종일반주거지역', 'UQA123': '제3종일반주거지역', 'UQA130': '준주거지역',
    'UQA210': '중심상업지역', 'UQA220': '일반상업지역', 'UQA230': '근린상업지역',
    'UQA240': '유통상업지역', 'UQA310': '전용공업지역', 'UQA320': '일반공업지역',
    'UQA330': '준공업지역', 'UQA410': '보전녹지지역', 'UQA420': '생산녹지지역',
    'UQA430': '자연녹지지역'}
FACIL_NAME = {
    'UQS100': '도로', 'UQS103': '도로(보행자계열)', 'UQS107': '보행자우선도로',
    'UQS111': '광로1류', 'UQS112': '광로2류', 'UQS113': '광로3류', 'UQS114': '대로1류',
    'UQS115': '대로2류', 'UQS116': '대로3류', 'UQS117': '중로1류', 'UQS118': '중로2류',
    'UQS119': '중로3류', 'UQS120': '소로1류', 'UQS121': '소로2류', 'UQS122': '소로3류',
    'UQS123': '소로4류', 'UQS190': '도로시설기타', 'UQS200': '광장계열(미확인)',
    'UQS210': '광장계열2(미확인)', 'UQS500': '철도', 'UQS510': '일반철도', 'UQS520': '도시철도'}


def zone_label(rec):
    return rec.get('zone_name') or ZONE_NAME.get(rec.get('code'), rec.get('code', '?'))


def jimok(jibun):
    import re
    return (re.sub(r'^[\d\-산 ]+', '', jibun or '').strip() or '?')


def find_shapefiles(data_dir):
    """LDREG / UQ111 / UQ161 shapefile 경로를 찾는다."""
    out = {}
    for key, pat in [('LDREG', 'LSMD_CONT_LDREG*'), ('UQ111', 'LSMD_CONT_UQ111*'),
                     ('UQ161', 'LSMD_CONT_UQ161*')]:
        hits = glob.glob(os.path.join(data_dir, '**', pat + '.shp'), recursive=True)
        if hits:
            out[key] = sorted(hits)[0]
    return out


def read_layer(path, bbox=None, fields=('JIBUN', 'PNU', 'MNUM')):
    """shapefile을 읽어 [(속성dict, shapely geom)] 로 돌려준다. bbox는 (minx,miny,maxx,maxy) m."""
    out = []
    with shapefile.Reader(path, encoding='cp949', encodingErrors='ignore') as r:
        names = [f[0] for f in r.fields[1:]]
        idx = {n: names.index(n) for n in fields if n in names}
        for sr in r.iterShapeRecords(bbox=bbox) if bbox else r.iterShapeRecords():
            try:
                g = shape(sr.shape.__geo_interface__).buffer(0)
            except Exception:
                continue
            if g.is_empty:
                continue
            rec = {k: (sr.record[i] or '') for k, i in idx.items()}
            if 'MNUM' in rec and len(str(rec['MNUM'])) >= 26:
                rec['code'] = str(rec['MNUM'])[20:26]
            for q in ([g] if g.geom_type == 'Polygon' else list(g.geoms)):
                if q.geom_type == 'Polygon' and not q.is_empty:
                    out.append((rec, q))
    return out


def clip_to_bbox(items, bbox, pad=0.0):
    """받은 도형을 요청 범위로 자른다.

    브이월드도 shapefile도 bbox에 **걸치는 도형을 통째로** 준다. 지하철 노선이나
    광역 시설은 수 km 짜리라 그대로 그리면 도면이 그 길이만큼 벌어진다.
    """
    from shapely.geometry import box as _box
    win = _box(bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    out = []
    for it in items:
        rec, g = it[0], it[-1]
        if win.contains(g):
            out.append(it)
            continue
        try:
            q = g.intersection(win)
        except Exception:
            continue
        if q.is_empty:
            continue
        for part in ([q] if q.geom_type == 'Polygon' else
                     [x for x in getattr(q, 'geoms', []) if x.geom_type == 'Polygon']):
            if part.area > 1.0:
                out.append(it[:-1] + (part,))
    return out


def to_cad(g, org):
    return affine_transform(g, [S, 0, 0, S, -org[0] * S, -org[1] * S])


def from_cad(g, org):
    return affine_transform(g, [1 / S, 0, 0, 1 / S, org[0], org[1]])


def elongation(g):
    """최소외접사각형의 세장비와 짧은 변 길이(m)."""
    mr = g.minimum_rotated_rectangle
    if mr.geom_type != 'Polygon':
        return 1.0, 0.0
    xs, ys = mr.exterior.coords.xy
    e = [math.dist((xs[i], ys[i]), (xs[i + 1], ys[i + 1])) for i in range(4)]
    L, W = max(e), min(e)
    return L / max(W, 0.01), W


ROAD_CODES = ('UQS',)      # 교통시설 계열. 따로 뺄 것을 빼고 나머지는 전부 252 해치


def water_shapes(parcels, window, wcfg=None):
    """하천·호수·바다 면(CAD 좌표). 파란 해치를 따로 칠해 사용자가 지울 수 있게 한다.

    - 하천·강·호수: 지목이 천(하천)·유(유지)·구(구거)인 필지. 지적에서 바로 나온다.
    - 바다: 바다에는 필지가 없다. 작업 범위 안에서 **필지가 없는 큰 빈 곳**을 바다로 본다
      (sea_min_m2 이상). 내륙의 미등록지가 걸리면 그것도 칠해지니 눈으로 확인한다.
    parcels: [(rec, geom)] · window: 작업 범위 Polygon (둘 다 같은 좌표계)
    """
    w = wcfg or {}
    jm = set(w.get('jimok', ['천', '유', '구']))
    unit = S * S                                   # m² → CAD 단위
    parts = [g for r, g in parcels if jimok(r.get('JIBUN')) in jm]
    sea_min = w.get('sea_min_m2', 10000) * unit
    if w.get('sea', True) and window is not None and not window.is_empty:
        # 필지 사이 틈(수 cm)이 바다로 잡히지 않게 합친 뒤 0.5 m 부풀린다
        gap = window.difference(unary_union([g for r, g in parcels]).buffer(0.5 * S))
        for q in ([gap] if gap.geom_type == 'Polygon' else list(getattr(gap, 'geoms', []))):
            if q.geom_type == 'Polygon' and q.area >= sea_min:
                parts.append(q)
    if not parts:
        return []
    u = unary_union(parts)
    min_a = w.get('min_m2', 50) * unit
    return [q for q in ([u] if u.geom_type == 'Polygon' else list(u.geoms))
            if q.geom_type == 'Polygon' and q.area >= min_a]


def classify(facil, parcels, overlap_cfg=None, thin_rail=None):
    """시설을 나눈다. 사용자 규칙(2026-09-28·29):

      - **지하철·하천·고가도로처럼 건물 블록과 겹칠 수 있는 것만** 제 레이어·제 해치.
      - 코드로 나눈 나머지 교통시설은 **전부 일반 도로와 같은 252 해치.**
      - 도시계획도로라도 **건물이 있는 블록**(대지 지목 위에 반 넘게 얹힌 것)은 칠하지 않는다.
      - 그 밖의 시설(공원·녹지·유통공급·공공문화·도시자연공원구역…)은 **선도 해치도 없다.**

    돌려주는 것
      paved   : 252 해치를 칠할 도로 계열
      planned : 건물 블록 위에 얹힌 미집행 도로(그리지 않음이 기본)
      overlap : 따로 그릴 것 [(그룹이름, (코드, 이름), geom)]

    전에는 도로가 건물 블록 검사를 건너뛰었고(51ec668), 도로가 아닌 시설이 마지막
    분기에서 252 로 떨어져 공원·도시자연공원구역 수백 ha 가 도로처럼 칠해졌다.
    """
    lot_u = unary_union([g for r, g in parcels if jimok(r.get('JIBUN')) not in ROAD_JIMOK])
    groups = overlap_cfg or []
    thin = thin_rail or {}
    paved, planned, overlap = [], [], []
    for r, g in facil:
        code = r.get('code', '') or ''
        nm = facil_label(r)
        text = f"{r.get('facil_name', '')} {nm}"
        grp = None
        for spec in groups:
            if (any(code.startswith(c) for c in spec.get('codes', []) if c)
                    or any(k in text for k in spec.get('names', []) if k)):
                grp = spec
                break
        if grp is None and code in thin.get('codes', []):
            ratio, w = elongation(g)
            if ratio >= thin.get('ratio', 20) and w <= thin.get('width_m', 40):
                # 코드가 세분되지 않아 모양으로 본 것이다. 이름에 '추정'을 남긴다.
                overlap.append((thin.get('name', '지하철·철도(추정)'), (code, nm), g))
                continue
        if grp is not None:
            overlap.append((grp['name'], (code, nm), g))
        elif code.startswith(ROAD_CODES):
            # 집행완료 **도로**는 실제 도로다(지목이 아직 '대'여도). 주차장·광장은 집행완료여도
            # 건물 블록 위에 있을 수 있어(시험에서 1.4 ha 주차장이 칠해졌다) 예외로 두지 않는다.
            done = r.get('exec') == '집행완료' and code.startswith('UQS1')
            if not done and not lot_u.is_empty and g.intersection(lot_u).area > 0.5 * g.area:
                planned.append(((code, nm), g))       # 건물 블록 위 → 칠하지 않는다
            else:
                paved.append(((code, nm), g))
        # 그 밖의 시설은 버린다(그리지 않는다)
    return paved, planned, overlap


def _edge_setbacks(poly, road_geom, d_road, d_other):
    """변마다 공지 거리. 변을 따라 다섯 곳을 찍어 세 곳 이상이 도로에 붙어 있으면 도로변."""
    cs = list(poly.exterior.coords)
    out = []
    for i in range(len(cs) - 1):
        seg = LineString([cs[i], cs[i + 1]])
        if seg.length < 1:
            out.append(None)
            continue
        hit = sum(1 for f in (0.15, 0.35, 0.5, 0.65, 0.85)
                  if seg.interpolate(f, normalized=True).distance(road_geom) < 1.0 * S)
        out.append(d_road if hit >= 3 else d_other)
    return out


def _mitre_inset(poly, d, limit=5.0):
    """경계를 안쪽으로 d 만큼 평행 이동. 모서리는 각지게(둥글리지 않는다)."""
    g = poly.buffer(-d, join_style=2, mitre_limit=limit)
    if g.is_empty:
        return g
    return g


def straight_inset(poly, road_geom, d_road, d_other):
    """대지안의 공지선 = 대지경계선을 안쪽으로 평행 이동한 선. 모서리는 각지게.

    변마다 거리가 다를 수 있다(도로변 d_road, 인접대지 d_other).

    전에는 변마다 띠를 만들어 뺐는데, 띠를 변의 양끝으로 d 만큼 늘려서 모서리를 깎은 짧은 변
    (1~2 m)의 띠가 옆 변의 공지선 안쪽까지 파고들어 삐죽한 홈이 생겼다(2026-10-06 사용자 지적).
    지금은:
      - 거리가 모두 같으면 경계 전체를 한 번에 평행 이동한다.
      - 다르면 작은 거리로 전체를 평행 이동한 뒤, 거리가 더 큰 변만 그 변의 띠를 더 뺀다.
        띠의 양끝은 이웃 변의 평행 이동선과 만나는 점(모서리 점)에서 끊는다 — 늘리지 않는다.
    """
    from shapely.geometry import MultiPoint
    from shapely.geometry.polygon import orient
    poly = orient(poly, 1.0)                              # 반시계. 안쪽이 진행 방향의 왼쪽
    ds = _edge_setbacks(poly, road_geom, d_road, d_other)
    cs = list(poly.exterior.coords)[:-1]
    keep = [i for i, d in enumerate(ds) if d is not None]  # 길이 0 인 변은 뺀다
    pts = [cs[i] for i in keep]
    dd = [ds[i] for i in keep]
    n = len(pts)
    if n < 3:
        return poly
    dmin = min(dd)
    base = _mitre_inset(poly, dmin)
    if base.is_empty or max(dd) - dmin < 1e-6:
        return base
    # 변 i: pts[i] → pts[i+1]. 안쪽 법선과 평행 이동선
    nrm, dirs = [], []
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        L = math.hypot(x1 - x0, y1 - y0)
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        dirs.append((ux, uy))
        nrm.append((-uy, ux))

    def corner(j):
        """꼭짓점 j 에서 앞 변(j-1)과 뒤 변(j)의 평행 이동선이 만나는 점. (앞 변 끝, 뒤 변 시작)"""
        a, b = (j - 1) % n, j
        px, py = pts[j]
        ax, ay = px + nrm[a][0] * dd[a], py + nrm[a][1] * dd[a]
        bx, by = px + nrm[b][0] * dd[b], py + nrm[b][1] * dd[b]
        cr = dirs[a][0] * dirs[b][1] - dirs[a][1] * dirs[b][0]
        if abs(cr) < 1e-9:                                # 일직선: 만나는 점이 없다
            return (ax, ay), (bx, by)
        t = ((bx - ax) * dirs[b][1] - (by - ay) * dirs[b][0]) / cr
        mx, my = ax + dirs[a][0] * t, ay + dirs[a][1] * t
        if math.hypot(mx - px, my - py) > 5.0 * max(dd[a], dd[b]):   # 너무 뾰족하면 끊는다
            return (ax, ay), (bx, by)
        return (mx, my), (mx, my)

    cor = [corner(j) for j in range(n)]
    strips = []
    for i in range(n):
        if dd[i] - dmin < 1e-6:
            continue                                      # 작은 거리는 base 가 이미 뺐다
        j = (i + 1) % n
        quad = [pts[i], pts[j], cor[j][0], cor[i][1]]
        g = Polygon(quad)
        if not g.is_valid or g.area <= 0:                 # 공지 거리보다 짧은 변: 네 점을 감싼 것으로
            g = MultiPoint(quad).convex_hull
        if g.geom_type == 'Polygon' and g.area > 0:
            strips.append(g)
    out = base.difference(unary_union(strips)) if strips else base
    return out


def rotation_candidates(poly, min_edge_m=20.0):
    # 여러 대지: 장축은 전체를 감싸는 볼록 껍질에서, **변 정렬은 실제 대지 변에서** 뽑는다.
    # 껍질의 변은 대지 사이를 가로지르는 가짜 변이라 실제 변과 어긋난다(시험 구역에서 0.7°).
    parts = [poly] if poly.geom_type == 'Polygon' else list(poly.geoms)
    if poly.geom_type != 'Polygon':
        poly = poly.convex_hull
    out = [('정북', 0.0)]
    mrr = poly.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)
    e = max(((math.dist(c[i], c[i + 1]),
              math.degrees(math.atan2(c[i + 1][1] - c[i][1], c[i + 1][0] - c[i][0])))
             for i in range(4)))
    out.append(('최소회전사각 장축', ((90 - e[1] + 45) % 90) - 45))
    segs = []
    for part in parts:
        cs = list(part.exterior.coords)
        for i in range(len(cs) - 1):
            L = math.dist(cs[i], cs[i + 1])
            if L < min_edge_m * S:
                continue
            ang = math.degrees(math.atan2(cs[i + 1][1] - cs[i][1], cs[i + 1][0] - cs[i][0]))
            segs.append((L, ((90 - ang + 45) % 90) - 45))
    segs.sort(reverse=True)
    for L, a in segs[:3]:
        out.append((f'{L / S:.0f}m 변 정렬', a))
    w = {}
    for L, a in segs:
        w[round(a, 1)] = w.get(round(a, 1), 0) + L
    if w:
        out.append(('지배 방향', max(w.items(), key=lambda kv: kv[1])[0]))
    seen, uniq = {}, []
    for nm, a in out:
        k = round(a, 2)
        if abs(a) > 45:
            continue
        if k in seen:
            # 같은 각도가 이미 있다. 그것이 변 정렬이 아니면 이름을 변 정렬로 바꾼다 — 우선순위가
            # 이름으로 정해지는데, 긴 변의 각도가 장축과 같으면 '변 정렬'이 지워져 밀렸다
            # (시험 구역 A-4: 218 m 변이 장축과 같은 +34.12° 라 63 m 변에 밀림. 2026-10-06).
            j = seen[k]
            if '변 정렬' in nm and '변 정렬' not in uniq[j][0]:
                uniq[j] = (nm, uniq[j][1])
            continue
        seen[k] = len(uniq)
        uniq.append((nm, a))
    # 90° 눕힌 방향도 후보로 둔다(긴 쪽을 도곽 가로에 맞춤). ±45° 를 조금 넘는 것만 — ALT_LIMIT 이내.
    # 회전 예시: 전체 도곽 회전 -46.6° (= +43.4° - 90°). ±45° 로만 막으면
    # 세로로 긴 대지가 가로 도곽에 안 들어가 축척이 한 단계 커진다.
    for nm, a in list(uniq):
        alt = a - 90 if a > 0 else a + 90
        k = round(alt, 2)
        if a != 0 and abs(alt) <= ALT_LIMIT and k not in seen:
            seen[k] = len(uniq)
            uniq.append((f'{nm}·눕힘', alt))
    return uniq


ALT_LIMIT = 50.0      # 눕힌 회전 후보의 한계(도). 설정 scale.rot_alt_limit 로 바꾼다


def _edge_order(name):
    return -int(name.split('m')[0]) if '변 정렬' in name else 0


def pick_scale(site, roads, frame_mm, ladder, road_show_m=25.0, margin_m=0.0,
               prefer='edge_align', force=None):
    """대지 + 사방 접도 도로가 프레임에 들어가는 축척·회전을 고른다.

    force(기하 축척)를 주면 그 축척으로 고정하고 회전만 고른다 — 사용자가 앱에서 고른 축척.
    그 축척에 들어가는 회전을 먼저, 없으면 원래 순서대로.
    """
    if force:
        ladder = [force]
    ring = site.buffer(road_show_m * S)
    touch = [g.intersection(ring) for g in roads if g.intersects(site.buffer(1 * S))]
    need = unary_union([site] + [t for t in touch if not t.is_empty])
    fw, fh = frame_mm
    rows, best = [], None
    for nm, a in rotation_candidates(site):
        # 도면은 +a 로 돌려 넣는다(place_sheet 의 INSERT 회전). 재는 것도 같은 방향이어야 한다.
        # 전에는 -a 로 재서, 실제로는 안 들어가는 축척·회전이 뽑혔다(2026-10-06 시험 구역에서 드러남).
        b = _rot(need, a, origin=need.centroid).bounds
        # 도로가 한쪽에만 있어도 실제 삽입 기준점은 회전한 대지의 외접 상자 중심이다.
        sb = _rot(site, a, origin=need.centroid).bounds
        mx, my = (sb[0] + sb[2]) / 2, (sb[1] + sb[3]) / 2
        wm = 2 * (max(mx - b[0], b[2] - mx) / S + margin_m)
        hm = 2 * (max(my - b[1], b[3] - my) / S + margin_m)
        pick = next((d for d in ladder if wm <= fw / 1000 * d and hm <= fh / 1000 * d), None)
        rows.append({'name': nm, 'deg': a, 'w': wm, 'h': hm, 'scale': pick,
                     'occ': (None if not pick else
                             (wm / (fw / 1000 * pick) * 100, hm / (fh / 1000 * pick) * 100))})
        if pick:
            if prefer == 'north':
                score = (pick, abs(a))
            else:
                rank = 0 if '변 정렬' in nm else (1 if nm in ('최소회전사각 장축', '지배 방향') else 2)
                score = (pick, rank, _edge_order(nm), abs(a))
            if best is None or score < best[0]:
                best = (score, nm, a, pick)
    if best is None:
        if force:      # 고른 축척에 아무 회전도 안 들어간다 — 그래도 그 축척으로, 회전은 선호대로
            for r_ in rows:
                r_['occ'] = (r_['w'] / (fw / 1000 * force) * 100, r_['h'] / (fh / 1000 * force) * 100)
            # 고정 축척에서 접도부 여유만 부족한 경우에도 대지 자체가 잘리면 안 된다.
            _, angle, _ = pick_cover(site, frame_mm, force, prefer)
            r0 = next(r for r in rows if r['deg'] == angle)
            return rows, (r0['name'], r0['deg'], force)
        return rows, ('정북', 0.0, ladder[-1])
    return rows, (best[1], best[2], best[3])


def view_center(geom, rot):
    """도곽 프레임 가운데에 놓을 점(원래 좌표). rot 만큼 돌렸을 때 **외곽 상자의 중심**이다.

    무게중심을 가운데 두면 비대칭 대지는 한쪽이 잘린다. '들어가는가'는 외곽 상자로 재므로
    놓는 것도 상자 중심이어야 한다(2026-10-06 — 시험 구역에서 계산상 들어가는데 벗어났다).
    """
    c = geom.centroid
    b = _rot(geom, rot, origin=c).bounds
    p = _rot(Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), -rot, origin=c)
    return p.x, p.y


def pick_cover(site, frame_mm, d, prefer='edge_align'):
    """기하 축척 d 에서 대지를 프레임 가운데 두었을 때, 대지가 가장 많이 들어가는 회전.

    개별 도곽용. 전체 도곽과 달리 대지가 조금 잘려도 된다(회전 예시 —
    개별 도곽 1/900 에서 A-4 는 95% 만 들어간다). 돌려주는 것: (회전 이름, 각도, 들어가는 비율)
    들어가는 비율이 같으면(1% 단위) 변 정렬 > 장축·지배 방향 > 정북, 그다음 작은 각도.
    """
    from shapely.geometry import box
    fw, fh = frame_mm
    c = site.centroid
    w, h = fw / 1000 * d * S, fh / 1000 * d * S
    best = None
    for idx, (nm, a) in enumerate(rotation_candidates(site)):
        q = _rot(site, a, origin=c)                                   # 도면과 같은 방향(+a)
        b = q.bounds                                                  # 외곽 상자 중심을 프레임 가운데에
        mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        cov = q.intersection(box(mx - w / 2, my - h / 2, mx + w / 2, my + h / 2)).area / site.area
        if prefer == 'north':
            rank = 0
        else:
            rank = 0 if '변 정렬' in nm else (1 if nm in ('최소회전사각 장축', '지배 방향') else 2)
        # 같이 다 들어가면 후보 순서대로 — 변 정렬은 긴 변부터 나온다("가장 긴 선이 가로나 세로로").
        # 눕힌 후보는 맨 뒤라 꼭 필요할 때만 뽑힌다.
        score = (cov < 1 - 1e-9, -round(cov, 2), rank, idx)
        if best is None or score < best[0]:
            best = (score, nm, a, cov)
    return best[1], best[2], best[3]


def pick_each_scale(sites, frame_mm, ladder, cover_min=0.9, prefer='edge_align'):
    """개별 도곽들이 같이 쓸 축척: **모든 대지가 cover_min 이상 들어가는** 가장 큰 축척(작은 분모)."""
    for d in ladder:
        # 0.1% 는 봐준다 — 다 들어가도 면적 비가 0.99999… 로 나온다
        if all(pick_cover(g, frame_mm, d, prefer)[2] >= cover_min - 0.001 for g in sites):
            return d
    return ladder[-1]


def _edge_runs(site, paved_u, near_m, step_m, turn_deg):
    """경계를 변(꼭지점 사이)으로 끊고, 도로에 접한 변만 돌려준다.

    접선을 재서 모서리를 찾으면 2m 간격에서는 각이 뭉개진다. 폴리라인이 가진
    꼭지점을 그대로 쓴다. 이어지는 변이 거의 같은 방향이면 한 변으로 합친다.
    """
    cs = list(site.exterior.coords)
    edges = []
    for i in range(len(cs) - 1):
        (x0, y0), (x1, y1) = cs[i], cs[i + 1]
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-6:
            continue
        edges.append({'a': (x0, y0), 'b': (x1, y1), 'len': L,
                      'dir': (math.degrees(math.atan2(y1 - y0, x1 - x0))) % 180})
    # 거의 같은 방향으로 이어지는 변은 한 변으로 본다
    merged = []
    for e in edges:
        if merged:
            prev = merged[-1]
            if abs(((e['dir'] - prev['dir'] + 90) % 180) - 90) <= turn_deg:
                prev['b'] = e['b']
                prev['len'] += e['len']
                continue
        merged.append(dict(e))
    if len(merged) > 1:
        first, last = merged[0], merged[-1]
        if abs(((first['dir'] - last['dir'] + 90) % 180) - 90) <= turn_deg:
            last['b'] = first['b']
            last['len'] += first['len']
            merged.pop(0)
    out = []
    for e in merged:
        (x0, y0), (x1, y1) = e['a'], e['b']
        k = max(2, int(e['len'] / (step_m * S)))
        pts = [Point(x0 + (x1 - x0) * i / k, y0 + (y1 - y0) * i / k) for i in range(k + 1)]
        hit = [p for p in pts if p.distance(paved_u) < near_m * S]
        if len(hit) >= 2:
            e['near_ratio'] = len(hit) / len(pts)
            e['pts'] = pts
            out.append(e)
    return out


SAME_GAP_M = 60.0     # 같은 방향·같은 글자의 도로폭 주기는 이 거리 안에 하나만


def _cross_width(paved_u, mid, ux, uy, near_m, max_w_m, stepd=0.25):
    """한 점에서 법선을 양쪽으로 훑어, 경계에 가장 가까운 도로 구간을 돌려준다."""
    # 같은 25cm 측점을 한 번에 검사한다. 연속한 내부 구간의 첫 점과 끝점만 사용한다.
    import numpy as np
    from shapely import contains_xy
    span = (near_m + max_w_m) * S
    step = stepd * S
    t = np.arange(-span, span + 1e-6, step)
    mask = contains_xy(paved_u, mid.x + ux * t, mid.y + uy * t)
    cuts = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    hits = [(t[i], t[j-1]) for i, j in cuts.reshape(-1, 2)]
    if not hits:
        return None
    return min(hits, key=lambda r: min(abs(r[0]), abs(r[1])))


def road_width_labels(paved_u, site, near_m=25.0, min_run_m=8.0, step_m=2.0,
                      max_w_m=40.0, min_gap_m=15.0, turn_deg=25.0, split_m=90.0,
                      min_near_ratio=0.5):
    """대지 경계에 접한 도로마다, 그 변 위에 폭을 적는다.

    paved_u 에는 **도곽에 남는 도로**(모든 대지 밖의 도로)를 준다. 대지 안의 도로는 도곽 블록에서
    지워지므로 거기에 글자를 넣으면 빈 자리에 글자만 남는다(2026-10-06 사용자 지적).
    """
    if site.geom_type != 'Polygon':      # 여러 대지 → 대지마다 재서 모은다
        out = []
        for part in site.geoms:
            for lab in road_width_labels(paved_u, part, near_m, min_run_m, step_m, max_w_m,
                                         min_gap_m, turn_deg, split_m, min_near_ratio):
                # 두 대지 사이 도로는 양쪽에서 한 번씩 잰다. 가까운 것, 그리고 같은 도로를 따라
                # 같은 글자가 잇달아 붙는 것("12M 도로12M 도로")은 하나만 남긴다.
                if any(abs(((lab[3] - o[3] + 90) % 180) - 90) < 20
                       and (math.hypot(lab[1] - o[1], lab[2] - o[2]) < min_gap_m * S
                            or (lab[0] == o[0]
                                and math.hypot(lab[1] - o[1], lab[2] - o[2]) < SAME_GAP_M * S))
                       for o in out):
                    continue
                out.append(lab)
        return out
    out = []
    for e in _edge_runs(site, paved_u, near_m, step_m, turn_deg):
        if e['len'] < min_run_m * S or e['near_ratio'] < min_near_ratio:
            continue
        (x0, y0), (x1, y1) = e['a'], e['b']
        tx, ty = (x1 - x0) / e['len'], (y1 - y0) / e['len']
        ux, uy = ty, -tx                                  # 변의 법선
        parts = max(1, int(e['len'] / (split_m * S)))     # 아주 긴 변은 나눈다
        for pi in range(parts):
            f0 = pi / parts
            # 한 점에서만 재면 교차로에서 폭이 부풀어 오른다. 변을 따라 여러 번 재고 중앙값.
            shots = []
            for q in (0.2, 0.35, 0.5, 0.65, 0.8):
                f = f0 + q / parts
                mid = Point(x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
                r = _cross_width(paved_u, mid, ux, uy, near_m, max_w_m)
                if r:
                    shots.append((r, mid))
            if not shots:
                continue
            shots.sort(key=lambda sh: sh[0][1] - sh[0][0])
            rr, mid = shots[len(shots) // 2]
            w = rr[1] - rr[0]
            if w < 2 * S or w > max_w_m * S:
                continue
            c = (rr[0] + rr[1]) / 2
            px, py = mid.x + ux * c, mid.y + uy * c
            ang = math.degrees(math.atan2(ty, tx))
            ang = ang - 180 if ang > 90 else (ang + 180 if ang < -90 else ang)
            # 가까우면서 방향까지 같은 것만 중복으로 본다(다른 변은 남긴다)
            if any(math.hypot(px - o[1], py - o[2]) < min_gap_m * S
                   and abs(((ang - o[3] + 90) % 180) - 90) < 20 for o in out):
                continue
            out.append((f"{max(2, int(round(w / S / 2) * 2))}M 도로", px, py, ang))
    return out


def road_centerlines(paved_u, site, extend_m=10.0, join=True, **kw):
    """대지 경계에 **닿는** 도로마다 도로 중앙선(LineString 목록).

    조각을 재고(_center_pieces), 교차로·코너에서 양쪽 도로의 중앙선을 반지름 0 으로 잇는다
    (join_centerlines). paved_u 는 도로폭 주기와 같은 '도곽에 남는 도로'(도로확폭 포함)를 준다.
    """
    pieces = _center_pieces(paved_u, site, extend_m=extend_m, **kw)
    return _clean_frontages(join_centerlines(pieces, paved_u), paved_u) if join else pieces


def _clean_frontages(lines, road):
    """서로 다른 변에서 잰 동일 도로의 겹친 끝과 모따기에서 생긴 짧은 중복을 정리한다."""
    from shapely.ops import substring
    lines = sorted(lines, key=lambda l: l.length, reverse=True)
    kept = []
    for line in lines:
        # 모따기에서 생긴 가짜 가지는 긴 선의 코너를 가로지르며 대부분 같은 자리를 지난다.
        if line.length <= 30*S and any(
                other.length > 2*line.length and line.crosses(other)
                and any(Point(p).distance(line) < 2.5*S for p in list(other.coords)[1:-1])
                and line.intersection(other.buffer(1.5*S)).length > 0.75*line.length
                for other in kept):
            continue
        kept.append(line)

    def splice(a, b):
        # 두 끝이 상대 선 위에 있고 그 사이의 선형도 같아야 한다. 평행 도로와 T자는 유지한다.
        if a.distance(b) > 0.6*S:
            return
        for i in (0, -1):
            p = Point(a.coords[i])
            if p.distance(b) > 0.6*S:
                continue
            for j in (0, -1):
                q = Point(b.coords[j])
                if q.distance(a) > 0.6*S or p.distance(q) < 2*S:
                    continue
                x = a if i else LineString(list(a.coords)[::-1])
                y = b if not j else LineString(list(b.coords)[::-1])
                u, v = x.project(q), y.project(p)
                if min(u, y.length-v, x.length-u, v) < S:
                    continue
                if substring(x, u, x.length).hausdorff_distance(substring(y, 0, v)) > 0.7*S:
                    continue
                # 겹치는 구간을 한 번만 남긴다. 접속부가 도로를 벗어나면 보류한다.
                tail = list(substring(y, v, y.length).coords)
                link = LineString([x.coords[-1], tail[1]])
                merged = LineString(list(x.coords) + tail[1:])
                if merged.is_simple and road.covers(link):
                    return merged

    out = []
    for line in kept:
        k = 0
        while k < len(out):
            merged = splice(line, out[k])
            if merged is None:
                k += 1
            else:
                line = merged
                out.pop(k)
                k = 0
        out.append(line)
    return out


def _end_ray(ln, at_start, look_m=10.0):
    """중앙선 한쪽 끝과 바깥으로 향하는 단위 방향(끝에서 look_m 안쪽 점 → 끝)."""
    cs = list(ln.coords)
    d = min(look_m * S, ln.length)
    if at_start:
        p, q = cs[0], ln.interpolate(d)
    else:
        p, q = cs[-1], ln.interpolate(ln.length - d)
    vx, vy = p[0] - q.x, p[1] - q.y
    n = math.hypot(vx, vy) or 1.0
    return p, (vx / n, vy / n)


def _line_x(p, d, q, e):
    """p + t d 와 q + u e 가 만나는 (t, u). 평행이면 None."""
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-9:
        return None
    wx, wy = q[0] - p[0], q[1] - p[1]
    return (wx * e[1] - wy * e[0]) / den, (wx * d[1] - wy * d[0]) / den


def _unit(a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(vx, vy) or 1.0
    return vx / n, vy / n


def _angle(d, e):
    """두 방향이 이루는 각(0~90°, 방향 무시)."""
    return math.degrees(math.asin(min(1.0, abs(d[0] * e[1] - d[1] * e[0]))))


def sharpen_centerline(ln, tol_m=0.5, leg_m=6.0, corner_deg=15.0, reach_m=20.0):
    """한 조각 안의 모서리를 날카롭게: 긴 변(leg) 사이의 자잘한 점을 두 변 연장선의 교점 하나로.
    끝에 방향이 꺾인 짧은 갈고리는 버린다. (대지 모퉁이를 감싸는 도로, 예시 경계)"""
    pts = list(ln.simplify(tol_m * S).coords)
    segs = [(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
    legs = [k for k, (u, v) in enumerate(segs) if math.dist(u, v) >= leg_m * S]
    if not legs:
        return ln
    out = []
    k0 = legs[0]
    d0 = _unit(*segs[k0])
    head = pts[:k0 + 1]
    if k0 > 0 and _angle(_unit(head[0], head[-1]), d0) > corner_deg:
        head = [pts[k0]]                                   # 시작쪽 갈고리
    out.extend(head)
    for la, lb in zip(legs, legs[1:]):
        A, B = segs[la], segs[lb]
        da, db = _unit(*A), _unit(*B)
        X = None
        if _angle(da, db) >= corner_deg:
            r = _line_x(A[0], da, B[0], db)
            if r:
                tA, tB = r
                X = (A[0][0] + tA * da[0], A[0][1] + tA * da[1])
                if not (0 < tA and tB < math.dist(*B)
                        and math.dist(X, A[1]) <= reach_m * S and math.dist(X, B[0]) <= reach_m * S):
                    X = None
        if X is not None:
            out.append(X)
        else:
            out.extend(pts[la + 1:lb + 1])
    k1 = legs[-1]
    tail = pts[k1 + 1:]
    if len(tail) > 1 and _angle(_unit(tail[0], tail[-1]), _unit(*segs[k1])) > corner_deg:
        tail = [tail[0]]                                   # 끝쪽 갈고리
    out.extend(tail)
    clean = [out[0]] + [q for k, q in enumerate(out[1:]) if math.dist(q, out[k]) > 1e-6]
    return LineString(clean) if len(clean) > 1 else ln


def _sharpen2(ln):
    """짧은 변(6 m)부터, 그다음 긴 변(15 m) 사이에 남은 6~15 m 꺾임까지 교점 하나로(단일 교차점)."""
    return sharpen_centerline(sharpen_centerline(ln), leg_m=15.0)


def _ends(lines):
    out = []
    for i, ln in enumerate(lines):
        for st in (True, False):
            p, d = _end_ray(ln, st)
            out.append((i, st, p, d))
    return out


def _put_end(cs, st, p, d, X):
    """끝점을 X 로: 앞으로 늘리거나(앞에 있으면) 끝점을 옮긴다(조금 뒤면)."""
    ahead = (X[0] - p[0]) * d[0] + (X[1] - p[1]) * d[1]
    if st:
        cs.insert(0, X) if ahead >= 0 else cs.__setitem__(0, X)
    else:
        cs.append(X) if ahead >= 0 else cs.__setitem__(-1, X)


def _merge(parts):
    m = linemerge([g for g in parts if g.length > 0])
    return [m] if m.geom_type == 'LineString' else list(m.geoms)


def join_centerlines(lines, road, reach_m=30.0, corner_deg=20.0, straight_deg=10.0,
                     offset_m=1.5, gap_m=60.0, back_m=2.0, in_road_m=1.0):
    """교차로에서 끊긴 중앙선을 잇는다(사용자 2026-11-05: 코너는 양 도로 중앙선을 반지름 0 으로
    fillet 해 사거리 중앙을 지나게).

    1. 관통: 같은 도로가 교차로를 건너 이어지면(마주 보는 거의 한 줄) 끝끼리 곧게 잇는다.
    2. 코너: 꺾이는 두 도로는 두 끝의 연장선이 만나는 점까지 늘려 꼭짓점 하나로(반지름 0).
    3. T자: 그래도 남은 끝은 앞쪽 다른 중앙선까지 늘려 닿게 한다(사거리 중앙에서 만난다).
    잇는 선은 도로 안(경계 in_road_m 여유)이어야 하고, reach_m 보다 멀거나 엇갈린 것은 잇지 않는다.
    """
    lines = [_sharpen2(ln) for ln in lines]
    if len(lines) < 2:
        return lines
    zone = road.buffer(in_road_m * S)
    inside = lambda *pts: zone.contains(LineString(pts))

    # 1) 관통
    ends, cands = _ends(lines), []
    for a in range(len(ends)):
        for b in range(a + 1, len(ends)):
            i, _, p, d = ends[a]
            j, _, q, e = ends[b]
            if i == j or d[0] * e[0] + d[1] * e[1] >= 0 or _angle(d, e) >= straight_deg:
                continue
            wx, wy = q[0] - p[0], q[1] - p[1]
            along, side = wx * d[0] + wy * d[1], abs(wx * d[1] - wy * d[0])
            if 0 < along <= gap_m * S and side <= offset_m * S and inside(p, q):
                cands.append((along, a, b))
    used, extra = set(), []
    for _, a, b in sorted(cands):
        if a not in used and b not in used:
            used.update((a, b))
            extra.append(LineString([ends[a][2], ends[b][2]]))
    lines = _merge(lines + extra)

    # 2) 코너
    ends, cands = _ends(lines), []
    for a in range(len(ends)):
        for b in range(a + 1, len(ends)):
            i, _, p, d = ends[a]
            j, _, q, e = ends[b]
            if i == j or _angle(d, e) < corner_deg:
                continue
            r = _line_x(p, d, q, e)
            if not r or not all(-back_m * S <= v <= reach_m * S for v in r):
                continue
            X = (p[0] + r[0] * d[0], p[1] + r[0] * d[1])
            if inside(p, X) and inside(q, X):
                cands.append((max(r[0], 0) + max(r[1], 0), a, b, X))
    used, coords = set(), [list(ln.coords) for ln in lines]
    for _, a, b, X in sorted(cands, key=lambda c: c[0]):
        if a in used or b in used:
            continue
        used.update((a, b))
        for k in (a, b):
            i, st, p, d = ends[k]
            _put_end(coords[i], st, p, d, X)
    lines = _merge([LineString(c) for c in coords])

    # 3) T자 — 남은 끝을 앞쪽 다른 중앙선에 닿게
    coords = [list(ln.coords) for ln in lines]
    for i, st, p, d in _ends(lines):
        s0 = (p[0] - d[0] * back_m * S, p[1] - d[1] * back_m * S)
        ray = LineString([s0, (p[0] + d[0] * reach_m * S, p[1] + d[1] * reach_m * S)])
        best = None
        for j, other in enumerate(lines):
            if j == i:
                continue
            hit = ray.intersection(other)
            for g in getattr(hit, 'geoms', [hit]):
                if g.geom_type != 'Point':
                    continue
                dist = (g.x - p[0]) * d[0] + (g.y - p[1]) * d[1]
                if (best is None or abs(dist) < abs(best[0])) and inside(p, (g.x, g.y)):
                    best = (dist, (g.x, g.y))
        if best and abs(best[0]) > 0.05 * S:
            _put_end(coords[i], st, p, d, best[1])
    # 이은 뒤에도 꼭짓점 옆에 남은 자잘한 꺾임을 한 번 더 정리한다(모퉁이)
    return [_sharpen2(g).simplify(0.05 * S) for g in _merge([LineString(c) for c in coords])]


def _center_pieces(paved_u, site, touch_m=1.0, extend_m=10.0, step_m=1.0, max_w_m=40.0,
                   min_len_m=5.0, gap_m=3.0, tol_m=0.3, min_edge_m=8.0):
    """대지 변을 따라 1 m 마다 법선으로 도로 폭을 재서 가운데 점을 잇는다. 변 양 끝에서
    extend_m 만큼 더 나간다. 교차로처럼 폭이 갑자기 달라지는 곳은 끊는다(잇기는 join_centerlines).
    """
    if site.geom_type != 'Polygon':      # 여러 대지 → 대지마다. 두 대지가 같은 도로를 보면 한 번만
        out = []
        for part in site.geoms:
            for ln in _center_pieces(paved_u, part, touch_m, extend_m, step_m, max_w_m,
                                     min_len_m, gap_m, tol_m, min_edge_m):
                if out and ln.difference(unary_union(out).buffer(0.5 * S)).length < 0.2 * ln.length:
                    continue
                out.append(ln)
        return out
    out = []
    for e in _edge_runs(site, paved_u, touch_m, step_m, 8.0):
        (x0, y0), (x1, y1) = e['a'], e['b']
        L = e['len']
        if L < min_edge_m * S:       # 교차로 모서리의 짧은 변은 엉뚱한 방향으로 긋는다(예시 경계)
            continue
        L = math.hypot(x1 - x0, y1 - y0)
        if L < min_edge_m * S:
            continue
        tx, ty = (x1 - x0) / L, (y1 - y0) / L
        ux, uy = ty, -tx
        shots = []                                        # (변 따라 거리, 폭, 가운데 점)
        f = -extend_m * S
        while f <= L + extend_m * S + 1e-6:
            mid = Point(x0 + tx * f, y0 + ty * f)
            r = _cross_width(paved_u, mid, ux, uy, touch_m, max_w_m)
            if r:
                near = 0.0 if r[0] <= 0 <= r[1] else min(abs(r[0]), abs(r[1]))
                w = r[1] - r[0]
                if near <= touch_m * S and 2 * S <= w <= max_w_m * S:
                    c = (r[0] + r[1]) / 2
                    shots.append((f, w, (mid.x + ux * c, mid.y + uy * c)))
            f += step_m * S
        front = sorted(w for f, w, _ in shots if 0 <= f <= L)
        if not front:
            continue
        wm = front[len(front) // 2]                       # 접한 구간의 대표 폭(중앙값)
        ok = [s for s in shots if abs(s[1] - wm) <= max(1.5 * S, 0.25 * wm)]
        groups, cur = [], []
        for s in ok:
            if cur and s[0] - cur[-1][0] > gap_m * S:
                groups.append(cur); cur = []
            cur.append(s)
        if cur:
            groups.append(cur)
        for g in groups:
            if len(g) < 2 or g[-1][0] - g[0][0] < min_len_m * S:
                continue
            if not any(0 <= s[0] <= L for s in g):        # 변에 닿지 않은 덩어리(연장선만)는 버린다
                continue
            ln = LineString([s[2] for s in g]).simplify(tol_m * S)
            if any(ln.difference(o.buffer(0.5 * S)).length < 0.2 * ln.length for o in out):
                continue
            out.append(ln)
    return out


def interp_elev(pts, px, py, k=5):
    if not pts:
        return None
    ds = sorted(((math.hypot(px - x, py - y), z) for x, y, z in pts))[:k]
    if ds[0][0] < 0.5:
        return ds[0][1]
    w = sum(1 / d ** 2 for d, _ in ds)
    return sum(z / d ** 2 for d, z in ds) / w


def read_topo_elev(topo_dir, org, keep_zone=None):
    """수치지형도 DXF에서 등고선·표고점 표본을 뽑는다. (CAD mm 좌표)"""
    import ezdxf
    pts = []
    for fp in sorted(glob.glob(os.path.join(topo_dir, '*.dxf'))):
        try:
            d = ezdxf.readfile(fp)
        except Exception:
            continue
        for e in d.modelspace():
            t = e.dxftype()
            try:
                if t == 'LWPOLYLINE':
                    z = float(e.dxf.elevation)
                    P = [(x, y) for x, y, *_ in e.get_points()]
                elif t == 'POLYLINE':
                    vs = e.vertices
                    if not vs:
                        continue
                    z = float(vs[0].dxf.location.z)
                    P = [(v.dxf.location.x, v.dxf.location.y) for v in vs]
                elif t == 'TEXT' and e.dxf.layer.startswith('F0027'):
                    try:
                        z = float(e.dxf.text.strip())
                    except ValueError:
                        continue
                    pts.append(((e.dxf.insert.x - org[0]) * S, (e.dxf.insert.y - org[1]) * S, z))
                    continue
                else:
                    continue
                if abs(z) < 1e-9 or not e.dxf.layer.startswith('F001'):
                    continue
                for (x, y) in P[::3]:
                    pts.append(((x - org[0]) * S, (y - org[1]) * S, z))
            except Exception:
                pass
    if keep_zone is not None:
        pts = [p for p in pts if keep_zone.contains(Point(p[0], p[1]))]
    return pts

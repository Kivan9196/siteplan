# -*- coding: utf-8 -*-
"""지적도 및 대지 생성 도구.

  prepare : 지적도 작업본 DXF를 만든다 → 사용자가 site 레이어에 경계를 그린다
  build   : 경계가 그려진 작업본으로 최종 DWG와 리포트를 만든다
  doctor  : 실행 환경을 점검한다
"""
import os, sys, collections, io, json, glob, argparse, datetime, math
import subprocess, webbrowser, shutil

if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

import yaml
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from . import core, draw, vworld, ordinance, preferences, templates, auto_topo
from .core import S

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load_cfg(path=None):
    from . import config_dir
    p = path or os.path.join(config_dir(), 'default.yaml')
    with open(p, encoding='utf-8') as f:
        cfg = yaml.safe_load(f)
    core.ALT_LIMIT = float((cfg.get('scale') or {}).get('rot_alt_limit', core.ALT_LIMIT))
    # 설치 폴더의 기존 설정(road_show_m=0)도 자동 도곽에서 접도부를 확보한다.
    sc = cfg['scale']
    if not sc.get('road_show_m'):
        sc['road_show_m'] = sc.get('auto_road_m', 20)
    return templates.configure(cfg,preferences.current()) if not path else cfg


def _to5186(lon, lat):
    from pyproj import Transformer
    return Transformer.from_crs('EPSG:4326', 'EPSG:5186', always_xy=True).transform(lon, lat)


def _to4326(x, y):
    from pyproj import Transformer
    return Transformer.from_crs('EPSG:5186', 'EPSG:4326', always_xy=True).transform(x, y)


def find_asset(kind, home=None):
    """고정 자산 폴더에서 파일을 찾는다. home/assets/<kind>/ 규약."""
    if home is None:
        if kind=='도곽':
            return preferences.current()['template'] or None
        mapping={'지적':'shp','수치지형도':'topo'}
        if kind in mapping:
            d=preferences.location(mapping[kind])
            if kind=='지적':
                return str(d) if d.is_dir() and core.find_shapefiles(str(d)) else None
            return str(d) if any(d.rglob('*.dxf')) else None
    home = home or os.environ.get('JIJEOK_HOME') or ROOT
    d = os.path.join(home, 'assets', kind)
    if not os.path.isdir(d):
        return None
    if kind == '지적':
        return d if core.find_shapefiles(d) else None
    if kind == '수치지형도':
        import glob as g
        return d if g.glob(os.path.join(d, '*.dxf')) else None
    import glob as g
    hits = sorted(g.glob(os.path.join(d, '*.dxf')))
    return hits[0] if hits else None


def _load_area(data_dir, cx, cy, radius, source='vworld'):
    """중심 좌표(5186 m) 주변 자료를 읽는다. source: vworld | shp"""
    bbox = (cx - radius, cy - radius, cx + radius, cy + radius)
    if source == 'vworld':
        d = vworld.fetch_all(bbox)
        return {'source': 'VWorld 2D데이터 API'}, bbox, d['parcel'], d['zone'], d['facil']
    shp = core.find_shapefiles(data_dir)
    missing = [k for k in ('LDREG', 'UQ111', 'UQ161') if k not in shp]
    if missing:
        raise SystemExit(f"shapefile을 찾지 못했습니다: {missing} (폴더: {data_dir})")
    parcels = core.read_layer(shp['LDREG'], bbox)
    zones = core.read_layer(shp['UQ111'], bbox)
    facil = core.read_layer(shp['UQ161'], bbox)
    return shp, bbox, parcels, zones, facil


def _fetch_area(meta, cfg, r):
    """작업본 중심에서 반경 r(m) 정사각형 자료를 받아 분류까지 한다(자르기 전)."""
    cx5, cy5 = meta['center']
    shp, bbox, parcels, zones, facil = _load_area(meta.get('data_dir', ''), cx5, cy5, r,
                                                  meta.get('source', 'vworld'))
    # 분류는 온전한 형상으로 한다(철도 판정이 세장비를 본다). 자르기는 그 다음.
    paved, planned, overlap = core.classify(facil, parcels, cfg.get('overlap'), cfg.get('thin_rail'))
    return {'bbox': bbox, 'parcels': parcels, 'zones': zones,
            'paved': paved, 'planned': planned, 'overlap': overlap}


def _area_data(raw, bbox, org, cfg=None):
    """받은 자료를 bbox로 잘라 CAD 좌표로 옮긴다. cfg 를 주면 하천·바다도 만든다(그릴 때만)."""
    keys = ('parcels', 'zones', 'planned', 'paved')
    data = {k: [(rr, core.to_cad(g, org)) for rr, g in core.clip_to_bbox(raw[k], bbox)]
            for k in keys}
    data['overlap'] = [(n, c, core.to_cad(g, org))
                       for n, c, g in core.clip_to_bbox(raw['overlap'], bbox)]
    data['paved_u'] = unary_union([g for _, g in data['paved']])
    if cfg is not None:
        data['water'] = core.water_shapes(data['parcels'], core.to_cad(box(*bbox), org),
                                          cfg.get('water'))
    return data


def need_radius(site, org, center, scale, cfg, view=None):
    """고른 축척에서 도곽 프레임이 덮는 땅을 다 받을 반경(m).

    지도 블록은 대지 중심을 프레임 중심에 두고 회전해 XCLIP 된다. 회전이 어떻든
    프레임은 대지 중심에서 반대각선 길이 안에 들어간다. 받는 범위는 작업본 중심의
    정사각형이므로 두 중심의 어긋남을 더한다.
    """
    f = cfg['sheet']['frame_mm']
    half = math.hypot(f[2] - f[0], f[3] - f[1]) / 2 * scale / 1000.0     # m
    vx, vy = view if view else (site.centroid.x, site.centroid.y)      # 프레임 가운데에 오는 점
    dx, dy = vx / S + org[0] - center[0], vy / S + org[1] - center[1]
    sc = cfg.get('scale', {})
    r = max(abs(dx), abs(dy)) + half * sc.get('area_margin', 1.1)
    step = sc.get('area_step_m', 50)
    return max(sc.get('area_min_m', 150), math.ceil(r / step) * step)


SHEET_MODES = ('all', 'whole', 'each')


def _plan_frames(sites, site_u, org, meta, cfg, data, mode='all', force_out=None,
                 force_each=None):
    """도곽 계획. 대지가 여러 개면 전체 도곽(모두를 감쌈)과 대지별 개별 도곽을 만든다.

    sites: [(이름, Polygon, 호 개수)] · site_u: 그 합 · mode: all | whole | each
    개별 도곽은 **같은 축척**(대지별로 고른 것 중 가장 큰 것),
    회전은 대지마다 따로. --scale 은 전체 도곽에(개별만 만들면 개별에) 건다.
    돌려주는 것: (frames, r_rec) · frames = [{kind, name, geom, nm, rot, scale, rows}]
    """
    names = [n for n, _, _ in sites]
    if len(sites) == 1:
        mode = 'whole'
    else:
        # 앱이 이 줄을 읽어 '도곽' 선택 줄을 보인다. 문구를 바꾸면 app.py 도 바꾼다.
        print(f"대지 경계 {len(sites)}개: {', '.join(names)}")
    frames = []
    if mode in ('all', 'whole'):
        rows, nm, rot, scale, _ = _choose(site_u, org, meta, cfg, data, force_out, quiet=True)
        frames.append({'kind': 'whole', 'name': '전체', 'geom': site_u, 'nm': nm, 'rot': rot,
                       'scale': scale, 'rows': rows})
    if mode in ('all', 'each') and len(sites) > 1:
        f = cfg['sheet']['frame_mm']
        frame = (f[2] - f[0], f[3] - f[1])
        pref = cfg['scale']['rotate_pref']
        cover = cfg['scale'].get('each_cover', 1.0)
        # 개별 축척: --scale-each 로 고른 것, 아니면 모든 대지가 cover 이상 들어가는 가장 큰 축척.
        # (--scale 은 전체 도곽용이지만, 개별만 만들 때는 개별에 건다 — 예전 동작)
        fe = force_each or (force_out if mode == 'each' else None)
        if fe:
            common, how = int(fe) // 2, '사용자가 고름'
        else:
            common = core.pick_each_scale([g for _, g, _ in sites], frame, cfg['scale']['ladder'],
                                          cover, pref)
            how = ('모든 대지가 다 들어가는 가장 큰 축척' if cover >= 0.999
                   else f'모든 대지가 {cover:.0%} 이상 들어가는 가장 큰 축척')
        print(f"\n개별 도곽 — 같은 축척 기하 1/{common} · 출력 1/{common * 2} ({how})")
        for n, g, _ in sites:
            nm, rot, cov = core.pick_cover(g, frame, common, pref)
            print(f"  {n}: {nm} · 회전 {rot:+.3f}° · 면적 {g.area / 1e6:,.1f} m² · 도곽 안 {cov:.0%}"
                  + ('' if cov >= 0.995 else ' — 일부가 도곽 밖'))
            frames.append({'kind': 'each', 'name': n, 'geom': g, 'nm': nm, 'rot': rot,
                           'scale': common, 'rows': []})
    for fr_ in frames:
        fr_['center'] = core.view_center(fr_['geom'], fr_['rot'])     # 프레임 가운데에 놓을 점
    r_rec = max(need_radius(fr_['geom'], org, meta['center'], fr_['scale'], cfg, fr_['center'])
                for fr_ in frames)
    sc0 = frames[0]['scale']
    each_ = [fr_ for fr_ in frames if fr_['kind'] == 'each']
    if each_:
        # 앱이 이 줄을 읽어 '개별 축척' 표시에 쓴다. 문구를 바꾸면 app.py 도 바꾼다.
        print(f"개별 도곽 축척: 1/{each_[0]['scale'] * 2}")
    # 앱이 이 줄을 읽어 칸에 채운다. 문구를 바꾸면 app.py 의 정규식도 바꾼다.
    print(f"추천 주변 범위: {r_rec:,.0f} m (A3 1/{sc0 * 2} 도곽이 덮는 범위 + 여유)")
    return frames, r_rec


def _choose(site, org, meta, cfg, data, force_out=None, quiet=False):
    """축척·회전을 고르고 그 도곽에 맞는 추천 주변 범위를 낸다. build 와 recommend 가 같이 쓴다."""
    f = cfg['sheet']['frame_mm']
    rows, (nm, rot, scale) = core.pick_scale(
        site, [g for _, g in data['paved']], (f[2] - f[0], f[3] - f[1]),
        cfg['scale']['ladder'], cfg['scale']['road_show_m'], cfg['scale']['margin_m'],
        cfg['scale']['rotate_pref'],
        force=(int(force_out) // 2) if force_out else None)   # 출력(A3) 축척 = 기하 x 2
    if force_out:
        print(f"축척 고정: 출력(A3) 1/{int(force_out)} (사용자가 고름)")
    print("\n축척·회전 후보")
    for r_ in rows:
        occ = '' if not r_['occ'] else f"{r_['occ'][0]:.0f}% x {r_['occ'][1]:.0f}%"
        print(f"  {r_['name']:20} {r_['deg']:+7.3f}°  {r_['w']:6.1f} x {r_['h']:6.1f} m  "
              f"{('1/' + str(r_['scale'])) if r_['scale'] else '안 들어감':>8} {occ:>12}")
    print(f"→ {nm} · 회전 {rot:+.3f}° · 기하 1/{scale} · 출력({cfg['scale']['print_basis']}) 1/{scale * 2}")
    r_rec = need_radius(site, org, meta['center'], scale, cfg)
    if not quiet:
        # 앱이 이 줄을 읽어 칸에 채운다. 문구를 바꾸면 app.py 의 정규식도 바꾼다.
        print(f"추천 주변 범위: {r_rec:,.0f} m (A3 1/{scale * 2} 도곽이 덮는 범위 + 여유)")
    return rows, nm, rot, scale, r_rec


# 경계가 아직 없다는 뜻. 실패가 아니라 '아직 2단계 전'이라 앱은 빨갛게 찍지 않는다.
NO_SITE = 3


def _site_meta(meta, site):
    # 작업본의 좌표 원점과 원래 조회 범위는 그대로 둔다.
    center = [o + v / S for o, v in zip(meta['org'], core.view_center(site, 0))]
    return dict(meta, center=center)


def _around_site(site, org, meta, pad):
    """작업본 중심에서 대지 전체 + pad(m) 를 덮는 반경."""
    b = core.from_cad(site, org).bounds
    cx5, cy5 = meta['center']
    return max(abs(b[0] - cx5), abs(b[2] - cx5), abs(b[1] - cy5), abs(b[3] - cy5)) + pad


def _rep_parcel(site, parcels):
    """대표필지 = 대지 안에서 가장 큰 필지(CAD 좌표). 조례 조회와 사이트 링크가 같이 쓴다.
    도로·구거 같은 필지는 뒤로 미룬다 — 큰 대지에서는 도로 필지가 가장 커서 토지이음이 도로를
    열었다(2026-10-30)."""
    best = None
    for rr, g in parcels:
        if site.contains(g.representative_point()):
            k = (core.jimok(rr.get('JIBUN')) not in NON_LOT, g.area)
            if best is None or k > best[0]:
                best = (k, rr)
    return best[1] if best else {}


NON_LOT = {'도', '도로', '구', '구거', '천', '하천', '제', '제방', '철', '철도', '수', '수도'}


def _edge_warn(site, org, meta, near_m=10):
    """경계가 작업본 범위 가장자리에 닿으면 알린다. 그 밖의 지적은 작업본에 없어
    보고 그리지 못했을 수 있다."""
    b = core.from_cad(site, org).bounds
    x0, y0, x1, y1 = meta['bbox']
    if min(b[0] - x0, b[1] - y0, x1 - b[2], y1 - b[3]) <= near_m:
        r = (x1 - x0) / 2
        print(f"  ! 경계가 작업본 범위(반경 {r:,.0f} m) 가장자리에 닿습니다. 그 바깥 지적은 "
              "작업본에 없었습니다. 필요하면 [범위 넓히기]로 넓혀 다시 확인하십시오.")


def _site_or_exit(work, cfg):
    site, nb = draw.read_site(work, cfg['layer_names']['site'])
    if site is None:
        print(f"'{cfg['layer_names']['site']}' 레이어에 경계가 아직 없습니다. "
              "2단계에서 그리고 저장하면 추천이 나옵니다.")
        sys.exit(NO_SITE)
    return site, nb


def cmd_recommend(a):
    """경계를 그린 작업본으로 추천 주변 범위만 계산한다. 대지 주변만 받아 빠르다."""
    if getattr(a, 'pick', None):
        a.name = a.out = a.project = a.eum = None
        a = _resolve_work(a)
    if not a.work:
        raise SystemExit('--work 또는 --worksdir 와 --pick 이 필요합니다')
    import ezdxf
    cfg = load_cfg(a.config)
    work = ezdxf.readfile(a.work)
    meta = draw.get_meta(work)
    if not meta:
        raise SystemExit("작업본에 메타 정보가 없습니다. prepare 로 만든 파일이어야 합니다.")
    org = tuple(meta['org'])
    site, _nb = _site_or_exit(work, cfg)
    sites = draw.read_sites(work, cfg['layer_names']['site'])
    _edge_warn(site, org, meta)
    meta = _site_meta(meta, site)
    # 축척을 고르는 데는 대지와 접도 도로(25 m)만 본다. 그만큼만 받는다.
    raw = _fetch_area(meta, cfg, _around_site(site, org, meta, cfg['scale']['road_show_m'] + 20))
    _plan_frames(sites, site, org, meta, cfg, _area_data(raw, raw['bbox'], org),
                 getattr(a, 'sheets', None) or 'all', getattr(a, 'scale', None), getattr(a, 'scale_each', None))


def cmd_prepare(a):
    cfg = load_cfg(a.config)
    _check_closed([a.out, a.out[:-4] + '.dwg'] if a.out.lower().endswith('.dxf') else [a.out])
    a.data = a.data or find_asset('지적')
    if a.source == 'shp' and not a.data:
        raise SystemExit("shapefile 폴더가 없습니다. --data 를 주거나 assets/지적/ 에 넣으십시오.")
    if getattr(a, 'address', None):
        g = vworld.geocode(a.address)
        if not g:
            raise SystemExit(f"주소를 찾지 못했습니다: {a.address}")
        cx, cy, refined = g
        print(f"주소 확인: {refined}  →  {cx:.1f}, {cy:.1f}")
    elif a.jibun:
        if a.source == 'vworld':
            if not (a.near or a.center or a.center5186):
                raise SystemExit("--jibun 으로 찾으려면 대략 위치가 필요합니다: "
                                 "--near 경도,위도 (또는 --center / --center5186)")
            base = a.near or a.center
            if base:
                lo, la = [float(v) for v in base.split(',')]
                bx, by = _to5186(lo, la)
            else:
                bx, by = [float(v) for v in a.center5186.split(',')]
            rec, hit = vworld.find_parcel(a.jibun, (bx - 1500, by - 1500, bx + 1500, by + 1500))
            if hit is None:
                raise SystemExit(f"지번 '{a.jibun}' 을 그 주변에서 찾지 못했습니다")
            print(f"지번 {a.jibun} → {rec.get('addr', '')}")
        else:
            shp = core.find_shapefiles(a.data)
            hit = None
            for r, g in core.read_layer(shp['LDREG']):
                if (r.get('JIBUN') or '').replace(' ', '').startswith(a.jibun):
                    hit = g
                    break
            if hit is None:
                raise SystemExit(f"지번 '{a.jibun}' 을 찾지 못했습니다")
        cx, cy = hit.representative_point().x, hit.representative_point().y
        print(f"기준 위치: {cx:.1f}, {cy:.1f}")
    elif a.center:
        lon, lat = [float(v) for v in a.center.split(',')]
        cx, cy = _to5186(lon, lat)
    elif a.center5186:
        cx, cy = [float(v) for v in a.center5186.split(',')]
    else:
        raise SystemExit("--address(권장) / --jibun+--near / --center / --center5186 중 하나가 필요합니다")

    doc, st, parcels_all = _draw_workbook(cfg, a.data, a.source, cx, cy, a.radius)
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    doc.saveas(out)
    from .disclosure import credits
    credits(os.path.dirname(out),vworld=a.source=='vworld' or bool(getattr(a,'address',None)))
    # 처음부터 만든 DXF가 이전 DWG 대신 선택되게 한다. 예전 DWG는 이름만 바꿔 보존한다.
    dwg = out[:-4] + '.dwg' if out.lower().endswith('.dxf') else None
    if dwg and os.path.exists(dwg):
        stem = out[:-4] + '_새로만들기전_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        backup, n = stem + '.dwg', 2
        while os.path.exists(backup):
            backup = f'{stem}_{n}.dwg'
            n += 1
        os.rename(dwg, backup)
        print(f"이전 DWG 보존: {backup}")
    print(f"작업본 저장: {out}")
    print(f"  필지 {st['필지']} · 도로덩어리 {st['도로덩어리']}(구멍 {st['구멍']}) · 지역지구 {st['지역지구']}")
    print("\n다음 순서:")
    print(f"  1) CAD로 {os.path.basename(out)} 를 엽니다")
    print(f"  2) '{cfg['layer_names']['site']}' 레이어에 대지 경계를 닫힌 폴리라인으로 그립니다 (호 사용 가능)")
    print(f"  3) 저장한 뒤:  python -m jijeokdo build --work \"{out}\" --template <도곽.dxf> --out <출력폴더>")
    if getattr(a, 'vworld', False):
        # 조례·건축선은 경계를 그리기 전에 봐 두는 게 편하다. 그래서 1단계에서 연다.
        rec = _parcel_at(parcels_all, cx, cy)
        lon, lat = _to4326(cx, cy)
        open_sites(rec.get('addr') or getattr(a, 'address', None), rec.get('PNU'), lat, lon)
    if getattr(a, 'open_cad', False):
        try:
            from . import cad_versions
            cad_versions.open_file(out)
        except Exception as e:
            print(f"CAD로 열지 못했습니다({e}). 직접 여십시오.")
    if getattr(a, 'auto_topo', False):
        auto_topo.after_save(a,site_folder(out),draw.get_meta(doc))


def _draw_workbook(cfg, data_dir, source, cx, cy, radius, org=None):
    """작업본 문서를 만든다(경계는 비어 있다). org 를 주면 그 원점을 쓴다 —
    넓히기에서 이미 그린 경계의 좌표를 그대로 두려고.

    돌려주는 것: (doc, 작도 통계, 자르기 전 필지[5186])
    """
    shp, bbox, parcels, zones, facil = _load_area(data_dir, cx, cy, radius, source)
    parcels_all = parcels                     # 자르기 전. 주소 필지를 찾을 때 쓴다
    print(f"자료 출처: {shp.get('source', 'shapefile')} · "
          f"필지 {len(parcels)} · 용도지역 {len(zones)} · 시설 {len(facil)}")
    org = tuple(org) if org else (math.floor(bbox[0] / 10) * 10, math.floor(bbox[1] / 10) * 10)
    # 분류는 온전한 형상으로 한다(철도 판정이 세장비를 본다). 자르기는 그 다음.
    paved, planned, overlap = core.classify(facil, parcels, cfg.get('overlap'), cfg.get('thin_rail'))
    parcels = core.clip_to_bbox(parcels, bbox)
    zones = core.clip_to_bbox(zones, bbox)
    paved = core.clip_to_bbox(paved, bbox)
    planned = core.clip_to_bbox(planned, bbox)
    overlap = core.clip_to_bbox(overlap, bbox)
    data = {
        'parcels': [(r, core.to_cad(g, org)) for r, g in parcels],
        'zones': [(r, core.to_cad(g, org)) for r, g in zones],
        'planned': [(c, core.to_cad(g, org)) for c, g in planned],
        'overlap': [(n, c, core.to_cad(g, org)) for n, c, g in overlap],
        'paved_u': core.to_cad(unary_union([g for _, g in paved]), org),
        'paved': [(c, core.to_cad(g, org)) for c, g in paved],
    }
    data['water'] = core.water_shapes(data['parcels'], core.to_cad(box(*bbox), org), cfg.get('water'))
    doc = draw.new_doc(cfg)
    st = draw.draw_map(doc.modelspace(), data, Polygon(), None, cfg, cut=False)
    draw.put_meta(doc, {'org': list(org), 'bbox': list(bbox), 'center': [cx, cy],
                        'data_dir': os.path.abspath(data_dir) if data_dir else '', 'shp': shp,
                        'source': source,
                        'made': datetime.datetime.now().isoformat(timespec='seconds')})
    draw.set_view(doc)
    return doc, st, parcels_all


# 옛 버전 도구가 만들던 레이어. 새 작업본에는 없으니 '사람이 그린 것'으로 잘못 옮겨졌다.
OLD_TOOL_LAYERS = {'지역지구텍스트', '교통시설_미분류', '광장계열_미확인', '철도·궤도',
                   '철도·궤도(추정)', '지하철·철도(추정)'}


def cmd_extend(a):
    """작업본 범위를 넓힌다. 그린 경계(와 사용자가 따로 그린 것)는 그대로 옮긴다.

    큰 대지는 600 m 작업본 밖까지 그려야 할 수 있는데, 밖의 지적이 없으면 보고 그릴 수 없다.
    원점(org)을 그대로 두어 옮긴 경계의 좌표가 바뀌지 않게 한다. 원래 파일은 백업한다.
    """
    import ezdxf
    from ezdxf.addons import Importer
    cfg = load_cfg(a.config)
    sd = site_dir(a.worksdir, a.pick)
    _check_closed([os.path.join(sd, SITE_FILE[:-4] + e) for e in ('.dxf', '.dwg')])
    src_path = _work_file(a.worksdir, a.pick)           # DWG 로 저장했으면 그쪽이 최신
    old = ezdxf.readfile(src_path)
    meta = draw.get_meta(old)
    if not meta:
        raise SystemExit("작업본에 메타 정보가 없습니다. prepare 로 만든 파일이어야 합니다.")
    r_old = (meta['bbox'][2] - meta['bbox'][0]) / 2
    # 같은 반경도 받는다 — 그린 경계를 두고 자료만 새 규칙으로 다시 받을 때.
    if a.radius < r_old:
        raise SystemExit(f"지금 반경이 {r_old:,.0f} m 입니다. 좁히지는 않습니다(같거나 크게).")
    cx, cy = meta['center']
    doc, st, _ = _draw_workbook(cfg, meta.get('data_dir', ''), meta.get('source', 'vworld'),
                                cx, cy, a.radius, org=meta['org'])
    # 도구가 그리는 레이어가 아닌 것은 전부 사람이 그린 것이다. 경계(site)를 포함해 옮긴다.
    # 계획시설 레이어는 이름이 자료마다 만들어진다(`계획시설_공원_…`). 그래서 이름표가 아니라
    # '새로 만든 작업본에 도구가 만든 레이어' + `계획시설_` 로 가린다. 0 레이어는 사람 것으로 본다.
    keep = {cfg['layer_names']['site'], cfg['layer_names'].get('keep', '남길도로'),
            cfg['layer_names'].get('keep_parcel', '남길지적'), cfg['layer_names'].get('widen', '도로확폭'),
            '0', 'Defpoints'}
    tool = ({ly.dxf.name for ly in doc.layers} | set(cfg['layer_names'].values())
            | set(cfg.get('layers', {})) | {draw.META_LAYER} | OLD_TOOL_LAYERS) - keep
    mine = [e for e in old.modelspace()
            if e.dxf.layer not in tool and not e.dxf.layer.startswith('계획시설_')
            and not draw.is_meta_layer(e.dxf.layer)]          # 옛 이름의 메타 레이어도 옮기지 않는다
    imp = Importer(old, doc)
    imp.import_entities(mine)
    imp.finalize()
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    for ext in ('.dxf', '.dwg'):            # DWG 도 치운다. 남겨 두면 옛 경계를 다시 열 수 있다
        p = os.path.join(sd, SITE_FILE[:-4] + ext)
        if os.path.exists(p):
            shutil.move(p, os.path.join(sd, f'작업본_넓히기전_{stamp}{ext}'))
    out = os.path.join(sd, SITE_FILE)
    doc.saveas(out)
    what = (f"넓혔습니다: 반경 {r_old:,.0f} m → {a.radius:,.0f} m" if a.radius > r_old
            else f"다시 받았습니다: 반경 {a.radius:,.0f} m (새 규칙 반영)")
    print(f"작업본을 {what} · 옮긴 것 {len(mine)}개")
    print(f"  필지 {st['필지']} · 원래 파일: 작업본_넓히기전_{stamp}.*")
    print(f"  {out}")
    if a.open_cad:
        try:
            from . import cad_versions
            cad_versions.open_file(out)
        except Exception as e:
            print(f"CAD로 열지 못했습니다({e}). 직접 여십시오.")
    if getattr(a, 'auto_topo', False):
        auto_topo.after_save(a,site_folder(out),draw.get_meta(doc))


def _parcel_at(parcels, x, y, near_m=20):
    """주소 좌표(5186)가 떨어지는 필지. 경계선 위라 안 걸리면 가장 가까운 것(near_m 이내)."""
    pt = Point(x, y)
    best = None
    for r, g in parcels:
        if g.contains(pt):
            return r
        d = g.distance(pt)
        if d <= near_m and (best is None or d < best[0]):
            best = (d, r)
    return best[1] if best else {}


TOPO_INCOMPLETE = 4


def cmd_embed(a):
    """Use a separate DWG for explicit clipboard-based embedding."""
    from pathlib import Path
    import tempfile
    from . import embed as embed_mod
    cfg = load_cfg(getattr(a, 'config', None))
    out = os.path.abspath(a.out)
    dxfs = sorted(glob.glob(os.path.join(out, '*.dxf')), key=os.path.getmtime)
    if not dxfs:
        raise SystemExit(f"결과 폴더에 DXF 가 없습니다: {out}")
    dxf_path = dxfs[-1]
    if not embed_mod.gstarcad_selected():
        print('그림 내장은 자동화가 등록된 GstarCAD를 선택한 경우에 사용할 수 있습니다.')
        return 5
    if embed_mod.gstarcad_running():
        print("GstarCAD 를 모두 닫은 뒤 다시 누르십시오(작업 중인 도면에 끼어들지 않으려고 열려 있으면 하지 않습니다).")
        return 5
    if not embed_mod.items_from_dxf(dxf_path,cfg):
        print('같은 폴더에 내장할 그림이 없습니다. 기존 DWG를 유지합니다.')
        return 6
    # Convert under a separate name, then work beside the original images.
    with tempfile.TemporaryDirectory(dir=out,prefix='_convert_') as temp:
        converted = draw.to_dwg(dxf_path, temp)
        if not converted:
            raise SystemExit("DWG 로 바꾸지 못했습니다 (ODA File Converter 확인)")
        fd, copy = tempfile.mkstemp(dir=out, prefix=Path(dxf_path).stem+'_그림내장_', suffix='.dwg')
        os.close(fd)
        n = 0
        try:
            os.replace(converted,copy)
            n = embed_mod.embed_output(dxf_path,copy,cfg)
            if n:
                print(f"그림 내장 사본: {copy}")
        finally:
            if not n:
                Path(copy).unlink(missing_ok=True)
    return 0 if n else 6


def cmd_topo(a):
    """기존 작업본도 새 작업과 같은 도엽 확인·로그인 대기·수신 절차를 따른다."""
    import ezdxf
    path = a.work or _work_file(a.worksdir, a.pick)
    meta = draw.get_meta(ezdxf.readfile(path))
    if not meta:
        raise SystemExit("작업본에 메타 정보가 없습니다. prepare 로 만든 파일이어야 합니다.")
    folder = site_folder(path)
    try:
        return 0 if auto_topo.receive(folder,meta,automatic=False) else TOPO_INCOMPLETE
    except Exception as exc:
        print(f'수치지형도 · 미완료 — 조회 또는 수신 오류 ({type(exc).__name__})')
        return TOPO_INCOMPLETE


def cmd_sites(a):
    """토지이음·브이월드를 다시 연다. 3단계에서 조례를 확인할 때 쓴다.

    경계를 그렸으면 도면과 같은 **대표필지(대지 안 가장 큰 필지)**, 아직이면 주소 필지.
    '…일대'처럼 여러 필지면 주소 필지가 대표필지가 아닐 수 있어서다.
    """
    import ezdxf
    cfg = load_cfg(getattr(a, 'config', None))
    path = a.work or _work_file(a.worksdir, a.pick)     # DWG 로 저장했으면 그쪽이 최신
    work = ezdxf.readfile(path)
    meta = draw.get_meta(work)
    if not meta:
        raise SystemExit("작업본에 메타 정보가 없습니다. prepare 로 만든 파일이어야 합니다.")
    cx, cy = meta['center']
    org = tuple(meta['org'])
    site, _nb = draw.read_site(work, cfg['layer_names']['site'])
    rec = {}
    if site is not None:
        raw = _fetch_area(meta, cfg, _around_site(site, org, meta, 10))
        rec = _rep_parcel(site, _area_data(raw, raw['bbox'], org)['parcels'])
        if rec:
            print(f"대표필지(대지 안 가장 큰 필지 — 도면과 같다): {rec.get('addr', '')}")
        c = core.from_cad(site, org).centroid
        lon, lat = _to4326(c.x, c.y)
    if not rec:
        _shp, _bbox, parcels, _z, _f = _load_area(meta.get('data_dir', ''), cx, cy, 30,
                                                  meta.get('source', 'vworld'))
        rec = _parcel_at(parcels, cx, cy)
        print(f"주소 필지(경계를 그리기 전): {rec.get('addr', '')}")
        lon, lat = _to4326(cx, cy)
    open_sites(rec.get('addr') or a.pick, rec.get('PNU'), lat, lon)


def _resolve_work(a):
    """--pick 로 고른 작업본을 파이썬 안에서 경로로 바꾼다.

    한글 파일명을 cmd 로 되돌려 보내면 코드페이지에서 깨진다. 배치에는 번호만 오간다.
    """
    names = _works(a.worksdir)
    sel = (a.pick or '').strip()
    if sel.isdigit() and 1 <= int(sel) <= len(names):
        name = names[int(sel) - 1]
    else:
        if sel.lower().endswith('.dxf'):
            sel = sel[:-4]
        if sel.startswith('작업본_'):
            sel = sel[4:]
        if sel not in names:
            raise SystemExit(f"그런 번호나 이름이 없습니다: {a.pick}")
        name = sel
    a.work = _work_file(a.worksdir, name)
    sd = site_dir(a.worksdir, name)
    if not a.name:
        a.name = f'지적도_{name}'
    if not a.out:
        stamp = datetime.date.today().strftime('%Y%m%d')     # 언제 만든 것인지 앞에 붙인다
        a.out = os.path.join(sd, f'{stamp}_출력')
    if not a.project:
        a.project = name          # 비우면 작업 이름(= 대지 주소)을 그대로 쓴다
    eum = os.path.join(sd, '토지이음.txt')
    if not a.eum and os.path.exists(eum):
        a.eum = eum
    print(f'고른 작업본: {name}')
    return a


def _new_output_dir(path):
    """기존 결과를 보존하며 실행별 폴더를 원자적으로 확보한다."""
    base = os.path.abspath(path)
    n = 1
    while True:
        candidate = base if n == 1 else f'{base}_{n}'
        try:
            os.makedirs(candidate, exist_ok=False)
            return candidate
        except FileExistsError:
            n += 1


def _scene_options(parser, *, replay=False):
    parser.add_argument('--city-detail',action=argparse.BooleanOptionalAction,default=None,help='수목 및 거리별 상세, 랜드마크·교량 확인')
    parser.add_argument('--city-assets',help='선택 사항 · 사용 권한이 있는 사진과 특수 형상 설정 JSON')
    parser.add_argument('--scene-mode', choices=('geometry','projection'), required=replay,
                        default='legacy', help='geometry 영상 없는 입체 모델링, projection 지면을 영상으로 표현')
    parser.add_argument('--ortho', nargs='+', help='영상 투영에 사용할 정사영상 GeoTIFF. 생략 시 자체 지도')
    parser.add_argument('--plain',action='store_true',help='항공사진을 열지 않음')
    parser.add_argument('--detail-mode', choices=('balanced','full'), default='balanced',
                        help='SketchUp 표현 수준 · balanced 균형, full 전체 상세')


def _check_scene(a):
    mode = getattr(a, 'scene_mode', 'legacy')
    if mode=='legacy' and (getattr(a,'city_detail',False) or getattr(a,'city_assets',None)):
        raise ValueError('도시 상세와 함께 --scene-mode geometry 또는 projection을 선택하세요.')
    if mode == 'legacy':
        return
    if getattr(a,'reopen',False):
        raise ValueError('최근 모델은 저장 상태로 엽니다. 대지 표현을 변경하려면 replay-scene을 사용하세요.')
    if any(getattr(a,key,False) for key in ('photo','ngii_ortho','live_photo')):
        raise ValueError('대지 표현과 기존 항공사진 옵션을 함께 사용할 수 없습니다. 영상 투영에는 --ortho를 사용하세요.')
    if mode == 'geometry':
        if a.ortho:
            raise ValueError('입체 모델링에는 정사영상을 넣지 않습니다. --scene-mode projection을 선택하세요.')
        a.plain = True
    elif a.plain and a.ortho:
        raise ValueError('--plain과 --ortho 중 하나만 선택하세요.')


def _scene_error(a, exc):
    message = str(exc)
    for source in getattr(a, 'ortho', None) or ():
        if source:
            for path in [os.path.abspath(source), source]:
                message = preferences._hide_path(message, path, '[선택 정사영상]')
    return preferences.safe_message(message)


def cmd_replay_scene(a):
    _check_scene(a)
    try:
        from .site3d.scene_replay import replay
        result = replay(a)
    except ImportError as exc:
        raise SystemExit(f'모델링 패키지 확인 필요 {exc.name} · README.md 설치 항목 참고') from None
    except (OSError,RuntimeError,ValueError) as exc:
        raise SystemExit('대지 표현 사본 생성 오류 · '+_scene_error(a,exc)) from None
    print('대지 표현 사본 저장 위치',result,flush=True)


def cmd_model(a):
    _check_scene(a)
    try:
        from .site3d.run import execute
        from .site3d.cost_display import preview, settings_fingerprint
        from .site3d import actual
        if a.reopen and actual.inputs(a):
            raise ValueError('최근 결과는 저장 상태로 엽니다. 실제자료 적용은 별도 사본을 사용하세요.')
        if getattr(a,'rhino_only',False) and getattr(a,'estimate_cost',False):
            raise ValueError('생성 전 부담 보기는 SketchUp 전용입니다.')
        if getattr(a, 'estimate_cost', False) and a.reopen:
            raise ValueError('생성 전 부담 확인은 기존 SKP 열기와 함께 실행하지 않습니다.')
        if (getattr(a,'building_glb',None) is not None or getattr(a,'vworld_buildings',False)) and a.reopen:
            raise ValueError('주변 건물 상세는 새 대지 모델을 만들 때 선택합니다. 최근 SKP는 저장된 상태로 엽니다.')
        if getattr(a, 'auto_rules', ''):
            from .site3d.auto_rules import RULES
            requested = [key.strip() for key in a.auto_rules.split(',')]
            invalid = [key or '빈 규칙' for key in requested if key not in RULES]
            if invalid:
                raise ValueError('허용할 수 없는 자동 보정 규칙 ' + ', '.join(invalid))
            if a.reopen:
                raise ValueError('자동 보정 규칙은 새 대지 모델 생성에만 선택합니다.')
            a.auto_rules = ','.join(dict.fromkeys(requested))
        if not a.reopen and not getattr(a,'estimate_cost',False):
            if getattr(a,'rhino_only',False) or getattr(a,'rhino',False):
                from . import rhino_versions
                rhino_versions.target()
        if getattr(a,'parcel_center',None):
            if getattr(a, 'estimate_cost', False):
                raise ValueError('선택 필지의 직접 생성은 저장 작업본으로 만든 뒤 같은 설정의 직전 실측을 확인할 수 있습니다.')
            from .parcel_run import prepare_run
            boundaries,meta,parcels = prepare_run(a,load_cfg())
            folder = site_dir(a.worksdir,a.pick)
            auto_topo.after_save(a,folder,meta)
            return execute(a,folder,boundaries,meta,parcels)
        if a.pick not in _works(a.worksdir):
            raise ValueError('작업본을 다시 선택하세요.')
        folder = site_dir(a.worksdir,a.pick)
        if a.reopen:
            return execute(a,folder)
        try:
            source = _work_file_raw(a.worksdir, a.pick)
        except (OSError, ValueError):
            source = None
        if getattr(a, 'estimate_cost', False):
            a.cost_settings_fingerprint = settings_fingerprint(a, source, folder)
            if getattr(a,'vworld_buildings',False):
                print('브이월드 3D 직접 조회 · 새로 조회하지 않고 이전 적용 실측만 확인합니다. 현재 자료에 따라 결과가 달라질 수 있습니다.',flush=True)
            print(preview(folder, a.cost_settings_fingerprint, a.detail_mode), flush=True)
            return
        a.cost_settings_fingerprint = settings_fingerprint(a, source, folder, include_glb=False)
        import ezdxf
        doc = ezdxf.readfile(_work_file(a.worksdir,a.pick))
        meta = draw.get_meta(doc)
        if not meta:
            raise ValueError('원점이 없는 작업본입니다. 1단계 작업본을 선택하세요.')
        sites = draw.read_sites(doc,load_cfg()['layer_names']['site'])
        if not sites:
            raise ValueError('2단계에서 site 경계를 닫고 저장하세요.')
        boundaries = [core.from_cad(g,meta['org']) for _,g,_ in sites]
        execute(a,folder,boundaries,meta)
    except ImportError as exc:
        raise SystemExit(f'모델링 패키지 확인 필요 {exc.name} · README.md 설치 항목 참고')
    except Exception as exc:
        import re
        message = re.sub(r'https?://\S+', '[서비스 주소]',_scene_error(a,exc))
        key = preferences.current()['key']
        raise SystemExit('대지 모델링 오류 · '+(message.replace(key,'***') if key else message))


def cmd_diagnose(a):
    from pathlib import Path
    from .site3d.diagnostics import generate

    output_root = Path(a.output_root) if a.output_root else None
    try:
        if a.reuse:
            report = generate(Path(a.folder), output_root, reuse=True)
        else:
            report = generate(Path(a.folder), output_root)
    except (OSError, ValueError) as exc:
        raise SystemExit(f'도시 진단 오류 · {exc}') from None
    print('도시 진단 저장 위치', report, flush=True)
    if not a.no_view:
        try:
            opened = webbrowser.open(report.resolve().as_uri())
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            print('도시 진단 브라우저 열기 실패 · 위 저장 위치에서 HTML을 여세요.', flush=True)


def cmd_rhino(a):
    from .site3d.rhino_export import export, export_model
    try:
        if a.model:
            if a.level is not None:
                export_model(a.model,level='balance' if a.level=='balance' else float(a.level),mode=a.grade_mode)
            else:
                export_model(a.model)
        elif a.level is not None:
            raise ValueError('계획고는 --model로 대지 데이터를 지정하세요.')
        else:
            export(a.skp)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f'Rhino 내보내기 실패 · {exc}') from None


def cmd_study(a):
    from .site3d.study import open_study
    open_study(a.model)


def cmd_rhino_panel(a):
    from .site3d.rhino_session import open_panel
    try:
        open_panel(a.model)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        raise SystemExit(f'Rhino 대지 계획 창 오류 · {exc}') from None


def cmd_rollback_auto(a):
    from pathlib import Path
    from .site3d.run import rollback_auto

    try:
        raw = Path(a.folder).absolute()
        folder = raw.resolve(strict=True)
        if raw.parent.resolve() != folder.parent or raw.name != folder.name:
            raise ValueError('완료 결과의 실제 폴더 경로를 지정하세요.')
        if bool(a.pick) != bool(a.worksdir):
            raise ValueError('작업본을 대조하려면 --pick과 --worksdir를 같이 지정하세요.')
        if a.pick:
            if a.pick not in _works(a.worksdir):
                raise ValueError('원복할 작업본을 다시 선택하세요.')
            base = (Path(site_dir(a.worksdir, a.pick)) / '대지모델링').resolve()
            pattern = '*/Rhino완료.txt' if getattr(a,'rhino_only',False) else '*/완료.txt'
            runs = sorted(marker.parent for marker in base.glob(pattern) if marker.is_file())
            if folder.parent != base or not runs or runs[-1] != folder:
                raise ValueError('선택 작업본의 최신 완료 결과가 달라졌습니다. 다시 확인하세요.')
        if getattr(a,'rhino_only',False):
            from .site3d.rhino_auto import rollback
            from .site3d.rhino_export import open_result
            restored = rollback(folder)
            print('Rhino 자동 보정 원복 결과 저장 위치',restored,flush=True)
            if not a.no_view:
                open_result(restored/'대지모델.3dm')
            return
        view = getattr(a,'no_fast_view',None)
        settings = {'fast_view': not view} if view is not None else {}
        restored = rollback_auto(folder, no_view=a.no_view, **settings)
        from .site3d.rhino_export import alongside
        alongside(a, Path(restored)/'대지모델.skp')
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f'자동 보정 원복 오류 · {exc}') from None
    print('자동 보정 원복 결과 저장 위치', restored, flush=True)


def cmd_preview_vworld_buildings(a):
    from pathlib import Path
    from .site3d.glb_replay import preview_vworld

    try:
        preview_vworld(Path(a.folder))
    except (OSError, RuntimeError, ValueError) as exc:
        message = str(exc)
        key = preferences.current()['key'].strip()
        if key:
            message = message.replace(key,'***')
        raise SystemExit(f'브이월드 3D 미리보기 오류 · {message}') from None


def cmd_apply_actual(a):
    from .site3d import actual
    try:
        if not actual.inputs(a):
            raise ValueError('적용할 실제자료를 선택하세요.')
        actual.replay(a)
    except (ValueError, RuntimeError, OSError) as exc:
        raise SystemExit(f'실제자료 사본 생성 오류 · {exc}') from None


def cmd_apply_building_glb(a):
    from pathlib import Path
    from .site3d.glb_replay import replay

    glb = Path(a.building_glb) if a.building_glb is not None else None
    try:
        fast_view = None if a.no_fast_view is None else not a.no_fast_view
        options = {'vworld_buildings': True} if getattr(a,'vworld_buildings',False) else {}
        if getattr(a,'rhino_only',False):
            options['rhino_only'] = True
        folder = replay(Path(a.folder),glb,no_view=a.no_view,fast_view=fast_view,**options)
        from .site3d.rhino_export import alongside
        alongside(a, Path(folder)/'대지모델.skp')
    except (OSError,RuntimeError,ValueError) as exc:
        message = str(exc)
        key = preferences.current()['key'].strip()
        if key:
            message = message.replace(key,'***')
        if a.building_glb:
            paths = {a.building_glb,str(glb.absolute())}
            try:
                paths.add(str(glb.resolve()))
            except OSError:
                pass
            for path in sorted(paths,key=len,reverse=True):
                message = message.replace(repr(path)[1:-1],'[선택 GLB]').replace(path,'[선택 GLB]')
        raise SystemExit(f'주변 건물 상세 시각 사본 오류 · {message}') from None
    print('주변 건물 상세 시각 사본 저장 위치',folder,flush=True)


def cmd_field_report(a):
    from pathlib import Path
    from .site3d.field_report import generate

    try:
        report = generate(Path(a.input), Path(a.output_root) if a.output_root else None, reuse=a.reuse)
    except (OSError, ValueError) as exc:
        raise SystemExit(f'전국 표본 보고서 오류 · {exc}') from None
    print('전국 표본 보고서 저장 위치', report, flush=True)
    if not a.no_view:
        try:
            opened = webbrowser.open(report.as_uri())
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            print('위 저장 위치에서 전국 검증 HTML을 여세요.', flush=True)


def _fast_view_switch(parser):
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--fast-view', dest='no_fast_view', action='store_false',
                       help='이동 중 화면 간소화 자동 적용 사용(전개 면 8만 개 미만은 제외)')
    modes.add_argument('--no-fast-view', dest='no_fast_view', action='store_true',
                       help='SketchUp에서 카메라 이동 중 화면 간소화 끄기')
    parser.set_defaults(no_fast_view=None)


def cmd_build(a):
    from pathlib import Path
    if getattr(a, 'pick', None):
        a = _resolve_work(a)
    if not a.work or not a.out:
        raise SystemExit('--work 와 --out 이 필요합니다 (또는 --worksdir 와 --pick)')
    import ezdxf
    cfg = load_cfg(a.config)
    work = ezdxf.readfile(a.work)
    meta = draw.get_meta(work)
    if not meta:
        raise SystemExit("작업본에 메타 정보가 없습니다. prepare 로 만든 파일이어야 합니다.")
    org = tuple(meta['org'])
    # 대지는 여러 개일 수 있다(여러 필지를 합한 경우). site 는 그 전체(합친 것), sites 는 하나하나.
    sites = draw.read_sites(work, cfg['layer_names']['site'])
    if not sites:
        raise SystemExit(f"'{cfg['layer_names']['site']}' 레이어에 경계 폴리라인이 없습니다.")
    site = sites[0][1] if len(sites) == 1 else unary_union([g for _, g, _ in sites])
    for n_, g_, nb_ in sites:
        print(f"대지 경계{(' ' + n_) if len(sites) > 1 else ''}: 면적 {g_.area / 1e6:,.1f} m² · "
              f"호 {nb_}개 전개 · 정점 {len(g_.exterior.coords)}")

    # 대지경계 안에 포함됐지만 도곽에 남길 구역. 대지 밖 부분은 의미가 없어 잘라낸다.
    # 남길도로 = 도로·도로 해치만, 남길지적 = 지적선·지번만 남긴다. 둘 다 남기려면 두 레이어에 그린다.
    def _keep(key, default, what):
        name = cfg['layer_names'].get(key, default)
        g = draw.read_keep(work, name)
        if g is None:
            return None
        g = g.intersection(site)
        if g.is_empty:
            return None
        print(f"{name}: {g.area / 1e6:,.1f} m² — 대지 안이라도 이 구역은 {what}만 남긴다")
        return g
    keep_area = _keep('keep', '남길도로', '도로·도로 해치')
    keep_parcel = _keep('keep_parcel', '남길지적', '지적선·지번')
    # 도로확폭: 정비사업 등으로 대지를 내어 넓히는 도로. 대지경계·대지면적·공지선은 그대로(원래 필지 기준),
    # 그 구역만 도로처럼 그리고 개요에 '도로 확폭 면적'을 따로 적는다(사용자 2026-10-29).
    widen = draw.read_keep(work, cfg['layer_names'].get('widen', '도로확폭'))
    widen_m2 = 0.0
    if widen is not None and not widen.is_empty:
        widen_m2 = widen.area / 1e6
        out_m2 = widen.difference(site).area / 1e6
        print(f"도로확폭: {widen_m2:,.2f} m²" + (f" (그중 대지 밖 {out_m2:,.2f} m²)" if out_m2 > 0.01 else '')
              + " — 대지경계·면적은 그대로, 도로만 넓혀 그린다")
    else:
        widen = None
    a.template = a.template or preferences.current()['template']
    if a.template and not os.path.isfile(a.template):
        raise SystemExit('도곽 DXF 파일이 없습니다. 데이터 설정에서 다시 선택하세요.')
    auto_topo.before_comparison(a, site_folder(a.work), meta)
    # 우선 작업본을 만들 때의 범위로 받는다. 대지·접도 도로만 보면 되는 단계라 충분하다.
    # 축척이 정해진 뒤 도곽이 실제로 덮는 범위로 다시 맞춘다(아래 need_radius).
    meta = _site_meta(meta, site)
    print('주변 범위 중심: SITE 전체 외접 사각형 중심')
    r0 = max((meta['bbox'][2] - meta['bbox'][0]) / 2,
             _around_site(site, org, meta, cfg['scale']['road_show_m'] + 20))
    raw = _fetch_area(meta, cfg, r0)
    data = _area_data(raw, raw['bbox'], org)
    ov = collections.Counter(n for n, c, g in data['overlap'])
    print(f"자료: 필지 {len(data['parcels'])} · 도로 {len(data['paved'])} · "
          f"대지 위 계획시설 {len(data['planned'])}(그리지 않음) · 지역지구 {len(data['zones'])}")
    if ov:
        print("  해치 따로: " + " · ".join(f"{k} {v}" for k, v in sorted(ov.items())))

    _edge_warn(site, org, meta)
    # 대표필지(대지 안에서 가장 큰 것). 조례를 찾는 데도 쓰고 사이트 링크에도 쓴다.
    rep = _rep_parcel(site, data['parcels'])
    addr, pnu = rep.get('addr'), rep.get('PNU')

    force = getattr(a, 'ordinance', None)
    use = getattr(a,'setback_use',None) or cfg.get('setback_use','아파트')
    if use=='공동주택':
        use='아파트'
    try:
        SB, src = ordinance.resolve_setback(addr,pnu,site,data,use=use,force=force,
            manual=getattr(a,'setback',None),online=meta.get('source','vworld')=='vworld')
    except (TypeError,ValueError) as exc:
        raise SystemExit('공지 거리 입력 오류 · 건축선과 인접대지 거리를 확인하세요.') from exc
    xr = None
    if SB is None:
        print(f'공지 확인 필요 · {src} · 공지선 생략')
    else:
        road_out = data['paved_u'].difference(site)
        xrs = [core.straight_inset(g, road_out, SB[0] * S, SB[1] * S) for _, g, _ in sites]
        xr = xrs[0] if len(xrs) == 1 else unary_union(xrs)
        print(f'공지 적용 · {SB[0]}/{SB[1]} m · {src}')
        print(f'공지선 안쪽 면적 {xr.area / 1e6:,.2f} m²')

    frames, r_rec = _plan_frames(sites, site, org, meta, cfg, data,
                                 getattr(a, 'sheets', None) or 'all', getattr(a, 'scale', None), getattr(a, 'scale_each', None))
    first = frames[0]
    rows, nm, rot, scale = first['rows'], first['nm'], first['rot'], first['scale']
    # 주변 범위: 추천(도곽이 덮는 범위)이 기본. 더 넓게 보고 싶으면 --radius 로 준다.
    if getattr(a, 'radius', None):
        r_need, why = float(a.radius), '직접 넣은 값'
        if r_need < r_rec:
            print(f"  ! 추천 {r_rec:,.0f} m 보다 좁습니다. 도곽 가장자리가 비어 나올 수 있습니다.")
    else:
        r_need, why = r_rec, '추천'
    if r_need > r0:
        raw = _fetch_area(meta, cfg, r_need)           # 넓어지면 다시 받는다
    cx5, cy5 = meta['center']
    r_use = r_need
    # 그릴 자료는 한 번 더 만든다. 이때 하천·바다도 같이 만든다(범위가 정해져야 바다를 안다).
    data = _area_data(raw, (cx5 - r_use, cy5 - r_use, cx5 + r_use, cy5 + r_use), org, cfg)
    print(f"주변 범위: 반경 {r_need:,.0f} m ({why}) · 필지 {len(data['parcels'])}"
          + (f" · 하천·바다 {len(data['water'])}" if data.get('water') else ''))

    doc = draw.new_doc(cfg)
    have = templates.apply(doc,cfg,a.template)
    draw.apply_linetypes(doc, cfg)   # 도곽에서 들여온 선종류를 다시 건다
    print(f"도곽 블록 가져옴: {have}")
    left = draw.draw_map(doc.modelspace(), data, site, xr, cfg, cut=False)
    if widen is not None:
        draw.draw_widen(doc.modelspace(), widen, cfg)
    # 지도 블록은 하나. 도곽마다 위치·회전만 달리해 넣고 XCLIP 한다.
    mb = doc.blocks.new('JIJEOK_MAP')
    inside = draw.draw_map(mb, data, site, xr, cfg, cut=True, keep_road=keep_area,
                           keep_parcel=keep_parcel)
    if widen is not None:
        draw.draw_widen(mb, widen, cfg)                  # 대지 안을 지운 뒤 위에 — 넓힌 도로가 보이게
    base = (site.centroid.x, site.centroid.y)
    mb.block.dxf.base_point = (base[0], base[1], 0)
    print(f"왼쪽 원본: 필지 {left['필지']} · 도곽 블록: 필지 {inside['필지']} "
          f"(내부 {inside['삭제']} 삭제, {inside['절단']} 절단)")

    # 규제 개요. 도곽마다 면적만 다르게 다시 만들 수 있게 함수로 둔다.
    lines_for, p, lu, lc, reg, hit, ord_ = _regulation(a, cfg, meta, org, site, data, addr, pnu,
                                                       SB, force)

    xs, ys = [], []
    for e in doc.modelspace().query('LWPOLYLINE'):
        for x, y, *_ in e.get_points():
            xs.append(x); ys.append(y)
    lb = (min(xs), min(ys), max(xs), max(ys))
    gap = cfg['sheet']['gap_ratio']
    project = a.project or '기획검토'
    whole = [f_ for f_ in frames if f_['kind'] == 'whole']
    each = [f_ for f_ in frames if f_['kind'] == 'each']
    wl_all = 0
    # 도로폭 주기는 도곽에 남는 도로에만 넣는다. 대지 안의 도로는 블록에서 지워진다.
    # 원본 자료로 재면 지워진 자리에 글자만 남는다. 0.3 m 는 경계와 필지가 어긋난 실오라기를 없앤다.
    cleared = site.difference(keep_area) if keep_area is not None else site
    road_vis = data['paved_u'].difference(cleared.buffer(0.3 * S))
    if widen is not None:
        road_vis = road_vis.union(widen)                 # 도로폭 글자는 넓힌 폭으로
    # 대지경계에 닿는 도로의 중앙선(0.8.3, 사용자 2026-11-04). 도로폭 글자와 같은 도로로 잰다.
    cl_cfg = cfg.get('centerline') or {}
    if cl_cfg.get('enabled', True):
        cls = core.road_centerlines(road_vis, site, extend_m=float(cl_cfg.get('extend_m', 10)))
        draw.draw_centerlines(doc.modelspace(), cls, cfg)
        draw.draw_centerlines(mb, cls, cfg)
        print(f"도로 중앙선: {len(cls)}개 (대지에 닿는 도로, 변 끝에서 {float(cl_cfg.get('extend_m', 10)):g}m 더)")

    def summary_all():
        out = lines_for(site.area / 1e6) + ['공지 기준 : ' + src]
        if widen_m2 > 0:
            out = out + [f"도로 확폭 면적 : {widen_m2:,.2f} ㎡ (CAD 실측)"]
        if len(sites) > 1:
            out = out + [f"{n_} 면적 : {g_.area / 1e6:,.2f} ㎡ (CAD 실측)" for n_, g_, _ in sites]
        return out
    ex = cfg.get('extras') or {}
    L = cfg['layer_names']
    work_dir = site_folder(a.work)
    # 그림 파일(항공사진·3D)이 도면보다 먼저 저장되므로 출력 폴더를 여기서 정한다.
    # 0.6.2 규칙 그대로: 같은 날 다시 만들면 _2, _3 … 새 폴더(앞 결과를 덮지 않는다).
    out_dir = _new_output_dir(a.out)
    stem = a.name or 'jijeokdo'
    want_aerial = ex.get('aerial', False) if getattr(a, 'aerial', None) is None else a.aerial
    want_3d = ex.get('shot3d', False) if getattr(a, 'shot3d', None) is None else a.shot3d
    if (want_aerial or want_3d) and not getattr(a,'confirm_data_rights',False):
        raise ValueError('설정 파일의 영상·3D 저장에도 --confirm-data-rights 확인이 필요합니다.')

    # 수치지형도: 작업본 폴더의 '수치지형도' 폴더(도구가 받아 둔 것) → --topo → assets
    topo_dirs = [d_ for d_ in (os.path.join(work_dir, '수치지형도'), getattr(a, 'topo', None))
                 if d_ and os.path.isdir(d_) and any(Path(d_).rglob('*.dxf'))]
    if not topo_dirs and find_asset('수치지형도'):
        topo_dirs = [find_asset('수치지형도')]
    T = comparison = None
    if getattr(a,'compare_topo',False):
        from .topo_compare import Comparison
        comparison = Comparison(org, meta['center'], lb)
    if topo_dirs:
        from . import topo as topo_mod
        clip = box(*lb).buffer(50 * S)                 # 원본(왼쪽) 범위 + 여유
        T = topo_mod.load(topo_dirs[0], org, meta['center'], clip_cad=clip, comparison=comparison)
    else:
        print("수치지형도: 없음 — 표고·등고선 없이 만듭니다 (1단계에서 받아 두면 들어갑니다)")

    # 항공사진(원본 범위·북쪽 위)을 먼저 받는다. 연속지적도는 실제 위치와 몇 m 어긋날 수 있다
    # (시험 구역: 사진·수치지형도 건물선은 0.5 m 안으로 맞는데 지적선은 남서쪽 약 2.4 m, 2026-10-29 실측).
    # 작업은 지적 기준이므로 대지 주변에서 사진과 지적선의 어긋남을 재 사진·수치지형도를 지적에 맞춰 옮긴다.
    key = preferences.current()['key'].strip()
    dom = os.environ.get('VWORLD_DOMAIN') or 'http://localhost'
    al = cfg.get('align') or {}
    shift = (0.0, 0.0)
    shift_note = ''
    aerial_img = None
    lb_c = ((lb[0] + lb[2]) / 2, (lb[1] + lb[3]) / 2)
    if want_aerial:
        from . import aerial as aerial_mod
        fn = os.path.join(out_dir, f"{stem}_항공사진.jpg")
        try:
            aerial_img = aerial_mod.frame_image(fn, lb, lb_c, 0.0, org, key, dom)
            if al.get('to_parcel', True):
                roi = site.buffer(al.get('roi_m', 300) * S).bounds
                near = box(*roi)
                lines = [list(q.coords) for r_, g_ in data['parcels'] if g_.intersects(near)
                         for q in ([g_.exterior] if g_.geom_type == 'Polygon' else [p_.exterior for p_ in g_.geoms])]
                m_ = aerial_mod.measure_offset(fn, lb, lb_c, lines, roi=roi)
                if m_ and m_[2] >= al.get('min_tiles', 2) and math.hypot(m_[0], m_[1]) <= al.get('max_m', 10):
                    shift = (m_[0], m_[1])
                    # 사진의 그 자리 = 지적의 자리 + shift → 펼 때 가운데를 shift 만큼 옮긴다
                    aerial_img = aerial_mod.frame_image(fn, lb, (lb_c[0] + shift[0] * S, lb_c[1] + shift[1] * S),
                                                        0.0, org, key, dom)
                    shift_note = (f"항공사진·수치지형도를 지적에 맞춰 {'서' if shift[0] > 0 else '동'} {abs(shift[0]):.1f} m · "
                                  f"{'남' if shift[1] > 0 else '북'} {abs(shift[1]):.1f} m 옮김 (연속지적도와 실제 위치의 차이)")
                    print(f"지적 맞춤: 사진이 지적보다 동 {shift[0]:+.2f} m · 북 {shift[1]:+.2f} m — "
                          f"사진·수치지형도를 그만큼 되돌림 (대지 주변 {m_[2]}/{m_[3]} 구역)")
                else:
                    print("지적 맞춤: 어긋남을 뚜렷하게 재지 못해 좌표 그대로 둠" + (f" ({m_})" if m_ else ''))
        except Exception as e:
            aerial_img = None
            print(f"  ! 항공사진을 받지 못했습니다 · {type(e).__name__}")
    if T and shift != (0.0, 0.0):
        from shapely.affinity import translate
        sx_, sy_ = shift[0] * S, shift[1] * S
        T['spots'] = [(x_ - sx_, y_ - sy_, z_) for x_, y_, z_ in T['spots']]
        T['contours'] = [(translate(g_, -sx_, -sy_), z_, l_) for g_, z_, l_ in T['contours']]

    # 1) 지적도 작업 원본 + 수치지형도 표고값('x12.05')
    sp_h = cfg['text'].get('spot_h', 1000)
    if T and T['spots']:
        n_ = draw.add_spot_heights(doc.modelspace(), T['spots'], sp_h, L.get('spot', '표고'),
                                   cfg['text']['style'])
        print(f"원본에 표고값 {n_}개")

    # 3) 원본 아래에 놓을 '지형·항공' 지도: 원본과 같은 범위·같은 방향(북쪽 위, 회전 없음).
    #    대지 안도 지우지 않고(땅의 높이를 봐야 한다), 해치 없이(항공사진이 가려진다), 지역지구 없이.
    #    그 위에 등고선·표고값. 도곽에는 넣지 않는다(사용자 2026-10-29).
    topo_block = None
    if T or aerial_img:
        topo_block = 'JIJEOK_MAP_TOPO'
        tb = doc.blocks.new(topo_block)
        draw.draw_map(tb, data, site, xr, cfg, cut=False, hatches=False, zones=False)
        if widen is not None:
            draw.draw_widen(tb, widen, cfg, hatch=False)  # 사진 위라 선만
        if T and T['contours']:
            from . import topo as topo_mod
            frame_box = box(*lb)
            cons = [(g_.intersection(frame_box), z_, l_) for g_, z_, l_ in T['contours'] if g_.intersects(frame_box)]
            nc = topo_mod.draw_contours(tb, cons, L.get('contour', '등고선'), L.get('contour_index', '계곡선'))
            print(f"지형·항공 지도: 등고선 {nc}개 (간격 {topo_mod.contour_interval(T['contours']):g} m, "
                  f"계곡선 {5 * topo_mod.contour_interval(T['contours']):g} m 마다)")
        if T and T['spots']:
            draw.add_spot_heights(tb, [p_ for p_ in T['spots'] if lb[0] < p_[0] < lb[2] and lb[1] < p_[1] < lb[3]],
                                  sp_h, L.get('spot', '표고'), cfg['text']['style'])
        tb.block.dxf.base_point = (base[0], base[1], 0)

    def lay_set(map_block, title, page, y_top, before=None, after=None, summary=True, labels=True,
                suffix=''):
        """도곽 한 벌 — 전체 도곽(원본 오른쪽) + 그 아래 개별 도곽 한 줄(시험 구역 도면과 같다).
        y_top: 이 벌의 맨 위. 돌려주는 것: 이 벌의 맨 아래."""
        nonlocal wl_all
        bottom, x0_ = y_top, None
        if whole:
            f_ = whole[0]
            sw, shh = draw.sheet_size(cfg, f_['scale'])
            at_xy = (lb[2] + gap * sw, y_top - shh)
            x0_ = at_xy[0]
            if before:
                before(f_, draw.frame_rect(cfg, at_xy, f_['scale']))
            wl = core.road_width_labels(road_vis, f_['geom']) if labels else []
            wl_all += len(wl)
            at = dict(cfg['sheet']['attribs'], PROJECT=project, SCALE=f"1/{f_['scale'] * 2}",
                      DWGTITLE=title, PAGE=page)
            fr, SHEET = draw.place_sheet(doc, cfg, f_['geom'], f_['scale'], f_['rot'], at_xy, at, wl, base,
                                         map_block=map_block, center=f_['center'])
            if summary:
                draw.add_summary(doc, cfg, at_xy, f_['scale'], summary_all())
            draw.add_site_names(doc, cfg, sites, f_['geom'], f_['rot'], fr, SHEET, f_['center'])
            if after:
                after(f_, fr)
            print(f"{title} 전체 도곽: 1/{f_['scale'] * 2} · 회전 {f_['rot']:+.3f}°"
                  + (f" · 도로폭 주기 {len(wl)}개" if labels else ''))
            bottom = at_xy[1]
        if each:
            sw, shh = draw.sheet_size(cfg, each[0]['scale'])
            if x0_ is None:
                x0_ = lb[2] + gap * sw
            y = (bottom - gap * shh - shh) if whole else (y_top - shh)
            for i, f_ in enumerate(each):
                at_xy = (x0_ + i * sw * (1 + gap / 2), y)
                if before:
                    before(f_, draw.frame_rect(cfg, at_xy, f_['scale']))
                wl = core.road_width_labels(road_vis, f_['geom']) if labels else []
                wl_all += len(wl)
                at = dict(cfg['sheet']['attribs'], PROJECT=f"{project} ({f_['name']})",
                          SCALE=f"1/{f_['scale'] * 2}", DWGTITLE=title, PAGE=page)
                fr, SHEET = draw.place_sheet(doc, cfg, f_['geom'], f_['scale'], f_['rot'], at_xy, at, wl,
                                             base, map_block=map_block, center=f_['center'])
                draw.add_site_names(doc, cfg, sites, f_['geom'], f_['rot'], fr, SHEET, f_['center'])
                # 개요는 전체 도곽에만 넣는다. 전체 도곽이 없으면 마지막 개별 도곽 옆에 한 번.
                if summary and not whole and i == len(each) - 1:
                    draw.add_summary(doc, cfg, at_xy, f_['scale'], summary_all())
                if after:
                    after(f_, fr)
                print(f"{title} 개별 도곽 {f_['name']}: 1/{f_['scale'] * 2} · 회전 {f_['rot']:+.3f}°"
                      + (f" · 도로폭 주기 {len(wl)}개" if labels else ''))
            bottom = y
        return bottom

    first_h = draw.sheet_size(cfg, frames[0]['scale'])[1]
    # 2) 지적도 도곽 + 토지이음 개요 (원래 결과물). 전체 도곽은 대지 높이에 맞춰 원본 오른쪽.
    y_top = site.centroid.y + first_h / 2
    lay_set('JIJEOK_MAP', cfg['sheet']['attribs'].get('DWGTITLE', '지적도'), '01', y_top)

    # 원본 아래 정리: 3) 지형·항공 지도 → 그 아래 4) 3D 조감 4장. 원본과 같은 폭, 사이 간격은 원본 높이의 8 %.
    W_, H_ = lb[2] - lb[0], lb[3] - lb[1]
    gap_y = 0.08 * H_
    title_h = 0.012 * W_                       # 묶음 제목 글자(원본 폭 1.8 km 면 약 22 m)
    y_cur = lb[1] - gap_y
    embeds = []
    link = getattr(a,'no_embed',False)
    if want_aerial and not aerial_img:
        print('사진 확인 필요 · 항공사진 수신 실패')
    def section_title(text, y_top):
        # 원본(=사진) 폭의 90 % 안에서 줄을 바꾼다 — 길어져도 사진 범위를 넘어 도곽을 침범하지 않게
        used = draw.add_title(doc.modelspace(), text, lb[0] + W_ / 2, y_top, title_h, W_ * 0.9,
                              cfg['layer_names']['sheet_aux'], cfg['text']['style'])
        return y_top - used - title_h * 0.8

    if aerial_img and getattr(a,'aerial_sheet',False):
        y_top = section_title('항공사진  |  북쪽 위 · 브이월드',y_cur)
        rect = (lb[0],y_top-H_,lb[2],y_top)
        layer = '항공사진_단독'
        draw._ensure_layer(doc,layer,7)
        if link:
            aerial_mod.place_image(doc,aerial_img[0],rect,layer)
        embeds.append(dict(path=aerial_img[0],box=rect,layer=layer,
                           max_px=(cfg.get('embed') or {}).get('aerial_px',2400)))
        y_cur = rect[1]-gap_y

    if topo_block:
        from . import aerial as aerial_mod
        note = ' + '.join(x_ for x_, ok in (('등고선·표고(국토지리정보원 수치지형도)', bool(T)),
                                             ('항공사진(브이월드)', bool(aerial_img))) if ok)
        y_top = section_title(f"지형·항공사진 — 지적도 + {note}" + (f"\\P{shift_note}" if shift_note else ''),
                              y_cur)
        fr = (lb[0], y_top - H_, lb[2], y_top)              # 원본을 그대로 아래로 옮긴 자리
        if aerial_img:
            path, nx, ny, nt, miss, step = aerial_img
            if link:
                aerial_mod.place_image(doc, path, fr, L.get('aerial', '항공사진'))
            embeds.append({'path': path, 'box': fr, 'layer': L.get('aerial', '항공사진'),
                           'max_px': (cfg.get('embed') or {}).get('aerial_px', 2400)})
            print(f"항공사진: {nx}×{ny} 화소 · 화소당 {step / S:.2f} m · 타일 {nt}"
                  + (f" (빈 타일 {miss})" if miss else ''))
        overlay = '항공_지적도중첩' if aerial_img else cfg['layer_names']['sheet_aux']
        draw._ensure_layer(doc,overlay,7)
        doc.modelspace().add_blockref(topo_block, (base[0], base[1] + (fr[1] - lb[1])),
                                      dxfattribs={'layer':overlay})
        print(f"원본 아래: 지형·항공 지도 ({W_ / S:,.0f} × {H_ / S:,.0f} m, 북쪽 위)")
        y_cur = fr[1] - gap_y

    if comparison is not None:
        # 원본 좌표로 비교한다. 항공사진 정합용 이동량은 사용하지 않는다.
        y_cur = comparison.place(doc, data['parcels'], site, cfg, y_cur, gap_y)

    # 4) 브이월드 3D 조감 — 기본 동서남북. 원본 폭에 2×2 로.
    if want_3d:
        from . import shot3d
        sc3 = cfg.get('shot3d') or {}
        f0 = (whole or each)[0]
        rings = [[_to4326(*xy) for xy in core.from_cad(g_, org).exterior.coords] for _, g_, _ in sites]
        bb = core.from_cad(site, org).bounds
        cll = _to4326((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)
        mode = getattr(a,'view_direction',None) or sc3.get('directions','compass')
        heads = shot3d.headings(-f0['rot'], mode)
        print(f"\n3D 조감: {mode} 4방향 · 기울기 {sc3.get('pitch', -45)}° "
              "(한 장에 30초~1분)")
        try:
            # 화면 크기를 키우면 같은 구도(가로 시야 고정)에 화소만 늘고, 브이월드가 더 촘촘한 건물·영상 타일을 내린다
            px = sc3.get('size', [3200, 2000])
            shots = shot3d.capture(rings, cll, out_dir, key, dom, heads, pitch=sc3.get('pitch', -45),
                                   margin=sc3.get('margin', 1.25), stem=f"{stem}_3D", size=(int(px[0]), int(px[1])),
                                   line_w=max(5, int(5 * int(px[0]) / 1600)))
        except Exception as e:
            shots = []
            print(f"  ! 3D 조감을 찍지 못했습니다 · {type(e).__name__}")
        if len(shots)!=4:
            print(f'사진 확인 필요 · 조감도 {len(shots)}/4장')
        if shots:
            y_top = section_title('브이월드 3D 조감 (출처: 브이월드·국토교통부)', y_cur)
            unit = W_ / 840.0                                  # image_grid 의 여백·글자 기준(도곽 840 폭과 같은 비율)
            gh = W_ * 0.66                                     # 1600×1000 그림 2×2 + 제목 줄
            fr3 = (lb[0], y_top - gh, lb[2], y_top)
            for p_, b_ in draw.image_grid(doc, fr3, [(p_, f"{d_}쪽에서") for p_, _, d_ in shots], unit,
                                          L.get('shot3d', '3D조감'), cfg['layer_names']['sheet_aux'],
                                          cfg['text']['style'],link=link):
                embeds.append({'path': p_, 'box': b_, 'layer': L.get('shot3d', '3D조감'),
                               'max_px': (cfg.get('embed') or {}).get('shot3d_px', 1200)})
            print(f"원본 아래: 3D 조감 {len(shots)}장")
            y_cur = fr3[1] - gap_y

    elev = []
    if T and T['spots'] or (T and T['contours']):
        pts = [p_ for p_ in T['spots']]
        for g_, z_, _ in T['contours']:
            for q_ in ([g_] if g_.geom_type == 'LineString' else list(getattr(g_, 'geoms', []))):
                pts += [(x_, y_, z_) for x_, y_, *_ in list(q_.coords)[::3]]
        pts = [p_ for p_ in pts if site.buffer(150 * S).contains(Point(p_[0], p_[1]))]
        for _, g_, _ in sites:
            last = None
            for (vx, vy) in list(g_.exterior.coords)[:-1]:
                if last and math.hypot(vx - last[0], vy - last[1]) < 15 * S:
                    continue
                z = core.interp_elev(pts, vx, vy)
                if z is None:
                    continue
                last = (vx, vy)
                lon, lat = _to4326(vx / S + org[0], vy / S + org[1])
                elev.append({'lat': round(lat, 7), 'lon': round(lon, 7), 'el': round(z, 1)})
        print(f"표고 표본 {len(pts)}개 → 꼭지점 {len(elev)}개 참고표고 (도면에는 넣지 않음)")

    if embeds and not link:
        from . import ole_picture
        try:
            frames_ole = ole_picture.insert(doc,embeds,(cfg.get('embed') or {}).get('tile_px',1200))
        except Exception as exc:
            from . import aerial as aerial_mod
            for item in embeds:
                aerial_mod.place_image(doc,item['path'],item['box'],item['layer'])
            print(f'사진 확인 필요 · OLE 내장 실패({type(exc).__name__}) · 원본 사진을 도면과 함께 보관하세요.')
        else:
            print(f'사진 OLE 내장 · {len(embeds)}자리 · {len(frames_ole)}개 · 원본 사진 없이 열 수 있습니다.')
    draw.set_view(doc)
    dxf_path = os.path.join(out_dir, stem + '.dxf')
    doc.saveas(dxf_path)
    from .disclosure import credits
    credits(out_dir,vworld=meta.get('source','vworld')=='vworld' or want_aerial or want_3d)
    print(f"\nDXF 저장: {dxf_path}")
    dwg = draw.to_dwg(dxf_path, out_dir)
    print(f"DWG 저장 · {doc.dxfversion} · {dwg}" if dwg else "DWG 변환 생략 · ODA 설치와 변환 결과 확인 필요")
    if embeds and link:
        print('외부 참조 선택 · 원본 사진을 도면과 함께 보관하세요.')

    from . import report as rep_mod
    lon, lat = _to4326(site.centroid.x / S + org[0], site.centroid.y / S + org[1])
    html = rep_mod.build(out_dir, meta, cfg, dict(site_area=site.area / 1e6, xr_area=xr.area / 1e6 if xr is not None else None,
                                                  setback=SB, scale=scale, rot=rot, rot_name=nm,
                                                  rows=rows, left=left, inside=inside, wl=wl_all,
                                                  center=(lat, lon), elev=elev, eum=p,
                                                  stem=stem, project=project, summary=summary_all()))
    print(f"리포트: {html}")
    if getattr(a, 'vworld', False):
        open_sites(addr, pnu, lat, lon)


def _regulation(a, cfg, meta, org, site, data, addr, pnu, SB, force):
    """도곽 개요(토지이용계획). 면적을 받아 줄 목록을 만드는 함수를 돌려준다.

    규제는 브이월드에서 자동 수집한다. 토지이음 붙여넣기 파일이 있으면 그 값이 우선한다.
    여러 대지일 때 도곽마다 면적만 바꿔 같은 규제를 쓴다.
    """
    reg, lu, lc, hit, ord_, p = {}, [], {}, [], None, None
    lus, n_ok, n_fail, inside, ords, zone_names = None, 0, 0, [], {}, set()
    auto = False
    if meta.get('source', 'vworld') == 'vworld':
        try:
            site5186 = core.from_cad(site, org)
            reg, failed = vworld.fetch_regulations(site5186)
            hit = sorted({nm for (c, nm), g in data['paved'] + data['planned']
                          if g.intersects(site)}
                         | {n for n, c, g in data['overlap'] if g.intersects(site)})
            # 토지이음에서 옮겨 적던 '지역·지구등'을 대지 안 모든 필지로 모은다(0.8.1). 전에는 대표필지
            # 한 필지만 봐서 큰 대지에서 빠지는 항목이 있었다.
            inside = [rr for rr, g in data['parcels'] if site.contains(g.representative_point())]
            lus = None
            if inside:
                try:
                    lus, n_ok, n_fail = vworld.land_use_many([rr.get('PNU') for rr in inside])
                    print(f"토지이용계획 API: 대지 안 {n_ok}필지 · {len(lus)}개 항목"
                          + (f" · 조회 실패 {n_fail}필지" if n_fail else ''))
                    for nm, v in lus.items():
                        print(f"    {nm}: 포함 {v['포함']} · 저촉 {v['저촉']} · 접함 {v['접함']}  ({v['code']})")
                    if not n_ok:
                        lus = None
                except Exception as e:
                    print(f"토지이용계획 조회 실패(공간정보로 대체): {e}")
                    lus = None
            if pnu:
                try:
                    lu = vworld.land_use_attr(pnu)
                    lc = vworld.land_characteristics(pnu)
                except Exception as e:
                    if lus is None:
                        print(f"대표필지 토지이용계획 조회 실패(공간정보로 대체): {e}")
            zone_names = set(core.ZONE_NAME.values())
            # 필지 API가 일부 누락되면 대지와 실제로 겹치는 용도지역도 대조한다.
            if not reg.get('용도지역'):
                mapped = {}
                for record, geom in data.get('zones', []):
                    name = core.zone_label(record)
                    if name in zone_names:
                        area = geom.intersection(site).area / (S*S)
                        if area >= 1:
                            mapped[name] = mapped.get(name, 0) + area
                if mapped:
                    reg['용도지역'] = mapped
            zones = []
            if lus:
                zones = [nm for nm, v in lus.items() if nm in zone_names and v['포함'] + v['저촉']]
            elif lu:
                zones = [nm for nm, _cf in lu if nm in zone_names]
            za = {k: v for k, v in (reg.get('용도지역') or {}).items() if n_fail or not zones or k in zones}
            if za:
                zones = [k for k, _ in sorted(za.items(), key=lambda kv: -kv[1])]
            # 건폐율·용적률은 API 에 없다. 토지이음(그 지자체 조례값)에서 받고, 안 되면 등록한 조례 표,
            # 그것도 없으면 시행령 상한을 참고로 적는다(0.8.2, 사용자 2026-10-30 '못 채우는 것만 토지이음 기준으로').
            from . import eum as eum_mod
            gy = {}
            if zones and (pnu or inside):
                code_of = {v: k for k, v in core.ZONE_NAME.items()}
                try:
                    gy = eum_mod.fetch_gy(pnu or inside[0].get('PNU'), [code_of.get(z) for z in zones])
                except Exception as e:
                    print(f"토지이음 건폐율·용적률 조회 실패(조례 표로): {e}")
            ords = {}
            for z in zones:
                local = ordinance.lookup(addr, z, force=force)
                row = eum_mod.combine_rates(gy.get(z), local)
                ords[z] = row
                print(f"건축 기준 {z} · {row.get('근거', '조례 확인 필요')}")
            zone = zones[0] if zones else None
            ord_ = ords.get(zone)
            got = {k: list(v) for k, v in reg.items()}
            print(f"공간정보 규제: {got}" + (f" · 못 받은 레이어 {failed}" if failed else ""))
            auto = True
        except Exception as e:
            print(f"규제 자동 수집 실패(계속 진행): {e}")
    if a.eum and os.path.exists(a.eum):
        from . import eum as eum_mod
        p = eum_mod.parse(open(a.eum, encoding='utf-8').read())
        print(f"토지이음 붙여넣기 우선 반영: 용도지역 {p['용도지역']} · 건폐율 {p['건폐율']} · 용적률 {p['용적률']}")

        def lines_for(area):
            return eum_mod.to_cad_lines(p, area, setback=SB)
    elif auto and lus:
        print("토지이음 붙여넣기 없음 → 토지이용계획 API(대지 안 모든 필지)로 토지이음 양식을 채웠습니다")
        jm = collections.Counter(core.jimok(rr.get('JIBUN')) for rr in inside)

        def lines_for(area):
            return vworld.site_lines(lus, n_ok, n_fail, area, addr, zone_area=reg.get('용도지역'),
                                     jimok=jm, ordn=ords, setback=SB, zone_names=zone_names)
    elif auto:
        print("토지이음 붙여넣기 없음 → 브이월드 자동 수집분으로 채웠습니다 "
              "(건폐율·용적률은 용도지역별로 별도 조회)")

        def lines_for(area):
            lines = vworld.regulation_lines(reg, area, hit, addr, SB,
                                            land_use=lu, land_char=lc, ordn=ord_, zone_rates=ords)
            if n_fail:
                lines.append(f'필지 조회 : 미조회 {n_fail}필지 (공간정보 참조)')
            return lines
    else:
        print("토지이음: --eum 파일이 없어 자리표시자를 넣었습니다")

        def lines_for(area):
            return ['[토지이용계획]', f'사업대상지 면적 : {area:,.2f} ㎡ (CAD 실측)',
                    '용도지역 : 미입력', '건폐율 : 미입력', '용적률 : 미입력',
                    *ordinance.setback_lines(SB),
                    '※ 토지이음 내용 미입력']
    return lines_for, p, lu, lc, reg, hit, ord_


# pnu 만 주면 드롭다운만 채워지고 표가 비어 있다. 아래 파라미터를 다 줘야 조회까지 된다.
EUM_URL = ('https://www.eum.go.kr/web/ar/lu/luLandDet.jsp'
           '?selGbn=umd&isNoScr=script&s_type=1&mode=search&add=land&pnu={pnu}')
VWORLD_URL = 'https://map.vworld.kr/map/maps.do'


def open_sites(addr, pnu=None, lat=None, lon=None):
    """대지 레벨과 토지이용계획을 손으로 확인하러 갈 창을 띄운다.

    둘 다 **조회까지 자동으로 되지는 않는다.** 확인한 것:

    - 토지이음은 **파라미터를 다 주면 그 필지가 조회까지 된 채로 열린다**(EUM_URL).
      `?pnu=` 만 주면 드롭다운만 차고 표는 비어 있다.
    - 브이월드 지도는 검색어를 아예 URL로 받지 않는다(mode·qCode·msspsnIdntfccd·goMap 뿐).
      그래서 지번을 클립보드에 넣어 둔다.
    """
    kw = ''
    if addr:
        t = str(addr).split()
        kw = ' '.join(t[-2:]) if len(t) >= 2 else str(addr)
    print()
    if pnu:
        url = EUM_URL.format(pnu=pnu)
        print(f'토지이음 (행위제한·건폐율·용적률): {url}')
        print('  그 필지가 조회된 채로 열린다. 대지안의 공지는 왼쪽 [행위제한내용설명 > 건축선]')
        _browse(url)
    else:
        print('토지이음: 대표필지 PNU를 못 찾아 열지 못했습니다.')
    if kw:
        try:
            # clip.exe 는 UTF-16LE 를 받는다. BOM 을 붙이면 그 글자까지 들어간다.
            subprocess.run([os.path.join(os.environ['SystemRoot'],'System32','clip.exe')],
                           input=kw.encode('utf-16-le'), env=preferences.public_env(), check=True, timeout=10)
            print(f'클립보드: {kw}   ← 두 사이트 검색창에 그대로 붙여넣으면 된다')
        except Exception as e:
            print(f'클립보드에 넣지 못했습니다({e}). 직접 입력: {kw}')
    if lat and lon:
        print(f'대지 중심 위경도: {lat:.6f}, {lon:.6f}   (꼭지점 좌표는 리포트 5절)')
    print(f'브이월드 (지형 절대고도로 꼭지점 레벨): {VWORLD_URL}')
    print('  검색창에 Ctrl+V · 엔터')
    _browse(VWORLD_URL)


def _browse(url):
    try:
        webbrowser.open(url)
    except Exception as e:
        print(f'  브라우저를 열지 못했습니다({e}). 위 주소를 직접 여십시오.')


SITE_FILE = '작업본.dxf'


def site_dir(work_dir, name):
    """대지 하나가 쓰는 폴더. 작업본·변환본·출력이 모두 여기 들어간다."""
    return os.path.join(work_dir, name)


def _works(work_dir):
    """작업본 목록. 최근에 손댄 것(작업본 DXF·DWG 중 최신 수정 시각)이 먼저.

    대지마다 제 폴더를 갖는다(`작업/<대지이름>/작업본.dxf`).
    전에는 폴더 생성 시각으로 줄 세웠는데, 폴더를 옮기면(2026-10-06 정식 설치) 그 시각이
    전부 바뀌어 순서가 뒤섞였다. 파일 수정 시각은 옮겨도 남는다. 앱도 같은 순서를 쓴다.
    """
    out = []
    for d in glob.glob(os.path.join(work_dir, '*')):
        if not os.path.isdir(d):
            continue
        ts = [os.path.getmtime(f) for f in (os.path.join(d, SITE_FILE[:-4] + e) for e in ('.dxf', '.dwg'))
              if os.path.exists(f)]
        if ts:
            out.append((max(ts), os.path.basename(d)))
    out.sort(reverse=True)
    return [n for _, n in out]


def _check_closed(paths):
    """CAD 가 작업본을 열고 있으면 멈춘다. 아무것도 받거나 옮기기 전에 부른다.

    열린 채로 진행하면 옮기기가 반쯤 되다 멈춰 백업 사본만 쌓이고(2026-09-29 시험에서 겪음),
    되더라도 CAD 가 나중에 저장하면 새 작업본을 옛 것으로 덮어쓴다.
    """
    for p in paths:
        if not os.path.exists(p):
            continue
        try:
            open(p, 'r+b').close()
        except PermissionError:
            raise SystemExit(f"CAD 에서 작업본이 열려 있습니다: {os.path.basename(p)}\n"
                             "  CAD 에서 저장하고 그 창을 닫은 뒤 다시 누르십시오. 아무것도 바꾸지 않았습니다.")


def _work_file_raw(work_dir, name):
    """작업본 DXF·DWG 중 최근에 고친 것의 경로(변환하지 않는다). 목록 표시용."""
    ps = [os.path.join(site_dir(work_dir, name), SITE_FILE[:-4] + e) for e in ('.dxf', '.dwg')]
    ps = [p for p in ps if os.path.exists(p)]
    return max(ps, key=os.path.getmtime)


def _has_site(dxf_path, layer='site'):
    try:
        import ezdxf
        return bool(draw.site_entities(ezdxf.readfile(dxf_path), layer))     # 블록 안의 것도 센다
    except Exception:
        return False


def site_folder(work_path):
    """작업본 경로에서 대지 폴더(작업/<대지>). DWG 작업본은 '_변환' 폴더의 DXF 로 읽으므로 그 위로 올라간다.
    수치지형도·출력은 대지 폴더 기준이다(0.7.4 까지 DWG 작업본에서 '_변환/수치지형도' 를 찾던 잘못)."""
    d = os.path.dirname(os.path.abspath(work_path))
    return os.path.dirname(d) if os.path.basename(d) == '_변환' else d


def _work_file(work_dir, name):
    """작업본 경로. DWG로 저장했으면 그쪽이 최신이므로 DXF로 되돌려 쓴다."""
    sd = site_dir(work_dir, name)
    dxf = os.path.join(sd, SITE_FILE)
    dwg = dxf[:-4] + '.dwg'
    if not os.path.exists(dwg):
        return dxf
    # 경계를 지우거나 새로 만든 DXF도 최신 작업본이다. 경계 유무로 옛 DWG를 되살리지 않는다.
    if os.path.exists(dxf) and os.path.getmtime(dxf) >= os.path.getmtime(dwg):
        return dxf
    print('작업본이 DWG로 저장돼 있습니다. DXF로 되돌려 읽습니다.')
    conv = draw.to_dxf(dwg, os.path.join(sd, '_변환'))
    if not conv:
        raise SystemExit('DWG를 DXF로 바꾸지 못했습니다. ODA File Converter가 필요합니다. '
                         'CAD에서 작업본을 DXF로 저장하셔도 됩니다.')
    return conv


def migrate(work_dir, dry=True):
    """옛 구조(평평한 `작업본_이름.dxf` · `출력_이름/`)를 대지별 폴더로 옮긴다."""
    moves = []
    for p in glob.glob(os.path.join(work_dir, '작업본_*.*')):
        stem, ext = os.path.splitext(os.path.basename(p))
        name = stem[4:]
        moves.append((p, os.path.join(site_dir(work_dir, name), SITE_FILE[:-4] + ext)))
    for p in glob.glob(os.path.join(work_dir, '출력_*')):
        if not os.path.isdir(p):
            continue
        name = os.path.basename(p)[3:]
        stamp = datetime.datetime.fromtimestamp(os.path.getctime(p)).strftime('%Y%m%d')
        base = name
        for suf in ('_v2', '_v3', '_v4', '_v5'):          # 옛 시험본 꼬리표를 뗀다
            if base.endswith(suf):
                base = base[:-len(suf)]
                break
        dst = os.path.join(site_dir(work_dir, base), f'{stamp}_출력')
        n = 2
        while dst in [d for _, d in moves] or os.path.exists(dst):
            dst = os.path.join(site_dir(work_dir, base), f'{stamp}_출력_{n}')
            n += 1
        moves.append((p, dst))
    if not dry:
        for src, dst in moves:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
    return moves


def cmd_migrate(a):
    moves = migrate(a.dir, dry=not a.go)
    if not moves:
        print('옮길 것이 없습니다. 이미 대지별 폴더입니다.')
        return
    for src, dst in moves:
        print(f"  {os.path.basename(src)}  ->  "
              f"{os.path.relpath(dst, a.dir)}")
    print(('옮겼습니다.' if a.go else '위처럼 옮깁니다. 실제로 옮기려면 --go 를 붙이십시오.'))


def cmd_works(a):
    """2_build.bat 이 쓰는 목록·선택 도우미."""
    names = _works(a.dir)
    if not names:
        raise SystemExit(1)
    if not a.pick:
        for i, n in enumerate(names, 1):
            # 대지별 폴더로 바꾼 뒤에도 옛 `작업본_이름.dxf` 를 찾아 목록이 죽었다(2026-09-29 수정)
            when = datetime.datetime.fromtimestamp(os.path.getmtime(_work_file_raw(a.dir, n)))
            print(f'  {i}) {n}   ({when:%m-%d %H:%M})')
        return
    sel = a.pick.strip()
    if sel.isdigit() and 1 <= int(sel) <= len(names):
        print(names[int(sel) - 1])
        return
    if sel.lower().endswith('.dxf'):
        sel = sel[:-4]
    if sel.startswith('작업본_'):
        sel = sel[4:]
    if sel in names:
        print(sel)
        return
    raise SystemExit(1)


def cmd_ordinance(a):
    if getattr(a, 'setback', None):
        v = [float(x) for x in a.setback.replace(' ', '').split(',')]
        road, other = v[0], (v[1] if len(v) > 1 else v[0])
        road = int(road) if float(road).is_integer() else road
        other = int(other) if float(other).is_integer() else other
        p = ordinance.save_setback(a.sido, road, other, a.use, a.note, a.asof, '사용자 확인')
        print(f"대지안의 공지 등록: {a.sido} {a.use} → 건축선 {road}m / 인접대지 {other}m")
        print(f"  {p}")
        return
    if a.list or not (a.sido and a.zone):
        d = ordinance.load()
        if not d:
            print("등록된 조례값이 없습니다.")
        for sido, zones in d.items():
            print(f"[{sido}]")
            for z, v in zones.items():
                print(f"   {z:16} 건폐율 {v.get('건폐율')}% · 용적률 {v.get('용적률')}%  ({v.get('근거','')})")
        if not (a.sido and a.zone):
            return
    if a.bcr is None or a.far is None:
        raise SystemExit("--bcr 와 --far 가 필요합니다")
    p = ordinance.save(a.sido, a.zone, a.bcr, a.far, a.note, a.asof, '사용자 입력')
    print(f"등록: {a.sido} {a.zone} → 건폐율 {a.bcr}% / 용적률 {a.far}%  ({p})")


def cmd_doctor(a):
    print("지적도 및 대지 생성 — 환경 점검\n")
    import importlib
    for m in ['ezdxf', 'shapely', 'shapefile', 'pyproj', 'yaml', 'numpy', 'PIL', 'websocket', 'rhino3dm', 'reportlab']:
        try:
            mod = importlib.import_module(m)
            print(f"  [OK ] {m:10} {getattr(mod, '__version__', '')}")
        except Exception as e:
            pkg = {'shapefile': 'pyshp', 'PIL': 'pillow', 'websocket': 'websocket-client', 'rhino3dm': 'rhino3dm==9.2.0'}.get(m, m)
            print(f"  [없음] {m:10} → pip install {pkg}")
    try:
        from importlib.metadata import version
        importlib.import_module('DracoPy')
        draco = version('DracoPy')
    except Exception:
        draco = '없음'
    print(f'  [선택] 브이월드 3D 직접 조회 · DracoPy {draco}'
          + (' → python -m pip install DracoPy==2.2.0' if draco!='2.2.0' else ''))
    from . import shot3d
    br = shot3d.browser()
    print(f"  [{'OK ' if br else '없음'}] 크롬/엣지  {br or '→ 3D 조감·수치지형도 받기 불가'}")
    from . import outputs
    profile = preferences.current()
    rows = outputs.discover(profile)
    _, labels, errors, summary = outputs.describe(profile,rows)
    for key, title in outputs.TITLES.items():
        print(f'  [{title}] {labels[key]}')
    print('  저장 형식 ·',summary)
    for note in errors.values():
        print('  확인 필요 ·',note)
    print()
    print("[고정 자산]  " + (os.environ.get('JIJEOK_HOME') or ROOT))
    for kind in ('도곽', '지적', '수치지형도'):
        v = find_asset(kind)
        if not v and kind=="도곽":
            print("  [OK ] 내장 기본 도곽")
            continue
        print(f"  [{'OK ' if v else '없음'}] assets/{kind:8} {os.path.basename(v) if v else ''}")
    k = preferences.current()['key']
    print()
    print(f"[VWorld]  인증키 {'설정됨' if k else '없음 → 데이터 설정에서 입력'}")
    if k:
        try:
            n = len(vworld.fetch('zone', (175400, 549200, 175600, 549400)))
            print(f"  [OK ] 2D데이터 API 응답 (시험 조회 {n}건)")
        except Exception as e:
            print(f"  [실패] {str(e).replace(k,'***')}")
    if a.data:
        shp = core.find_shapefiles(a.data)
        for k in ('LDREG', 'UQ111', 'UQ161'):
            print(f"  [{'OK ' if k in shp else '없음'}] {k:6} {os.path.basename(shp.get(k, ''))}")
    for f in ['malgun.ttf', 'gulim.ttc']:
        p = os.path.join(os.environ.get('WINDIR', os.environ.get('SystemRoot', '')), 'Fonts', f)
        print(f"  [{'OK ' if os.path.exists(p) else '없음'}] 폰트 {f}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog='jijeokdo', description='지적도 및 대지 생성')
    ap.add_argument('--confirm-data-rights',action='store_true',help='영상·3D 자료의 저장 및 가공 권한을 별도로 확인한 경우에만 지정')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p1 = sub.add_parser('prepare', help='지적도 작업본 DXF 만들기')
    p1.add_argument('--auto-topo', action='store_true', help='새 작업본 범위의 국토정보플랫폼 수치지형도 조회·신청 안내 및 수신')
    p1.add_argument('--source', choices=['vworld', 'shp'], default='vworld',
                    help='자료 출처 (기본 vworld: 자동 수집)')
    p1.add_argument('--data', help='shapefile 폴더 (--source shp 일 때. 생략하면 assets/지적)')
    p1.add_argument('--near', help='--jibun 으로 찾을 때 대략 위치 경도,위도')
    p1.add_argument('--address', help='대지 주소 (예: "예시시 예시구 예시동 123-1") — 가장 간단')
    p1.add_argument('--jibun', help='기준 지번 (예: 123-1). --near 와 함께')
    p1.add_argument('--center', help='경도,위도')
    p1.add_argument('--center5186', help='EPSG:5186 x,y')
    p1.add_argument('--radius', type=float, default=600,
                    help='작업본 반경 m (기본 600). 경계를 그리는 데 쓰는 범위일 뿐이고 '
                         '도면의 주변 범위는 build 가 축척에 맞춰 정한다')
    p1.add_argument('--out', required=True, help='작업본 DXF 경로')
    p1.add_argument('--config')
    p1.add_argument('--open-cad', dest='open_cad', action='store_true',
                    help='다 만들면 작업본을 CAD로 연다')
    p1.add_argument('--open', dest='vworld', action='store_true',
                    help='주소 필지로 토지이음·브이월드를 연다(조례·건축선 확인용). 지번은 클립보드에')
    p1.set_defaults(func=cmd_prepare)

    p2 = sub.add_parser('build', help='경계가 그려진 작업본으로 최종 도면 만들기')
    p2.add_argument('--work', help='작업본 DXF (site 레이어에 경계). --pick 를 쓰면 생략')
    p2.add_argument('--template', help='도곽 DXF (데이터 설정의 블록과 일치해야 함)')
    p2.add_argument('--out', help='출력 폴더. --pick 를 쓰면 생략 가능')
    p2.add_argument('--project', help='도곽 PROJECT 속성에 넣을 사업명')
    p2.add_argument('--topo', help='수치지형도 DXF 폴더 (없으면 작업본 폴더의 수치지형도/)')
    p2.add_argument('--aerial', dest='aerial', action='store_true', default=None,
                    help='지형·항공 도곽에 항공사진을 넣는다(기본: 설정 extras.aerial)')
    p2.add_argument('--aerial-sheet', action='store_true',help='항공사진 중첩도와 별도로 사진만 한 장 더 배치')
    p2.add_argument('--no-aerial', dest='aerial', action='store_false')
    p2.add_argument('--compare-topo', action='store_true', help='원본 아래에 지적도와 수치지형도 선형 비교도 추가')
    p2.add_argument('--auto-topo', action='store_true', help='비교도 생성 전 작업본에 빠진 수치지형도 받기')
    p2.add_argument('--shot3d', dest='shot3d', action='store_true', default=None,
                    help='브이월드 3D 조감 도곽을 만든다(기본: 설정 extras.shot3d)')
    p2.add_argument('--view-direction',choices=['compass','diagonal','cardinal'],default=None,
                    help='조감 방향 · 동서남북 / 대지 대각선 / 대지 정면')
    p2.add_argument('--no-shot3d', dest='shot3d', action='store_false')
    p2.add_argument('--no-embed', dest='no_embed', action='store_true',
                    help='기본 OLE 내장을 끄고 사진 파일을 외부 참조로 연결')
    p2.add_argument('--eum', help='토지이음 붙여넣기 텍스트 파일')
    p2.add_argument('--name', help='산출물 파일명(확장자 제외)')
    p2.add_argument('--config')
    p2.add_argument('--open', dest='vworld', action='store_true',
                    help='다 만든 뒤 토지이음(해당 필지)과 브이월드 지도를 연다. '
                         '브이월드 검색어는 클립보드에 넣는다')
    p2.add_argument('--ordinance', help='조례 표의 지자체 이름. 주소와 상관없이 이 조례를 쓴다 '
                                        '(대지안의 공지·건폐율·용적률)')
    p2.add_argument('--setback', help="대지안의 공지 '도로변,인접대지' m (예: 3,3). "
                                      "직접 입력한 값이 자동 조회보다 우선합니다.")
    p2.add_argument('--setback-use',choices=('아파트','연립주택','다세대주택'),
                    help='단일 주거지역 공지 조회용 주택 유형 (기본은 일반 아파트)')
    p2.add_argument('--worksdir', help='작업본 폴더 (--pick 과 함께)')
    p2.add_argument('--pick', help='작업본 번호 또는 이름. 한글 파일명이 cmd 를 거치지 않게 한다')
    p2.add_argument('--sheets', choices=SHEET_MODES, default='all',
                    help='대지가 여럿일 때: all 전체+개별 도곽 / whole 전체만 / each 개별만')
    p2.add_argument('--scale-each', dest='scale_each', type=int,
                    help='개별 도곽의 출력(A3) 축척 분모로 고정한다 (예: 800). 생략하면 자동')
    p2.add_argument('--scale', type=int,
                    help='출력(A3) 축척 분모로 고정한다 (예: 500). 생략하면 자동')
    p2.add_argument('--radius', type=float,
                    help='주변 범위 반경 m 를 직접 준다. 생략하면 추천값(축척·도곽에 맞춤)')
    p2.set_defaults(func=cmd_build)

    p8 = sub.add_parser('recommend', help='경계를 그린 작업본의 추천 주변 범위만 계산')
    p8.add_argument('--work', help='작업본 DXF')
    p8.add_argument('--worksdir', help='작업본 폴더 (--pick 과 함께)')
    p8.add_argument('--pick', help='작업본 번호 또는 이름')
    p8.add_argument('--config')
    p8.add_argument('--sheets', choices=SHEET_MODES, default='all',
                    help='대지가 여럿일 때: all 전체+개별 도곽 / whole 전체만 / each 개별만')
    p8.add_argument('--scale', type=int, help='출력 축척 고정(build 와 같다)')
    p8.add_argument('--scale-each', dest='scale_each', type=int, help='개별 도곽 축척 고정')
    p8.set_defaults(func=cmd_recommend)

    p9 = sub.add_parser('sites', help='작업본의 주소 필지로 토지이음·브이월드 다시 열기')
    p9.add_argument('--work', help='작업본 DXF')
    p9.add_argument('--worksdir', help='작업본 폴더 (--pick 과 함께)')
    p9.add_argument('--pick', help='작업본 이름')
    p9.add_argument('--config')
    p9.set_defaults(func=cmd_sites)

    p12 = sub.add_parser('embed', help='권한이 있는 그림만 DWG 사본에 내장. GstarCAD를 닫고 실행. 클립보드가 교체되며 기록·동기화에 남을 수 있음')
    p12.add_argument('--out', required=True, help='결과 폴더(<날짜>_출력)')
    p12.add_argument('--config')
    p12.set_defaults(func=cmd_embed)

    p11 = sub.add_parser('topo', help='작업본 범위의 수치지형도를 국토정보플랫폼에서 신청·받기')
    p11.add_argument('--work', help='작업본 DXF')
    p11.add_argument('--worksdir', help='작업본 폴더 (--pick 과 함께)')
    p11.add_argument('--pick', help='작업본 이름')
    p11.set_defaults(func=cmd_topo)

    p10 = sub.add_parser('extend', help='작업본 범위를 넓힌다. 그린 경계는 그대로 옮긴다')
    p10.add_argument('--auto-topo', action='store_true', help='새 작업본 범위의 국토정보플랫폼 수치지형도 조회·신청 안내 및 수신')
    p10.add_argument('--worksdir', required=True)
    p10.add_argument('--pick', required=True, help='작업본 이름')
    p10.add_argument('--radius', type=float, required=True, help='새 반경 m')
    p10.add_argument('--config')
    p10.add_argument('--open-cad', dest='open_cad', action='store_true')
    p10.set_defaults(func=cmd_extend)

    p4 = sub.add_parser('ordinance', help='조례 건폐율·용적률 등록/조회')
    p4.add_argument('--sido', help='시도 또는 시군구 이름 (주소에 포함되는 문자열)')
    p4.add_argument('--zone', help='용도지역 (예: 제2종일반주거지역)')
    p4.add_argument('--bcr', type=float, help='건폐율 %%')
    p4.add_argument('--far', type=float, help='용적률 %%')
    p4.add_argument('--note', default='', help='근거 조문')
    p4.add_argument('--asof', default='', help='기준일')
    p4.add_argument('--list', action='store_true', help='등록된 값 보기')
    p4.add_argument('--setback', help="대지안의 공지 '건축선,인접대지' m (예: 3,3)")
    p4.add_argument('--use', default='공동주택', help='건축물 용도 (기본: 공동주택)')
    p4.set_defaults(func=cmd_ordinance)

    p7 = sub.add_parser('migrate', help='옛 평평한 구조를 대지별 폴더로 옮긴다')
    p7.add_argument('--dir', required=True)
    p7.add_argument('--go', action='store_true', help='실제로 옮긴다 (없으면 미리보기)')
    p7.set_defaults(func=cmd_migrate)

    p5 = sub.add_parser('works', help='작업본 목록/선택 (배치 파일용)')
    p5.add_argument('--dir', required=True)
    p5.add_argument('--pick', default='')
    p5.set_defaults(func=cmd_works)

    model = sub.add_parser('model', help='저장한 대지 경계로 SketchUp 또는 Rhino 모델 생성')
    model.add_argument('--auto-topo', action='store_true', help='새 작업본 범위의 국토정보플랫폼 수치지형도 조회·신청 안내 및 수신')
    model.add_argument('--worksdir', required=True)
    model.add_argument('--pick', required=True)
    model.add_argument('--margin', type=int, choices=[30,50,80,120,150],default=80)
    model.add_argument('--radius', type=int, help='대지 전체 외접 사각형 중심에서 원형 반경(m), 최대 3000')
    model.add_argument('--parcel-center',type=float,nargs=3,metavar=('X','Y','M'),help='선택 지도 중심(5186)과 조회 여유')
    model.add_argument('--pnus',help='선택 필지 PNU, 쉼표 구분')
    model.add_argument('--parcel-hash')
    model.add_argument('--regional',action='store_true',help='표고 부족 시 공개 광역 지형으로 조감만 생성')
    model.add_argument('--flat', action='store_true')
    model.add_argument('--no-view', action='store_true')
    model.add_argument('--no-ramps', action='store_true',help='추정 턱낮춤 생략')
    model.add_argument('--photo',action='store_true')
    model.add_argument('--ngii-ortho',action='store_true')
    model.add_argument('--live-photo',action='store_true',help='SketchUp을 열 때만 항공영상 조회 (선택)')
    _scene_options(model)
    model.add_argument('--reopen', action='store_true')
    detail = model.add_mutually_exclusive_group()
    detail.add_argument('--building-glb', metavar='GLB', help='새 모델에 3dmap.kr 기본 파일명의 GLB 사용')
    consent = '브이월드 운영기관의 3D 건물 가공·저장 승낙을 받은 경우에만 실행하세요. 실행 시 승낙을 받은 것으로 확인합니다.'
    detail.add_argument('--vworld-buildings',action='store_true',
                        help='주변 건물 상세를 브이월드 3D에서 직접 조회 · '+consent)
    model.add_argument('--off', default='',
                       help='넣지 않을 대지요소 키, 쉼표로 (site3d/elements.py). 예: lights,street_trees')
    model.add_argument('--auto-rules', default='',
                       help='이번 생성에 허용할 파생 형상 규칙 키, 쉼표로. 생략 시 관찰 모드')
    model.add_argument('--estimate-cost', action='store_true',
                       help='같은 작업본과 설정의 직전 비용 실측만 읽기')
    rhino = sub.add_parser('rhino', help='기존 대지 데이터 또는 SKP에서 Rhino 파일 저장')
    source = rhino.add_mutually_exclusive_group(required=True)
    source.add_argument('--skp', help='기존 대지 SKP 경로')
    source.add_argument('--model', help='기존 model.json 경로 · SketchUp 불필요')
    rhino.add_argument('--level',help='계획고 EL(m) 또는 balance · 생략 시 현황')
    rhino.add_argument('--grade-mode',choices=['wall','slope'],default='wall')
    rhino.set_defaults(func=cmd_rhino)
    study = sub.add_parser('study',help='저장 모델의 대지 검토 창')
    study.add_argument('--model',required=True)
    study.set_defaults(func=cmd_study)
    panel = sub.add_parser('rhino-panel',help='기존 대지 데이터로 Rhino 계획고·자동 보정 창 열기')
    panel.add_argument('--model',required=True)
    panel.set_defaults(func=cmd_rhino_panel)
    _fast_view_switch(model)
    model.set_defaults(func=cmd_model)

    replay_scene = sub.add_parser('replay-scene', help='저장한 대지 모델로 표현을 바꾼 별도 사본 생성')
    replay_scene.add_argument('--folder', required=True, help='model.json이 있는 완료 폴더')
    replay_scene.add_argument('--no-view', action='store_true', help='저장 검증 뒤 자동 열기 생략')
    _scene_options(replay_scene, replay=True)
    _fast_view_switch(replay_scene)
    replay_scene.set_defaults(func=cmd_replay_scene)

    building_glb = sub.add_parser('apply-building-glb',help='완료 모델의 model.json으로 GLB 시각 사본 생성')
    building_glb.add_argument('--folder',required=True,help='model.json을 포함한 완료 폴더')
    building_glb.add_argument('--building-glb',required=True,metavar='GLB',help='3dmap.kr 기본 파일명의 GLB')
    building_glb.add_argument('--no-view',action='store_true')
    _fast_view_switch(building_glb)
    building_glb.set_defaults(func=cmd_apply_building_glb)

    direct = sub.add_parser('apply-vworld-buildings',
                            help='완료 결과에 브이월드 3D 직접 조회 적용 · '+consent,
                            description=consent+' 기존 SKP 수동 편집은 반영되지 않습니다.')
    direct.add_argument('--folder',required=True,help='model.json을 포함한 완료 폴더')
    direct.add_argument('--no-view',action='store_true')
    _fast_view_switch(direct)
    direct.set_defaults(func=cmd_apply_building_glb,building_glb=None,vworld_buildings=True)

    preview = sub.add_parser('preview-vworld-buildings',help='완료한 모델 위치를 브이월드 3D 지도에서 미리보기')
    preview.add_argument('--folder',required=True,help='model.json을 포함한 완료 폴더')
    preview.set_defaults(func=cmd_preview_vworld_buildings)

    diagnose = sub.add_parser('diagnose', help='기존 대지모델링 결과로 도시 진단 보고서 생성')
    diagnose.add_argument('--folder', required=True, help='model.json이 있는 대지모델링 결과 폴더')
    diagnose.add_argument('--output-root', help='진단 보고서 저장 상위 폴더')
    diagnose.add_argument('--reuse', action='store_true', help='입력이 같은 기존 진단 보고서 다시 사용')
    diagnose.add_argument('--no-view', action='store_true', help='보고서 저장 후 브라우저 열기 생략')
    diagnose.set_defaults(func=cmd_diagnose)

    rollback = sub.add_parser('rollback-auto', help='완료 결과의 자동 보정 전 상태를 새 결과로 원복')
    rollback.add_argument('--folder', required=True, help='원복할 자동 보정 결과의 실제 폴더')
    rollback.add_argument('--worksdir', help='현재 선택 작업본의 상위 폴더')
    rollback.add_argument('--pick', help='현재 선택한 작업본')
    rollback.add_argument('--no-view', action='store_true', help='원복 검증 후 SKP 열기 생략')
    _fast_view_switch(rollback)
    from .site3d import actual
    actual.options(model)
    apply_actual = sub.add_parser('apply-actual', help='저장 모델의 추정치를 등록자료로 보완한 별도 사본 생성')
    apply_actual.add_argument('--folder', required=True)
    apply_actual.add_argument('--no-view', action='store_true')
    evidence = apply_actual.add_mutually_exclusive_group()
    evidence.add_argument('--outlines', help='EPSG:5186 원본 건물 및 주소 Feature JSON 폴더')
    evidence.add_argument('--query-outlines', action='store_true', help='기존 현장의 2D 건물 및 주소만 다시 조회')
    actual.options(apply_actual)
    _fast_view_switch(apply_actual)
    apply_actual.set_defaults(func=cmd_apply_actual)
    for command in (model, building_glb, direct, rollback, apply_actual, replay_scene):
        outputs = command.add_mutually_exclusive_group()
        outputs.add_argument('--rhino', action='store_true', help='SKP 옆에 Rhino (.3dm) 파일도 저장')
        outputs.add_argument('--rhino-only', action='store_true', help='SketchUp 없이 Rhino (.3dm) 직접 생성')
    rollback.set_defaults(func=cmd_rollback_auto)

    field = sub.add_parser('field-report', help='저장된 전국 표본 검증결과.json의 오프라인 보고서 생성')
    field.add_argument('--input', required=True, help='검증결과.json 파일이나 파일이 들어 있는 폴더')
    field.add_argument('--output-root', help='전국 표본 보고서 저장 상위 폴더')
    field.add_argument('--reuse', action='store_true', help='입력이 같은 기존 HTML 열기')
    field.add_argument('--no-view', action='store_true', help='브라우저 열기 생략')
    field.set_defaults(func=cmd_field_report)

    p6 = sub.add_parser('gui', help='창 하나로 처리하는 데스크탑 화면')
    p6.set_defaults(func=lambda a: __import__('jijeokdo.app', fromlist=['app']).main())

    p3 = sub.add_parser('doctor', help='환경 점검')
    p3.add_argument('--data', help='shapefile 폴더도 함께 확인')
    p3.add_argument('--source', choices=['vworld', 'shp'], default='vworld')
    p3.set_defaults(func=cmd_doctor)

    a = ap.parse_args(argv)
    if not a.confirm_data_rights and not getattr(a,'estimate_cost',False) and any(
            getattr(a,x,False) for x in ('shot3d','aerial','vworld_buildings')):
        ap.error('영상·3D 저장 및 가공 권한이 있을 때만 명령 이름 앞에 --confirm-data-rights 를 지정하세요.')
    preferences.start()
    try:
        rc = a.func(a)
    except ValueError as exc:
        raise SystemExit(preferences.safe_message(exc)) from None
    if isinstance(rc, int) and rc:
        sys.exit(rc)


if __name__ == '__main__':
    main()

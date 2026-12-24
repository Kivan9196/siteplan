# -*- coding: utf-8 -*-
"""DXF 작도 · DWG 변환."""
import os, json, math, subprocess, shutil, tempfile
import ezdxf
from ezdxf.addons import Importer
from ezdxf.xclip import XClip
from ezdxf.lldxf import const
from ezdxf.path import make_path
from ezdxf.enums import TextEntityAlignment
from shapely.geometry import Polygon, Point
from . import cad_versions
from .core import S, FACIL_NAME, ZONE_NAME, zone_label

META_LAYER = '_JIJEOK_META'


def is_meta_layer(name):
    """메타 레이어인가. 새 작업본은 META_LAYER, 0.7.3 까지 만든 작업본은 옛 이름이라 '_…_META' 꼴이면 모두 본다."""
    n = (name or '').upper()
    return n.startswith('_') and n.endswith('_META')


def new_doc(cfg):
    doc = ezdxf.new(cad_versions.dxf_version())
    doc.header['$INSUNITS'] = 4
    for name, font in cfg['styles'].items():
        if name not in doc.styles:
            doc.styles.add(name, font=font)
    for name, c in cfg['layers'].items():
        if name not in doc.layers:
            doc.layers.add(name, color=c)
    apply_linetypes(doc, cfg)
    return doc


# 예시 지적도가 쓰는 선종류. 도곽 DXF에 없으면 이 정의로 만든다.
LT_PATTERN = {
    'CENTER1': (
        'Center (.5x) ___ _ ___ _ ___ _ ___ _ ___ _ ___',
        [1.0, 0.625, -0.125, 0.125, -0.125]),
}


def apply_linetypes(doc, cfg):
    """설정에 적힌 선종류를 레이어에 건다. 없으면 만들어서 건다."""
    for key, lt in (cfg.get('linetypes') or {}).items():
        lay = cfg['layer_names'].get(key, key)
        if lay not in doc.layers:
            continue
        if lt not in doc.linetypes and lt in LT_PATTERN:
            desc, pat = LT_PATTERN[lt]
            doc.linetypes.add(lt, pattern=pat, description=desc)
        if lt in doc.linetypes:
            doc.layers.get(lay).dxf.linetype = lt


def put_meta(doc, meta):
    if META_LAYER not in doc.layers:
        doc.layers.add(META_LAYER, color=8)
    doc.layers.get(META_LAYER).off()
    doc.modelspace().add_text(json.dumps(meta, ensure_ascii=False),
                              dxfattribs={'layer': META_LAYER, 'height': 1, 'insert': (0, 0)})


def get_meta(doc):
    for t in doc.modelspace().query('TEXT'):
        if not is_meta_layer(t.dxf.layer):
            continue
        try:
            m = json.loads(t.dxf.text)
            if isinstance(m, dict) and 'org' in m:
                return m
        except Exception:
            pass
    return {}


_FONTS = {}


def _font_file(target, style):
    """글자 스타일의 TTF 파일 이름. 모르면 맑은 고딕."""
    try:
        doc = target.doc
        if style in doc.styles:
            f = doc.styles.get(style).dxf.font
            if f and f.lower().endswith(('.ttf', '.ttc')):
                return f
    except Exception:
        pass
    return 'malgun.ttf'


def text_width(target, text, height, style):
    """글자 폭(도면 단위). 글꼴 파일의 글자 폭으로 잰다."""
    key = _font_file(target, style)
    try:
        if key not in _FONTS:
            from ezdxf.fonts import fonts
            _FONTS[key] = fonts.make_font(key, 1.0)
        return _FONTS[key].text_width(text) * height
    except Exception:
        return 0.9 * height * len(text)          # 글꼴을 못 읽으면 한글 폭으로 어림


def _fix_insert(t, target, text, x, y, height, style, dx_frac, rotation):
    """정렬 글자의 첫째 점(insert)을 실제 글자 시작점으로 넣는다.

    가운데·오른쪽 정렬 TEXT 는 기준점(align_point)과 별도로 insert 에 '왼쪽 아래 시작점'을 담는다.
    AutoCAD 는 열 때 다시 계산하지만 GstarCAD 2020 은 insert 를 그대로 써서 그린다(2026-10-29 확인 —
    insert = 기준점으로 넣었더니 글자가 기준점에서 시작해 오른쪽으로 밀렸다). 그래서 폭을 재서 넣는다.
    dx_frac: 기준점이 글자 폭의 어디인가(가운데 0.5, 왼쪽 0). 세로는 가운데(높이 절반 아래가 시작선).
    """
    import math
    w = text_width(target, text, height, style)
    ox, oy = -dx_frac * w, -0.5 * height
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    t.dxf.insert = (x + ox * c - oy * s, y + ox * s + oy * c, 0)


def add_label(target, text, x, y, height, layer, style, color=None, rotation=0.0):
    """글자를 그 점을 **중심**으로 놓는다.

    add_text 의 기본 기준점은 왼쪽 아래라, 필지 중앙에 넣어도 글자가 오른쪽 위로
    치우친다. 지번·지역지구·도로폭 모두 '그 자리에 대고 읽는' 글자라 가운데가 맞다.
    """
    at = {'layer': layer, 'style': style, 'height': height}
    if color is not None:
        at['color'] = color
    if rotation:
        at['rotation'] = rotation
    t = target.add_text(text, dxfattribs=at)
    t.set_placement((x, y), align=TextEntityAlignment.MIDDLE_CENTER)
    _fix_insert(t, target, text, x, y, height, style, 0.5, rotation)
    return t


def add_title(target, text, cx, y_top, height, width, layer, style, color=None):
    """폭 안에서 줄을 바꾸는 가운데 정렬 제목(MTEXT, 위 가운데 기준). 쓴 높이를 돌려준다.
    문장이 길어져도 width 를 넘지 않는다(사진·도곽 범위 침범 방지)."""
    import math
    at = {'layer': layer, 'style': style, 'char_height': height, 'width': width,
          'attachment_point': 2, 'insert': (cx, y_top, 0)}
    if color is not None:
        at['color'] = color
    target.add_mtext(text, dxfattribs=at)
    lines = sum(max(1, math.ceil(text_width(target, ln, height, style) / width)) for ln in text.split('\\P'))
    return lines * height * 1.67


def rings(g):
    if g.is_empty:
        return []
    if g.geom_type == 'MultiPolygon':            # 여러 대지
        return [r for p in g.geoms for r in rings(p)]
    return [list(g.exterior.coords)] + [list(i.coords) for i in g.interiors]


def draw_poly(target, g, layer, width=None):
    at = {'layer': layer}
    if width:
        at['const_width'] = width
    for r in rings(g):
        target.add_lwpolyline(r, close=True, dxfattribs=at)


def add_hatch(target, shapes, layer, color):
    h = target.add_hatch(dxfattribs={'layer': layer, 'color': color})
    for s in shapes:
        h.paths.add_polyline_path(list(s.exterior.coords), is_closed=True,
                                  flags=const.BOUNDARY_PATH_EXTERNAL)
        for i in s.interiors:
            h.paths.add_polyline_path(list(i.coords), is_closed=True,
                                      flags=const.BOUNDARY_PATH_DEFAULT)
    h.set_solid_fill(color=color)
    h.dxf.hatch_style = const.HATCH_STYLE_NESTED
    return h


def site_entities(doc, layer='site', kinds=('LWPOLYLINE',), depth=3):
    """site 레이어의 엔티티. 모형공간에 바로 있는 것 + **블록(INSERT) 안에 든 것**.

    다른 도면에서 경계를 복사해 블록으로 붙여넣으면(GstarCAD 의 '블록으로 붙여넣기') 폴리라인이
    INSERT 안에 들어간다. 그것도 읽는다(2026-10-06 시험 구역 작업본에서 '경계 없음'으로 나왔다).
    INSERT 의 위치·배율·회전을 적용한 사본을 돌려준다.
    """
    out = []

    def walk(ents, d):
        for e in ents:
            t = e.dxftype()
            if t in kinds and e.dxf.layer == layer:
                out.append(e)
            elif t == 'INSERT' and d > 0:
                try:
                    walk(list(e.virtual_entities()), d - 1)
                except Exception:
                    pass
    walk(doc.modelspace(), depth)
    return out


def _boundary_polygon(e):
    """미완성/자기교차 경계를 자동 보정해 다른 대지로 만들지 않는다."""
    label = f"'{e.dxf.layer}' 레이어 경계 (핸들 {e.dxf.get('handle') or '블록 내부'})"
    if not e.closed:
        raise ValueError(f'{label}가 닫혀 있지 않습니다. CAD에서 폴리라인을 닫고 저장하십시오.')
    pts = [(v.x, v.y) for v in make_path(e).flattening(distance=20)]
    if len(pts) < 3:
        raise ValueError(f'{label}에 유효한 꼭짓점이 부족합니다.')
    g = Polygon(pts)
    if g.is_empty or not g.is_valid or g.area <= 0:
        raise ValueError(f'{label}가 유효하지 않습니다. 자기교차·겹친 선을 확인하십시오.')
    return g


def read_sites(doc, layer='site', min_m2=10.0):
    """site 레이어의 경계를 **모두** 읽는다. [(이름, Polygon, 호 개수)] — 이름 순.

    호까지 전개해 읽고, 사용자가 그린 것을 고치지 않는다. 다만 다음은 대지로 치지 않는다:
    min_m2 보다 작은 것, 같은 선을 두 번 그린 것, 다른 경계 안에 통째로 들어 있는 것.
    이름은 경계 안에 site 레이어로 적은 글자(예: A-1). 없으면 서쪽부터 A-1, A-2 …
    """
    out = []
    for e in site_entities(doc, layer):
        g = _boundary_polygon(e)
        if g.area < min_m2 * 1e6:
            continue
        nb = sum(1 for p in e.get_points() if abs(p[4]) > 1e-9)
        out.append([g, nb])
    out.sort(key=lambda x: -x[0].area)
    keep = []
    for g, nb in out:                            # 큰 것부터: 중복·안에 든 것은 버린다
        if any(k[0].buffer(1000).contains(g) for k in keep):
            continue
        keep.append([g, nb])
    texts = []
    for t in site_entities(doc, layer, kinds=('TEXT', 'MTEXT')):
        s = (t.dxf.text if t.dxftype() == 'TEXT' else t.plain_text()).strip()
        if s:
            texts.append((s, Point(t.dxf.insert.x, t.dxf.insert.y)))
    keep.sort(key=lambda k: (k[0].centroid.x, -k[0].centroid.y))
    named = []
    for i, (g, nb) in enumerate(keep, 1):
        nm = next((s for s, p in texts if g.contains(p)), None)
        named.append((nm or f'A-{i}', g, nb))
    if any(nm != f'A-{i}' for i, (nm, g, nb) in enumerate(named, 1)):
        named.sort(key=lambda x: x[0])           # 사용자가 이름을 적었으면 이름 순
    return named


def read_keep(doc, layer='남길도로'):
    """남길도로·남길지적 레이어에 그린 구역(합친 것). 없으면 None.

    대지경계 안에 포함됐지만 도곽에 남겨야 하는 도로를 사용자가 표시한다. 닫힌 폴리라인.
    블록으로 붙여넣은 것도 읽는다.
    """
    from shapely.ops import unary_union
    gs = []
    for e in site_entities(doc, layer):
        gs.append(_boundary_polygon(e))
    return unary_union(gs) if gs else None


def read_site(doc, layer='site'):
    """대지 전체(여러 개면 합친 것)와 호 개수. 한 개면 예전과 같은 Polygon."""
    sites = read_sites(doc, layer)
    if not sites:
        return None, 0
    if len(sites) == 1:
        return sites[0][1], sites[0][2]
    from shapely.ops import unary_union
    return unary_union([g for _, g, _ in sites]), sum(nb for *_, nb in sites)


def draw_map(target, data, site, xr, cfg, cut, keep_road=None, keep_parcel=None, hatches=True,
             zones=None):
    """지적선·지번·도로·시설·지역지구를 그린다. cut=True면 대지 내부를 정리한다.

    대지 안이라도 남길 구역은 지우지 않는다. 남기는 것은 레이어마다 다르다.
    keep_road(남길도로 레이어 구역)   — 도로 외곽선과 도로 해치만 남긴다.
    keep_parcel(남길지적 레이어 구역) — 지적선과 지번만 남긴다.
    그 밖의 것(지하철·하천 해치 등)은 대지 안이면 언제나 지운다.

    hatches=False: 해치(도로 252·지하철·하천)를 칠하지 않는다 — 항공사진 위에 얹는 지도.
    zones: 지역지구를 그리나(기본 = cut 이 아닐 때).
    """
    from shapely.ops import unary_union
    st = {'필지': 0, '삭제': 0, '절단': 0, '도로덩어리': 0, '구멍': 0, '계획시설': 0,
          '겹침시설': 0, '지역지구': 0}
    doc = target.doc
    L = cfg['layer_names']
    has_keep = keep_parcel is not None and not keep_parcel.is_empty
    keep = keep_parcel
    clear = site.difference(keep) if (cut and has_keep) else site      # 지적선·지번을 지우는 곳
    has_kr = keep_road is not None and not keep_road.is_empty
    clear_road = site.difference(keep_road) if (cut and has_kr) else site   # 도로·해치를 지우는 곳
    for r, g in data['parcels']:
        p = g.representative_point()
        if cut:
            # 남길 구역에 걸친 필지는 통째로 지우지 않고 남길 부분을 남긴다
            if clear.contains(p) and not (has_keep and g.intersects(keep)):
                st['삭제'] += 1
                continue
            if g.intersects(clear):
                g = g.difference(clear)
                st['절단'] += 1
                if g.is_empty:
                    continue
        for q in ([g] if g.geom_type == 'Polygon' else list(g.geoms)):
            if q.area < 5e5:
                continue
            draw_poly(target, q, L['parcel'])
            st['필지'] += 1
        if r.get('JIBUN') and not (cut and clear.contains(p)):
            add_label(target, r['JIBUN'], p.x, p.y, cfg['text']['jibun_h'],
                      L['jibun'], cfg['text']['style'])
    pu = data['paved_u'].difference(clear_road) if cut else data['paved_u']
    parts = [s for s in ([pu] if pu.geom_type == 'Polygon' else list(pu.geoms)) if s.area >= 1e6]
    for s in parts:
        draw_poly(target, s, L['road'])
        st['도로덩어리'] += 1
        st['구멍'] += len(s.interiors)
    if parts and hatches:
        add_hatch(target, parts, L['road_hatch'], cfg['colors']['road_hatch'])
    if cfg.get('draw_planned'):
        for (code, nm), g in data['planned']:
            q = g.difference(site) if cut else g
            if q.is_empty:
                continue
            lay = f"계획시설_{nm}_{code}"
            _ensure_layer(doc, lay, 30)
            for shp in ([q] if q.geom_type == 'Polygon' else list(q.geoms)):
                if shp.area < 1e6:
                    continue
                draw_poly(target, shp, lay)
                st['계획시설'] += 1
    # 건물 블록과 겹칠 수 있는 시설: 그룹마다 레이어와 해치를 따로 만든다
    color_of = {spec['name']: spec.get('color', 141) for spec in (cfg.get('overlap') or [])}
    color_of.setdefault((cfg.get('thin_rail') or {}).get('name', '지하철·철도(추정)'), 141)
    by_group = {}
    for name, (code, nm), g in data.get('overlap', []):
        q = g.difference(site) if cut else g
        if q.is_empty:
            continue
        for shp in ([q] if q.geom_type == 'Polygon' else list(q.geoms)):
            if shp.area >= 1e6:
                by_group.setdefault(name, []).append(shp)
    for name, shapes in by_group.items():
        col = color_of.get(name, 141)
        _ensure_layer(doc, name, col)
        merged = unary_union(shapes)
        parts2 = [x for x in ([merged] if merged.geom_type == 'Polygon' else list(merged.geoms))
                  if x.area >= 1e6]
        for shp in parts2:
            draw_poly(target, shp, name)
        if parts2 and hatches:
            add_hatch(target, parts2, name, col)     # 도로 해치와 별개
        st['겹침시설'] += len(parts2)
    # 하천·호수·바다: 파란 해치 하나. 레이어째 지울 수 있게 따로 둔다. 선은 지적선이 이미 있다.
    wc = cfg.get('water') or {}
    if hatches and wc.get('draw', True) and data.get('water'):
        ws = []
        for g in data['water']:
            q = g.difference(site) if cut else g
            for shp in ([q] if q.geom_type == 'Polygon' else list(getattr(q, 'geoms', []))):
                if shp.geom_type == 'Polygon' and shp.area >= 1e6:
                    ws.append(shp)
        if ws:
            lay = wc.get('layer', '하천·바다')
            _ensure_layer(doc, lay, wc.get('color', 150))
            add_hatch(target, ws, lay, wc.get('color', 150))
            st['물'] = len(ws)
    draw_poly(target, site, L['site'], width=cfg['widths'].get('site'))
    if xr is not None:
        draw_poly(target, xr, L['xr'])
    if (not cut) if zones is None else zones:
        for r, g in data['zones']:
            draw_poly(target, g, L['zone'])
            p = g.representative_point()
            add_label(target, zone_label(r), p.x, p.y, cfg['text']['zone_h'],
                      L['zone_text'], cfg['text']['style'], color=cfg['layers'].get(L['zone_text'], 4))
            st['지역지구'] += 1
    return st


def _ensure_layer(doc, name, color):
    d = doc if hasattr(doc, 'layers') else None
    if d is None:
        return
    if name not in d.layers:
        d.layers.add(name, color=color)


def set_view(doc):
    """도면 범위와 초기 뷰. 빠뜨리면 CAD가 엉뚱한 배율로 연다."""
    ax, ay = [], []
    for e in doc.modelspace():
        try:
            if e.dxftype() == 'LWPOLYLINE':
                for x, y, *_ in e.get_points():
                    ax.append(x); ay.append(y)
            elif e.dxftype()=='OLE2FRAME':
                b=e.bbox()
                ax.extend((b.extmin.x,b.extmax.x))
                ay.extend((b.extmin.y,b.extmax.y))
            elif e.dxftype() in ('TEXT', 'INSERT'):
                ax.append(e.dxf.insert.x); ay.append(e.dxf.insert.y)
        except Exception:
            pass
    if not ax:
        return
    x0, y0, x1, y1 = min(ax), min(ay), max(ax), max(ay)
    doc.header['$EXTMIN'] = (x0, y0, 0)
    doc.header['$EXTMAX'] = (x1, y1, 0)
    doc.header['$LIMMIN'] = (x0, y0)
    doc.header['$LIMMAX'] = (x1, y1)
    doc.set_modelspace_vport(height=(y1 - y0) * 1.1, center=((x0 + x1) / 2, (y0 + y1) / 2))


def import_sheet_blocks(src_path, doc, names):
    src = ezdxf.readfile(src_path)
    imp = Importer(src, doc)
    imp.import_tables()
    # 블록 이름은 대소문자를 가리지 않는다. 설정의 'logo' 를 원본의 'LOGO' 그대로 가져와야
    # 참조 블록과 중복되지 않도록 한다.
    have = [src.blocks.get(n).name for n in names if n in src.blocks]
    imp.import_blocks(have)
    imp.finalize()
    # 문자 스타일의 원본 글꼴을 유지하기 위해 XDATA도 옮긴다.
    for st in src.styles:
        name = st.dxf.name
        if name not in doc.styles or not st.xdata:
            continue
        for appid in list(st.xdata.data.keys()):
            if appid not in doc.appids:
                doc.appids.new(appid)
            tags = [(t.code, t.value) for t in st.get_xdata(appid)]
            doc.styles.get(name).set_xdata(appid, tags)
    return have


def sheet_size(cfg, scale):
    """도곽 한 장의 도면상 크기(가로, 세로)."""
    sh = cfg['sheet']
    return sh['w_mm'] * float(scale), sh['h_mm'] * float(scale)


def place_sheet(doc, cfg, target, scale, rot, at_xy, attribs, wlabels, base,
                map_block='JIJEOK_MAP', center=None):
    """도곽 한 장을 at_xy(왼쪽 아래)에 놓고, 지도 블록을 target 중심이 프레임 가운데 오도록
    회전해 앉힌 뒤 XCLIP 한다. 블록 하나를 여러 도곽이 같이 쓴다(base = 블록 기준점).

    여러 대지일 때 전체 도곽과 개별 도곽이 같은 지도 블록을 다른 위치·회전으로 쓴다

    """
    msp = doc.modelspace()
    sh = cfg['sheet']
    SHEET = float(scale)
    # 프레임 가운데에 놓을 점. 주면 그것(외곽 상자 중심 — core.view_center), 없으면 무게중심.
    cx, cy = center if center else (target.centroid.x, target.centroid.y)
    sx, sy = at_xy
    from .templates import attributes
    k=SHEET*sh.get('layout_factor',1)
    si = msp.add_blockref(sh['block'], (sx, sy),dxfattribs={'xscale':k,'yscale':k,'zscale':k})
    si.add_auto_attribs(attributes(sh,attribs))
    f = sh['frame_mm']
    fr = (sx + f[0] * SHEET, sy + f[1] * SHEET, sx + f[2] * SHEET, sy + f[3] * SHEET)
    fcx, fcy = (fr[0] + fr[2]) / 2, (fr[1] + fr[3]) / 2
    # 블록 기준점이 base 이므로, target 중심이 프레임 가운데 오는 삽입점을 구한다
    c_, s_ = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    ox, oy = cx - base[0], cy - base[1]
    ins = (fcx - (ox * c_ - oy * s_), fcy - (ox * s_ + oy * c_))
    mi = msp.add_blockref(map_block, ins, dxfattribs={'rotation': rot,
                                                      'layer': cfg['layer_names']['sheet_aux']})
    XClip(mi).set_wcs_clipping_path([(fr[0], fr[1]), (fr[2], fr[3])])
    if sh.get('north_block'):
        ns = sh['north_scale'] * SHEET / 1000.0
        msp.add_blockref(sh['north_block'],
                         (fr[0] + sh['north_at'][0] * SHEET, fr[3] - sh['north_at'][1] * SHEET),
                         dxfattribs={'rotation': rot, 'xscale': ns, 'yscale': ns, 'zscale': ns})
    cs, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    for txt, px, py, ang in wlabels:            # 도로폭 라벨은 블록 밖에 놓는다
        dx, dy = px - cx, py - cy
        lx, ly = fcx + dx * cs - dy * sn, fcy + dx * sn + dy * cs
        if not (fr[0] < lx < fr[2] and fr[1] < ly < fr[3]):
            continue                            # 도곽 밖에 떨어지는 글자는 넣지 않는다
        # A3 1/500(기하 1/250) 기준 높이를 도곽 축척에 비례시킨다
        add_label(msp, txt, fcx + dx * cs - dy * sn, fcy + dx * sn + dy * cs,
                  cfg['text']['road_h'] * SHEET / cfg['text'].get('road_h_at', 250),
                  cfg['layer_names']['road_label'], cfg['text']['style'],
                  color=6, rotation=ang + rot)
    return fr, SHEET


def draw_widen(target, geom, cfg, hatch=True):
    """도로확폭 구역을 도로처럼 그린다 — 선(도로확폭 레이어) + 도로와 같은 252 해치. 대지경계는 건드리지 않는다."""
    L = cfg['layer_names']
    lay = L.get('widen', '도로확폭')
    parts = [geom] if geom.geom_type == 'Polygon' else [g for g in getattr(geom, 'geoms', []) if g.geom_type == 'Polygon']
    for g in parts:
        draw_poly(target, g, lay)
    if hatch and parts:
        add_hatch(target, parts, lay, cfg['colors']['road_hatch'])
    return len(parts)


def draw_centerlines(target, lines, cfg):
    """도로 중앙선(도로중심선 레이어, 일점쇄선)."""
    lay = cfg['layer_names'].get('centerline', '도로중심선')
    doc = getattr(target, 'doc', None)
    if doc is not None and lay not in doc.layers:      # 예전 설정 파일이면 레이어가 없다
        doc.layers.add(lay, color=1)
        if 'CENTER1' not in doc.linetypes:
            desc, pat = LT_PATTERN['CENTER1']
            doc.linetypes.add('CENTER1', pattern=pat, description=desc)
        doc.layers.get(lay).dxf.linetype = 'CENTER1'
    for ln in lines:
        target.add_lwpolyline(list(ln.coords), dxfattribs={'layer': lay})
    return len(lines)


def frame_rect(cfg, at_xy, scale):
    """도곽 한 장의 프레임(도면 좌표). place_sheet 와 같은 계산."""
    f = cfg['sheet']['frame_mm']
    s = float(scale)
    return (at_xy[0] + f[0] * s, at_xy[1] + f[1] * s, at_xy[0] + f[2] * s, at_xy[1] + f[3] * s)


def to_paper(x, y, center, rot, fr):
    """땅(작업본 mm) → 도곽 위 자리. place_sheet 가 지도 블록을 놓는 것과 같다."""
    fcx, fcy = (fr[0] + fr[2]) / 2, (fr[1] + fr[3]) / 2
    c_, s_ = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    dx, dy = x - center[0], y - center[1]
    return fcx + dx * c_ - dy * s_, fcy + dx * s_ + dy * c_


def add_spot_heights(target, pts, height, layer, style, color=None, fmt='x{:.2f}'):
    """표고 점을 'x12.05' 처럼 적는다. x 가 그 점 위에 오게 글자를 왼쪽 가운데 기준으로 놓는다.
    pts: [(x, y, z)] (target 좌표)"""
    n = 0
    for x, y, z in pts:
        at = {'layer': layer, 'style': style, 'height': height}
        if color is not None:
            at['color'] = color
        t = target.add_text(fmt.format(z), dxfattribs=at)
        # 'x' 한 글자의 가운데가 그 점에 오게 — x 폭의 절반만큼 왼쪽에서 시작
        half_x = text_width(target, 'x', height, style) / 2 or 0.3 * height
        t.set_placement((x - half_x, y), align=TextEntityAlignment.MIDDLE_LEFT)
        _fix_insert(t, target, fmt.format(z), x - half_x, y, height, style, 0.0, 0.0)
        n += 1
    return n


def place_blank_sheet(doc, cfg, scale, at_xy, attribs):
    """지도 없는 도곽 한 장(3D 조감처럼 그림만 넣는 장). 프레임을 돌려준다."""
    SHEET = float(scale)
    from .templates import attributes
    k=SHEET*cfg['sheet'].get('layout_factor',1)
    si = doc.modelspace().add_blockref(cfg['sheet']['block'], at_xy,dxfattribs={'xscale':k,'yscale':k,'zscale':k})
    si.add_auto_attribs(attributes(cfg['sheet'],attribs))
    return frame_rect(cfg, at_xy, scale)


def image_grid(doc, fr, items, SHEET, layer, text_layer, style, cols=2, *, link=True):
    """프레임 안에 그림을 격자로 놓는다. items: [(그림 파일, 제목)]. 그림 비율은 지킨다."""
    from . import aerial
    from PIL import Image
    n = len(items)
    if not n:
        return
    cols = min(cols, n)
    rows = (n + cols - 1) // cols
    W, H = fr[2] - fr[0], fr[3] - fr[1]
    m = 8 * SHEET                                # 종이에서 8 mm 여백
    cap = 7 * SHEET                              # 제목 줄
    cw, ch = (W - m * (cols + 1)) / cols, (H - m * (rows + 1)) / rows - cap
    boxes = []
    for i, (path, title) in enumerate(items):
        r, c = divmod(i, cols)
        iw, ih = Image.open(path).size
        k = min(cw / iw, ch / ih)
        w, h = iw * k, ih * k
        cx = fr[0] + m + c * (cw + m) + cw / 2
        top = fr[3] - m - r * (ch + cap + m)
        box_ = (cx - w / 2, top - cap - h, cx + w / 2, top - cap)
        if link:
            aerial.place_image(doc, path, box_, layer)
        boxes.append((path, box_))
        add_label(doc.modelspace(), title, cx, top - cap / 2, 3.5 * SHEET, text_layer, style)
    return boxes


def add_site_names(doc, cfg, sites, target, rot, fr, SHEET, center=None):
    """대지가 여럿이면 도곽 안 각 대지 가운데에 이름을 적는다(프레임 안에 드는 것만)."""
    if len(sites) < 2:
        return
    fcx, fcy = (fr[0] + fr[2]) / 2, (fr[1] + fr[3]) / 2
    c_, s_ = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    h = cfg['text'].get('site_name_h', 4.0) * SHEET          # 종이에서 4 mm
    for name, g, _ in sites:
        p = g.representative_point()
        tx, ty = center if center else (target.centroid.x, target.centroid.y)
        dx, dy = p.x - tx, p.y - ty
        x, y = fcx + dx * c_ - dy * s_, fcy + dx * s_ + dy * c_
        if fr[0] < x < fr[2] and fr[1] < y < fr[3]:
            add_label(doc.modelspace(), name, x, y, h, cfg['layer_names']['sheet_aux'],
                      '돋음' if '돋음' in doc.styles else cfg['text']['style'])


def add_summary(doc, cfg, at_xy, scale, lines):
    """도곽 바깥 오른쪽에 항목명과 값을 별도 TEXT로 정렬한다."""
    from .summary import sections, wrap
    msp = doc.modelspace()
    layer = cfg['layer_names']['sheet_aux']
    style = '돋음' if '돋음' in doc.styles else cfg['text']['style']
    h = cfg['text']['summary_h']
    gap = max(cfg['text']['summary_gap'], h * 1.7)
    width = 232
    groups, notes = sections(lines)
    measure = lambda s: max(text_width(msp, s, h, style), h * len(s)) * 1.04
    column = max([47] + [measure(k) + 5 for _, rows in groups for k, _ in rows])
    column = min(column, width * 0.45)
    items = []
    y = 0.0
    for title, rows in groups:
        if not rows:
            continue
        if items:
            y += gap * 1.05
        items.append((0, y, title, 1.22, 4))
        y += gap * 1.5
        for key, value in rows:
            keys = list(wrap(key, column - 4, measure))
            values = list(wrap(value, width - column, measure))
            for i, k in enumerate(keys):
                items.append((0, y + i * gap, k, 1, 140))
            for i, v in enumerate(values):
                items.append((column, y + i * gap, v, 1, 7))
            y += max(len(keys), len(values)) * gap
    y += gap * 0.65
    for note in notes:
        for part in wrap(note, width, measure):
            items.append((0, y, part, 0.88, 8))
            y += gap
    ax, ay = cfg['sheet']['summary_at']
    # 간격과 글자 크기를 유지한다. 예외적으로 긴 개요는 오른쪽으로 이어 쓴다.
    limit = cfg['sheet']['h_mm'] - 36
    top = min(limit + 18, max(ay, y + 12))
    sx, sy = at_xy
    start = col = 0
    for x, dy, text, factor, color in items:
        if dy - start > limit:
            col += 1
            start = dy
        insert = (sx + (ax + x + col * (width + 18)) * scale, sy + (top - dy + start) * scale)
        msp.add_text(text, height=h * factor * scale, dxfattribs={
            'layer': layer, 'style': style, 'color': color, 'insert': insert})


def _oda():
    return cad_versions.oda()


def _dwg_header(path):
    with open(path, 'rb') as f:
        return f.read(6).decode('ascii', 'replace')


def _convert(source_path, out_dir, target, version):
    """빈 임시 폴더에서 변환하고 이번 실행의 성공한 파일만 반영한다."""
    exe = _oda()
    if not exe:
        return None
    if version is None:
        version = cad_versions.target()
        if target == 'DXF':
            # Reading an existing workbook must not strip a newer file's features.
            code = _dwg_header(source_path)
            original = next((k for k,v in cad_versions.FORMATS.items() if v == code), '')
            version = max(version, original)
    if version not in cad_versions.FORMATS:
        raise ValueError('지원하는 도면 형식은 2010, 2013, 2018입니다.')
    os.makedirs(out_dir, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(source_path))
    with tempfile.TemporaryDirectory(prefix='_jijeokdo_convert_', dir=out_dir) as temp:
        src, dest = os.path.join(temp, 'in'), os.path.join(temp, 'out')
        os.makedirs(src)
        os.makedirs(dest)
        shutil.copy2(source_path, src)
        from .preferences import public_env
        try:
            subprocess.run([exe, src, dest, version, target, '0', '1', '*' + ext.upper()],
                           check=True, timeout=900, env=public_env())
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f'{target} 변환에 실패했습니다. 이전 변환본은 사용하지 않습니다.') from exc
        converted = os.path.join(dest, stem + '.' + target.lower())
        if not os.path.isfile(converted) or os.path.getsize(converted) == 0:
            raise RuntimeError(f'{target} 변환 결과가 생성되지 않았습니다. 이전 변환본은 사용하지 않습니다.')
        try:
            actual = (_dwg_header(converted) if target == 'DWG' else
                      ezdxf.filemanagement.dxf_file_info(converted).version)
        except (OSError, ValueError, ezdxf.DXFError) as exc:
            raise RuntimeError(f'{target} 변환 결과의 도면 버전을 읽지 못했습니다.') from exc
        if actual != cad_versions.FORMATS[version]:
            raise RuntimeError(f'{target} {version[4:]} 변환 결과의 도면 버전이 다릅니다. '
                               'ODA File Converter 버전을 확인하세요.')
        out = os.path.join(out_dir, os.path.basename(converted))
        os.replace(converted, out)
    return out


def to_dxf(dwg_path, out_dir, version=None):
    """DWG -> DXF. 사용자가 작업본을 DWG로 저장해도 읽을 수 있게 한다."""
    return _convert(dwg_path, out_dir, 'DXF', version)


def to_dwg(dxf_path, out_dir, version=None):
    """ODA File Converter로 DWG 변환. 없으면 None."""
    return _convert(dxf_path, out_dir, 'DWG', version)

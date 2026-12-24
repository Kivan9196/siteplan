# -*- coding: utf-8 -*-
"""수치지형도(국토정보플랫폼)에서 등고선과 표고점을 읽어 작업본 좌표(mm, org 기준)로 옮긴다.

- 등고선: 레이어 코드 F001 로 시작(주곡선·계곡선 등). 선의 높이(Z)가 표고다.
- 표고점: 레이어 코드 F002 로 시작. 값은 점의 Z, 없으면 옆에 적힌 숫자 글자.
- 좌표계는 파일 선언을 믿지 않고 좌표값으로 고른다(docs/04 의 규칙, 검토 중 Y 가 100 km 어긋난 적 있음).
  작업본(5186) 중심에서 가장 가까이 떨어지는 해석을 쓴다: 5186 그대로 / 5185·5187·5188(서부·동부·동해) 및 5179(통합) / Y-100 km.
"""
import glob, math, os, re

S = 1000.0
NUM = re.compile(r'^\s*[xX×]?\s*(-?\d+(?:\.\d+)?)\s*$')


def _entities_dxf(path, comparison=None):
    import ezdxf
    d = ezdxf.readfile(path)
    lines, spots, texts = [], [], []
    for e in d.modelspace():
        lay = e.dxf.layer.upper()
        t = e.dxftype()
        try:
            if lay.startswith('F001'):
                if t == 'LWPOLYLINE':
                    z = float(e.dxf.elevation)
                    pts = [(x, y) for x, y, *_ in e.get_points()]
                elif t == 'POLYLINE':
                    vs = list(e.vertices)
                    if not vs:
                        continue
                    z = float(vs[0].dxf.location.z)
                    pts = [(v.dxf.location.x, v.dxf.location.y) for v in vs]
                elif t == 'LINE':
                    z = float(e.dxf.start.z)
                    pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
                else:
                    continue
                if len(pts) >= 2 and abs(z) > 1e-9:
                    lines.append((pts, z, lay))
            elif lay.startswith('F002'):
                if t in ('POINT',):
                    p = e.dxf.location
                    if abs(p.z) > 1e-9:
                        spots.append((p.x, p.y, float(p.z)))
                elif t == 'INSERT':
                    p = e.dxf.insert
                    if abs(p.z) > 1e-9:
                        spots.append((p.x, p.y, float(p.z)))
                elif t in ('TEXT', 'MTEXT'):
                    s = e.dxf.text if t == 'TEXT' else e.plain_text()
                    m = NUM.match(s or '')
                    if m:
                        p = e.dxf.insert
                        texts.append((p.x, p.y, float(m.group(1))))
        except Exception:
            pass
    if comparison is not None:
        comparison.capture(d, lines, spots or texts)
    return lines, spots, texts


def read_dir(topo_dir, comparison=None):
    """폴더 안 수치지형도 DXF 를 모두 읽는다(원 좌표). NGI 는 ngi.py 가 DXF 로 바꿔 둔 것을 읽는다."""
    lines, spots, texts, files = [], [], [], []
    for fp in sorted(glob.glob(os.path.join(topo_dir, '**', '*.dxf'), recursive=True)):
        try:
            a, b, c = _entities_dxf(fp, comparison)
        except Exception:
            if comparison is not None:
                comparison.errors += 1
            continue
        if a or b or c:
            files.append(os.path.basename(fp))
        lines += a; spots += b; texts += c
    # 표고점에 Z 가 없고 글자만 있는 도엽: 글자를 점으로 쓴다
    if not spots and texts:
        spots = texts
    return {'lines': lines, 'spots': spots, 'files': files}


def _transformers():
    from pyproj import Transformer
    out = [('5186', None)]
    for code in (5185, 5187, 5188, 5179):
        out.append((str(code), Transformer.from_crs(code, 5186, always_xy=True)))
    return out


def pick_crs(raw, center5186):
    """원 좌표를 5186 으로 옮기는 방법을 고른다. (이름, 함수, 어긋남 m)"""
    xs = [p[0] for pts, _, _ in raw['lines'][:200] for p in pts[:1]] + [p[0] for p in raw['spots'][:200]]
    ys = [p[1] for pts, _, _ in raw['lines'][:200] for p in pts[:1]] + [p[1] for p in raw['spots'][:200]]
    if not xs:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    best = None
    for name, tr in _transformers():
        for dy, tag in ((0, ''), (100000, '+Y100km'), (-100000, '-Y100km')):
            if tr is None:
                fx = (lambda x, y, dy=dy: (x, y + dy))
            else:
                fx = (lambda x, y, tr=tr, dy=dy: tr.transform(x, y + dy))
            cx, cy = fx(mx, my)
            d = math.hypot(cx - center5186[0], cy - center5186[1])
            if best is None or d < best[2]:
                best = (name + tag, fx, d)
    return best


def load(topo_dir, org, center5186, clip_cad=None, log=print, *, comparison=None):
    """작업본 좌표(mm)로 옮긴 등고선·표고점. clip_cad(shapely) 를 주면 그 안만.
    돌려주는 것: {'contours': [(LineString, z, layer)], 'spots': [(x, y, z)], 'crs': 이름, 'files': [...]}"""
    from shapely.geometry import LineString, Point
    raw = read_dir(topo_dir, comparison)
    if not raw['lines'] and not raw['spots']:
        return None
    name, fx, d = pick_crs(raw, center5186)
    if d > 20000:
        log(f"  ! 수치지형도가 작업본에서 {d / 1000:,.1f} km 떨어져 있습니다. 다른 지역 도엽인지 확인하십시오.")

    def cad(x, y):
        X, Y = fx(x, y)
        return ((X - org[0]) * S, (Y - org[1]) * S)
    cons = []
    for pts, z, lay in raw['lines']:
        g = LineString([cad(x, y) for x, y in pts])
        if clip_cad is not None:
            if not g.intersects(clip_cad):
                continue
            g = g.intersection(clip_cad)
            if g.is_empty:
                continue
        cons.append((g, z, lay))
    spots = []
    for x, y, z in raw['spots']:
        X, Y = cad(x, y)
        if clip_cad is None or clip_cad.contains(Point(X, Y)):
            spots.append((X, Y, z))
    log(f"수치지형도: 도엽 {len(raw['files'])}개 · 좌표 {name} · 등고선 {len(cons)} · 표고점 {len(spots)}")
    return {'contours': cons, 'spots': spots, 'crs': name, 'files': raw['files']}


def contour_interval(cons):
    """등고선 간격(m). 높이 값들 사이의 가장 흔한 차이. 1:1,000 도시부는 5 m 였다(시험 구역 2025)."""
    import collections
    zs = sorted({round(z, 3) for _, z, _ in cons})
    d = collections.Counter(round(b - a, 3) for a, b in zip(zs, zs[1:]) if b - a > 1e-6)
    return d.most_common(1)[0][0] if d else 5.0


def draw_contours(target, cons, layer_main, layer_index, interval_index=None):
    """등고선을 그린다. 계곡선(간격의 5배 — 5 m 간격이면 25 m)은 따로 레이어."""
    if interval_index is None:
        interval_index = 5 * contour_interval(cons)
    n = 0
    for g, z, _ in cons:
        lay = layer_index if abs(z / interval_index - round(z / interval_index)) < 1e-6 else layer_main
        geoms = [g] if g.geom_type == 'LineString' else list(getattr(g, 'geoms', []))
        for q in geoms:
            if q.geom_type != 'LineString' or len(q.coords) < 2:
                continue
            pl = target.add_lwpolyline([(x, y) for x, y, *_ in q.coords], dxfattribs={'layer': lay})
            pl.dxf.elevation = z
            n += 1
    return n

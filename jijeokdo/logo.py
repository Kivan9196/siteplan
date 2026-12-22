# -*- coding: utf-8 -*-
"""PDF 호환 AI의 채움 도형을 로고 블록으로 변환한다.

PDF 그리기 명령 중 채움에 쓰는 것만 읽는다: q Q cm / m l c v y h re / f F f* B b / k g rg.
"""
import math, re, zlib

S = 1000.0


def _content(path):
    data = open(path, 'rb').read()
    objs = {int(m.group(1)): m.group(2) for m in re.finditer(rb'(\d+)\s+0\s+obj(.*?)endobj', data, re.S)}
    for body in objs.values():
        if re.search(rb'/Type\s*/Page[^s]', body):
            cn = int(re.search(rb'/Contents\s+(\d+)\s+0\s+R', body).group(1))
            sb = objs[cn]
            s = re.search(rb'stream\r?\n(.*?)\r?\nendstream', sb, re.S).group(1)
            raw = zlib.decompress(s) if b'FlateDecode' in sb[:sb.find(b'stream')] else s
            return raw.decode('latin-1')
    raise ValueError('로고 파일에서 페이지를 찾지 못했습니다')


def _cmyk(c, m, y, k):
    return tuple(round(255 * (1 - v) * (1 - k)) for v in (c, m, y))


def _bez(p0, p1, p2, p3, n=12):
    out = []
    for i in range(1, n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def read_shapes(path):
    """[(RGB, [고리...])] — 고리는 점 목록(PDF 좌표, 위가 +y)."""
    toks = re.findall(r'/[^\s/\[\]()<>]+|\[|\]|[-+]?\d*\.?\d+|[A-Za-z\*\']+', _content(path))
    st, gstack, rings, cur, shapes = [], [], [], None, []
    ctm, color = (1, 0, 0, 1, 0, 0), (0, 0, 0)

    def T(x, y):
        a, b, c, d, e, f = ctm
        return (a * x + c * y + e, b * x + d * y + f)
    for tk in toks:
        try:
            st.append(float(tk))
            continue
        except ValueError:
            pass
        op = tk
        if op == 'q':
            gstack.append((ctm, color))
        elif op == 'Q' and gstack:
            ctm, color = gstack.pop()
        elif op == 'cm' and len(st) >= 6:
            a, b, c, d, e, f = st[-6:]
            A, B, C, D, E, F = ctm
            ctm = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)
        elif op == 'k' and len(st) >= 4:
            color = _cmyk(*st[-4:])
        elif op == 'g' and st:
            v = round(255 * st[-1]); color = (v, v, v)
        elif op == 'rg' and len(st) >= 3:
            color = tuple(round(255 * v) for v in st[-3:])
        elif op == 'm':
            cur = [T(*st[-2:])]; rings.append(cur)
        elif op == 'l' and cur is not None:
            cur.append(T(*st[-2:]))
        elif op == 'c' and cur is not None:
            x1, y1, x2, y2, x3, y3 = st[-6:]
            cur.extend(_bez(cur[-1], T(x1, y1), T(x2, y2), T(x3, y3)))
        elif op == 'v' and cur is not None:
            x2, y2, x3, y3 = st[-4:]
            cur.extend(_bez(cur[-1], cur[-1], T(x2, y2), T(x3, y3)))
        elif op == 'y' and cur is not None:
            x1, y1, x3, y3 = st[-4:]
            p3 = T(x3, y3)
            cur.extend(_bez(cur[-1], T(x1, y1), p3, p3))
        elif op == 're':
            x, y, w, h = st[-4:]
            rings.append([T(x, y), T(x + w, y), T(x + w, y + h), T(x, y + h)])
        elif op in ('f', 'F', 'f*', 'B', 'B*', 'b', 'b*'):
            rs = [r for r in rings if len(r) >= 3]
            if rs:
                shapes.append((color, rs))
            rings, cur = [], None
        elif op in ('n', 'S', 's'):
            rings, cur = [], None
        st = []
    return shapes


def replace_block(doc, block_name, ai_path, skip_rgb=(), black_aci=7, log=print):
    """block_name 블록의 내용을 로고 파일의 도형으로 바꾼다. 원래 내용이 차지하던 상자에 비율을 지켜 가운데 맞춘다."""
    from ezdxf import bbox
    if block_name not in doc.blocks:
        return False
    blk = doc.blocks.get(block_name)
    old = bbox.extents(blk, fast=True)
    if not old.has_data:
        return False
    shapes = [(c, rs) for c, rs in read_shapes(ai_path) if tuple(c) not in {tuple(s) for s in skip_rgb}]
    if not shapes:
        return False
    xs = [p[0] for _, rs in shapes for r in rs for p in r]
    ys = [p[1] for _, rs in shapes for r in rs for p in r]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    ow, oh = old.size.x, old.size.y
    k = min(ow / w, oh / h)
    ox = old.center.x - (min(xs) + w / 2) * k
    oy = old.center.y - (min(ys) + h / 2) * k
    layer = next((e.dxf.layer for e in blk), '0')
    for e in list(blk):
        blk.delete_entity(e)
    for col, rs in shapes:
        black = all(v <= 30 for v in col)          # 검정은 흰/검정 자동(7) — 어두운 화면에서도 보이고 출력은 검정
        hh = blk.add_hatch(color=black_aci, dxfattribs={'layer': layer})
        hh.set_solid_fill(color=black_aci, rgb=None if black else tuple(col))
        for r in rs:
            hh.paths.add_polyline_path([(x * k + ox, y * k + oy) for x, y in r], is_closed=True)
    log(f"로고: 공식 로고 파일의 도형 {len(shapes)}개로 바꿈 ({block_name})")
    return True

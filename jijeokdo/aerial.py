# -*- coding: utf-8 -*-
"""브이월드 항공사진(영상 타일)을 도곽 프레임 모양 그대로 펴서 그림 파일로 만든다.

브이월드 영상 타일은 웹 메르카토르(EPSG:3857)이고 작업본은 EPSG:5186(mm, org 기준)이다.
도곽 프레임 안 화소마다 땅의 5186 좌표를 구해 3857 타일 화소를 집어 온다. 그래서 지적선과
같은 좌표에 놓이고, 도곽 회전도 미리 들어간 그림이 된다(CAD 안에서 그림을 돌리거나 자르지 않는다).

브이월드 영상의 가장 높은 단계는 19(서울 위도에서 화소 하나 약 0.24 m)다. 20 은 없다(2026-10-29 확인).
브이월드 지도 서비스의 영상은 하나(최신본)뿐이라 연도를 고르지 않는다.
"""
import io, math, os, urllib.request
from concurrent.futures import ThreadPoolExecutor

R0 = 20037508.342789244
WMTS = 'https://api.vworld.kr/req/wmts/1.0.0/{key}/Satellite/{z}/{y}/{x}.jpeg'


_CACHE = {}          # 한 번 실행하는 동안 받은 타일(같은 사진을 맞춤 뒤 다시 펼 때 다시 받지 않는다)


def _fetch(url, dom, tries=3):
    if url in _CACHE:
        return _CACHE[url]
    b = _fetch_net(url, dom, tries)
    if b is not None:
        _CACHE[url] = b
    return b


def _fetch_net(url, dom, tries=3):
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={'Referer': dom, 'User-Agent': 'jijeokdo'})
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
                if r.headers.get('Content-Type', '').startswith('image'):
                    return b
                last = b[:120]
        except Exception as e:
            last = e
    return None


def frame_image(out_path, frame, center_cad, rot, org, key, dom, res_m=0.25, zoom=19, log=print,
                quality=88, max_px=6000):
    """frame: 도곽 프레임(도면 좌표 mm) (x0,y0,x1,y1) · center_cad: 프레임 가운데에 놓인 땅(작업본 mm)
    rot: 도곽 회전(도) — 땅을 도면에 놓을 때 반시계로 rot 만큼 돌린다(place_sheet 와 같다).
    돌려주는 것: (파일, 가로 화소, 세로 화소, 받은 타일 수, 빈 타일 수)"""
    import numpy as np
    from PIL import Image
    from pyproj import Transformer
    S = 1000.0
    x0, y0, x1, y1 = frame
    W, H = x1 - x0, y1 - y0                      # mm(=땅 mm)
    step = res_m * S
    nx, ny = int(math.ceil(W / step)), int(math.ceil(H / step))
    if max(nx, ny) > max_px:                     # 너무 큰 도곽이면 화소를 키운다
        step *= max(nx, ny) / max_px
        nx, ny = int(math.ceil(W / step)), int(math.ceil(H / step))
    # 화소가 커지면 타일 단계도 낮춘다(19단계 ≈ 0.24 m). 넓은 원본에서 타일이 수만 장이 되지 않게.
    zoom = min(zoom, 19 - max(0, int(math.floor(math.log2(step / S / 0.24)))))
    fcx, fcy = (x0 + x1) / 2, (y0 + y1) / 2
    # 그림 화소 중심(도면) → 땅(작업본 mm) : 도면 = fc + R(rot)(땅 - center) 의 역
    px = x0 + (np.arange(nx) + 0.5) * step
    py = y1 - (np.arange(ny) + 0.5) * step
    PX, PY = np.meshgrid(px - fcx, py - fcy)
    c, s = math.cos(math.radians(-rot)), math.sin(math.radians(-rot))
    GX = center_cad[0] + PX * c - PY * s
    GY = center_cad[1] + PX * s + PY * c
    t = Transformer.from_crs(5186, 3857, always_xy=True)
    MX, MY = t.transform(GX / S + org[0], GY / S + org[1])
    ts = 2 * R0 / 2 ** zoom / 256
    fx, fy = (MX + R0) / ts, (R0 - MY) / ts
    tx0, tx1 = int(fx.min() // 256), int(fx.max() // 256)
    ty0, ty1 = int(fy.min() // 256), int(fy.max() // 256)
    need = [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]
    # 프레임이 기울어 있으면 외곽 상자 모서리 타일은 안 쓰인다. 쓰이는 타일만 받는다.
    used = set(zip((fx[::4, ::4] // 256).astype(int).ravel(), (fy[::4, ::4] // 256).astype(int).ravel()))
    used |= set(zip((fx[-1, :] // 256).astype(int), (fy[-1, :] // 256).astype(int)))
    used |= set(zip((fx[:, -1] // 256).astype(int), (fy[:, -1] // 256).astype(int)))
    need = [k for k in need if k in used]
    mosaic = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), np.uint8)
    miss = 0

    def one(k):
        return k, _fetch(WMTS.format(key=key, z=zoom, x=k[0], y=k[1]), dom)
    with ThreadPoolExecutor(8) as ex:
        for (tx, ty), b in ex.map(one, need):
            if b is None:
                miss += 1
                continue
            mosaic[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = \
                np.array(Image.open(io.BytesIO(b)).convert('RGB'))
    ix = np.clip((fx - tx0 * 256).astype(int), 0, mosaic.shape[1] - 1)
    iy = np.clip((fy - ty0 * 256).astype(int), 0, mosaic.shape[0] - 1)
    img = Image.fromarray(mosaic[iy, ix])
    if hasattr(out_path,'write'):
        img.save(out_path,format='PNG')
    else:
        img.save(out_path, quality=quality)
    return out_path, nx, ny, len(need), miss, step


def place_image(doc, path, frame, layer, rel=True):
    """그림을 프레임 자리에 놓는다. 경로는 DWG 와 같은 폴더의 파일 이름(rel) — 폴더째 옮겨도 열린다."""
    from PIL import Image
    w, h = Image.open(path).size
    name = os.path.basename(path) if rel else path
    idef = doc.add_image_def(filename=name, size_in_pixel=(w, h))
    x0, y0, x1, y1 = frame
    return doc.modelspace().add_image(idef, insert=(x0, y0), size_in_units=(x1 - x0, y1 - y0), rotation=0,
                                      dxfattribs={'layer': layer})


def measure_offset(path, frame, center_cad, lines, roi=None, n=1024, search_m=12.0, min_q=3.0):
    """회전 없이 frame 에 놓일 그림과 선들(작업본 mm 좌표)의 어긋남을 잰다.

    그림의 밝기 경계와 선을 그린 그림의 상관이 가장 큰 이동량을 n 화소 구역마다 찾고, 뚜렷한 구역의 중앙값을 쓴다.
    돌려주는 것: (동쪽 m, 북쪽 m, 쓴 구역 수, 전체 구역 수) — '선이 있는 자리에서 사진의 같은 것은 동·북으로 이만큼'.
    roi: 이 상자(작업본 mm)에 걸친 구역만 쓴다(대지 주변).
    """
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.open(path).convert('L')
    W, H = img.size
    x0, y0, x1, y1 = frame
    step = (x1 - x0) / W
    fcx, fcy = (x0 + x1) / 2, (y0 + y1) / 2

    def px(x, y):
        return (fcx + (x - center_cad[0]) - x0) / step, H - (fcy + (y - center_cad[1]) - y0) / step
    m = Image.new('L', (W, H), 0)
    dr = ImageDraw.Draw(m)
    for seq in lines:
        dr.line([px(x, y) for x, y in seq], fill=255, width=1)
    Lr = np.asarray(m.filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
    A = np.asarray(img, dtype=np.float32)
    gx = np.zeros_like(A); gy = np.zeros_like(A)
    gx[:, 1:-1] = A[:, 2:] - A[:, :-2]
    gy[1:-1, :] = A[2:, :] - A[:-2, :]
    G = np.asarray(Image.fromarray(np.clip(np.hypot(gx, gy), 0, 255).astype(np.uint8))
                   .filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
    R = int(search_m * 1000 / step)
    n = min(n, W, H)
    if roi is not None:
        (ax, ay), (bx, by) = px(roi[0], roi[3]), px(roi[2], roi[1])
    got, tried = [], 0
    for yy in range(0, H - n + 1, n // 2):
        for xx in range(0, W - n + 1, n // 2):
            if roi is not None and (xx + n < ax or xx > bx or yy + n < ay or yy > by):
                continue
            a = G[yy:yy + n, xx:xx + n]
            b = Lr[yy:yy + n, xx:xx + n]
            if b.sum() < 1e3:
                continue
            tried += 1
            a = a - a.mean(); b = b - b.mean()
            F = np.fft.fftshift(np.fft.irfft2(np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)), s=a.shape))
            c = n // 2
            win = F[c - R:c + R + 1, c - R:c + R + 1]
            j, i = np.unravel_index(np.argmax(win), win.shape)
            if win[j, i] / (abs(win).mean() + 1e-9) >= min_q:
                got.append(((i - R) * step / 1000, -(j - R) * step / 1000))
    if not got:
        return None
    return (float(np.median([g[0] for g in got])), float(np.median([g[1] for g in got])), len(got), tried)

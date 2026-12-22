"""지적도 및 대지 생성 앱 아이콘: 접힌 지도(필지선) + 빨간 대지 + 빨간 위치 핀. 1024 로 그려 줄인다.
python make_icon.py <출력 폴더>"""
import os, sys, math
from PIL import Image, ImageDraw, ImageFilter
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
N = 1024
RED = (230, 0, 0)
GRAY = (153, 153, 153)
DARK = (51, 51, 51)
PAPER = (250, 247, 240)
PAPER2 = (232, 228, 218)


def icon(n=N):
    k = n / 1024
    img = Image.new('RGBA', (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 둥근 사각형 배지(진회색)
    d.rounded_rectangle([int(40 * k), int(40 * k), int(984 * k), int(984 * k)], radius=int(200 * k), fill=DARK)
    # 접힌 지도: 세 면(가운데가 조금 어둡게) — 지그재그 접힘
    x0, x1 = 170, 854
    top, bot = 250, 850
    xs = [x0, x0 + (x1 - x0) / 3, x0 + 2 * (x1 - x0) / 3, x1]
    dy = 45                                       # 접힌 면의 높낮이
    tops = [top + dy, top, top + dy, top]
    bots = [bot, bot - dy, bot, bot - dy]
    panels = []
    for i in range(3):
        poly = [(xs[i], tops[i]), (xs[i + 1], tops[i + 1]), (xs[i + 1], bots[i + 1]), (xs[i], bots[i])]
        panels.append(poly)
        d.polygon([(x * k, y * k) for x, y in poly], fill=PAPER if i != 1 else PAPER2)

    # 필지선(회색): 각 면 안에 가로·세로 선
    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    lw = max(1, int(14 * k))
    for i, (a, b, c, e) in enumerate(panels):          # a 왼위 b 오위 c 오아 e 왼아
        for t in (0.33, 0.66):                         # 가로선
            p, q = lerp(a, e, t), lerp(b, c, t)
            d.line([(p[0] * k, p[1] * k), (q[0] * k, q[1] * k)], fill=GRAY, width=lw)
        p, q = lerp(a, b, 0.5), lerp(e, c, 0.5)        # 세로선
        d.line([(p[0] * k, p[1] * k), (q[0] * k, q[1] * k)], fill=GRAY, width=lw)
    # 강조한 대지(가운데 면의 가운데 칸) — 빨간 테두리
    a, b, c, e = panels[1]
    cell = [lerp(lerp(a, e, 0.33), lerp(b, c, 0.33), 0.0), lerp(lerp(a, e, 0.33), lerp(b, c, 0.33), 1.0),
            lerp(lerp(a, e, 0.66), lerp(b, c, 0.66), 1.0), lerp(lerp(a, e, 0.66), lerp(b, c, 0.66), 0.0)]
    d.polygon([(x * k, y * k) for x, y in cell], fill=(255, 220, 220), outline=RED, width=max(2, int(30 * k)))
    # 위치 핀(빨강) — 강조한 대지 위
    cx = sum(p[0] for p in cell) / 4
    cy = sum(p[1] for p in cell) / 4
    r = 125
    tip = (cx, cy + 30)
    head = (cx, cy - 210)
    # 그림자
    sh = Image.new('RGBA', (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([(cx - 70) * k, (tip[1] - 18) * k, (cx + 70) * k, (tip[1] + 18) * k], fill=(0, 0, 0, 90))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6 * k)))
    d = ImageDraw.Draw(img)
    ang = math.asin(r / (tip[1] - head[1]))
    t1 = (head[0] - r * math.cos(ang), head[1] + r * math.sin(ang))
    t2 = (head[0] + r * math.cos(ang), head[1] + r * math.sin(ang))
    d.polygon([(t1[0] * k, t1[1] * k), (tip[0] * k, tip[1] * k), (t2[0] * k, t2[1] * k)], fill=RED)
    d.ellipse([(head[0] - r) * k, (head[1] - r) * k, (head[0] + r) * k, (head[1] + r) * k], fill=RED)
    d.ellipse([(head[0] - 52) * k, (head[1] - 52) * k, (head[0] + 52) * k, (head[1] + 52) * k], fill=(255, 255, 255))
    return img


big = icon(2048).resize((N, N), Image.LANCZOS)             # 두 배로 그려 줄여 가장자리를 부드럽게
big.save(os.path.join(OUT, 'icon_1024.png'))
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
big.save(os.path.join(OUT, 'icon.ico'), sizes=[(s, s) for s in sizes])
prev = Image.new('RGBA', (1024 + 40 + sum(s + 20 for s in sizes), 1024), (255, 255, 255, 255))
prev.alpha_composite(big, (0, 0))
x = 1064
for s in sizes:
    sm = big.resize((s, s), Image.LANCZOS)
    prev.alpha_composite(sm, (x, 500))
    x += s + 20
prev.convert('RGB').save(os.path.join(OUT, 'preview.png'))
print('ok')

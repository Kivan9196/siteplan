"""Site grading for Rhino. All calculations use the clipped TIN in local metres."""
from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import Path

from . import grading

OUTSIDE = '12_계획용 주변 현황'
LAYERS = {'pad': '31_계획 평탄면', 'slope': '32_계획 사면',
          'wall': '33_계획 옹벽', 'step': '34_계획 경계 수직 단차'}
COLORS = {'pad': 'EFD1A1', 'slope': '98AD78', 'wall': 'B9B4AB', 'step': 'B2A99B'}


def _finite(value):
    if isinstance(value, bool):
        raise ValueError('계획고 또는 지형 값을 확인하세요.')
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('계획고 또는 지형 값을 확인하세요.') from None
    if not math.isfinite(value):
        raise ValueError('계획고 또는 지형 값을 확인하세요.')
    return value


def _signed_area(tri):
    a, b, c = tri
    return ((b[0]-a[0])*(c[1]-a[1]) - (c[0]-a[0])*(b[1]-a[1])) / 2


def _up(tri):
    return tri if _signed_area(tri) >= 0 else tri[::-1]


def _area(tris):
    return math.fsum(abs(_signed_area(t)) for t in tris)


def _positive(area, depths):
    """Integral above zero, including faces split by the zero contour."""
    a, b, c = sorted(depths)
    if c <= 0:
        return 0.
    mean = area*(a+b+c)/3
    if a >= 0:
        return mean
    if b <= 0:
        return area*c/3 * (c/(c-a)) * (c/(c-b))
    return mean + area*(-a)/3 * (-a/(b-a)) * (-a/(c-a))


def _boundary(tris):
    # A shared edge cancels. Direct all remaining edges with the interior on the left.
    sides = {}
    for tri in tris:
        a, b, c = _up(tri)
        for p, q in ((a,b), (b,c), (c,a)):
            key = tuple(sorted((tuple(p[:2]), tuple(q[:2]))))
            if sides.pop(key, None) is None:
                sides[key] = p, q
    return sides.values()


def _side(a, b, c, d):
    # Each end can taper to zero height.
    if b[2] != c[2]:
        yield [a,b,c]
    if a[2] != d[2]:
        yield [a,c,d]


def _wall(tris, level):
    def faces(p):
        x,y,z = p[:3]
        return [x,y,min(level,z)], [x,y,max(level,z)]
    for tri in tris:
        base, top = map(list, zip(*(faces(p) for p in _up(tri))))
        yield top
        if base != top:
            yield base[::-1]
    for p,q in _boundary(tris):
        a,d = faces(p)
        b,c = faces(q)
        yield from _side(a,b,c,d)


def _steps(tris, level):
    # A thin parcel can lack a wall core. Split where existing ground crosses EL.
    for a,b in _boundary(tris):
        points = [list(a[:3]), list(b[:3])]
        if (a[2]-level)*(b[2]-level) < 0:
            t = (level-a[2])/(b[2]-a[2])
            points.insert(1, [a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]),level])
        for p,q in zip(points,points[1:]):
            if min(p[2],q[2]) >= level:
                p,q = q,p
            yield from _side(p,q,[*q[:2],level],[*p[:2],level])


def _round(x, n):
    return float(Decimal(str(x)).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


def _review(grade, level):
    lengths = {label: 0. for _,label in grading.BANDS}
    roads, length = [], 0.
    for row in grade.get('edges', []):
        length_m, ground, kind = row[4:7]
        d = _finite(length_m)
        dh = level - _finite(ground)
        lengths[grading.band(dh)] += d
        if kind in ('도로','차도','보도','자전거도로'):
            roads.append(dh)
            length += d
    return dict(bands=[[k,_round(v,1)] for k,v in lengths.items()],
                road_length=_round(length,1), road_max=_round(max(roads,key=abs),2) if roads else None)


def _flat(tri):
    a,b,c = tri
    u,v = [[p[i]-a[i] for i in range(3)] for p in (b,c)]
    nx,ny = u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2]
    nz = abs(2*_signed_area(tri))
    return nz > .999999*math.hypot(nx,ny,nz)


def plan(data, level=None, mode='wall', slope=None):
    """Return the earthwork estimate and local geometry. The default EL balances vertical cut/fill."""
    if data.get('flat') or data.get('regional'):
        raise ValueError('평지와 광역 지형은 계획고 및 절성토 계산을 지원하지 않습니다.')
    grade = data.get('grading') or {}
    inside = grade.get('inside')
    if not inside or not grade.get('area') or not data.get('origin'):
        raise ValueError('계획 경계 안쪽의 지형 자료를 확인하세요.')
    if mode not in ('wall','slope'):
        raise ValueError('경계 처리는 옹벽 또는 사면을 선택하세요.')
    area = _finite(grade['area'])
    if (area <= 0 or abs(_finite(_area(inside))-area) > .01
            or abs(_finite(data.get('siteArea',area))-area) > .01):
        raise ValueError('대지와 계획 경계 면적이 일치하지 않습니다.')
    z0 = _finite(data['origin'][2])
    balance = _finite(z0 + math.fsum(abs(_signed_area(t))*sum(_finite(p[2]) for p in t)/3
                                     for t in inside)/area)
    absolute = balance if level is None else _finite(level)
    local = _finite(absolute-z0)
    use_slope = mode == 'slope'
    width = _finite(grade.get('width',3.)) if grade.get('transition') else 0.
    if use_slope and width <= 0:
        raise ValueError('안쪽 3m 사면을 적용할 내부 면적 또는 사면 자료가 없습니다.')
    if slope is not None and (not use_slope or _finite(slope) != width):
        raise ValueError('저장한 지형의 사면 폭만 적용할 수 있습니다.')

    geometry = {k: [] for k in LAYERS}
    cut = fill = 0.
    # Match grading.rb. On the inner slope the change tapers to zero at the perimeter.
    for tri in grade['transition'] if use_slope else inside:
        a = abs(_signed_area(tri))
        diff = []
        for p in tri:
            w = _finite(p[3]) if use_slope else 1.
            if not 0 <= w <= 1:
                raise ValueError('사면 지형의 가중치를 확인하세요.')
            diff.append((local-_finite(p[2]))*w)
        fill += _positive(a, diff)
        cut += _positive(a, (-d for d in diff))
        if use_slope:
            face = [[p[0],p[1],p[2]+dz] for p,dz in zip(tri,diff)]
            geometry['pad' if _flat(face) else 'slope'].append(_up(face))

    wall = grade.get('wall') if not use_slope else None
    if not use_slope:
        pad = wall['pad'] if wall else inside
        geometry['pad'] = [_up([[p[0],p[1],local] for p in tri]) for tri in pad]
        if wall:
            geometry['wall'] = list(_wall(wall['tris'],local))
        else:
            geometry['step'] = list(_steps(inside,local))
    pad_area = _area(geometry['pad'])
    if wall and abs(pad_area-_finite(wall['core_area'])) > .01:
        raise ValueError('옹벽 안쪽 평탄면 면적이 일치하지 않습니다.')
    total = pad_area + (_area(wall['tris']) if wall else _area(geometry['slope']))
    if abs(_finite(total)-area) > .01:
        raise ValueError('계획면과 대지의 수평 면적이 일치하지 않습니다.')
    return dict(level=absolute, balance=balance, mode=mode, cut=_finite(cut), fill=_finite(fill),
                area=total, width=width, thickness=_finite(wall['thickness']) if wall else 0.,
                slope_available=bool(grade.get('transition')), geometry=geometry, **_review(grade,local))


def _outside(writer, tris, ground):
    from .rhino_geometry import mesh
    pts, faces = {}, []
    for tri in tris:
        faces.append([pts.setdefault(tuple(p[:5]),len(pts)) for p in _up(tri)])
    if not faces:
        return
    if ground is not None and all(len(p)==5 for p in pts):
        surface = mesh(pts,faces,uv=((p[3],1-p[4]) for p in pts))
        writer.add(OUTSIDE,surface,Path(ground))
    else:
        writer.add(OUTSIDE,mesh(pts,faces),'C8D2C9')


def draw(writer, data, result, ground, *, outside=True):
    """Add plan layers to a Rhino site writer. Keep the original terrain intact."""
    if data.get('scene_mode') == 'geometry':
        ground = None
    if outside:
        _outside(writer,data['grading']['outside'],ground)
    for key,layer in LAYERS.items():
        faces = result['geometry'][key]
        if faces:
            name = (f"{layer[3:]} · EL {result['level']:.3f}m · "
                    f"절토 {result['cut']:.1f} 성토 {result['fill']:.1f} m³")
            if not hasattr(writer,'closed'):
                writer.surface(layer,faces,COLORS[key],name)
                continue
            from .bodies import slabs, panels
            if key=='wall':
                z = result['level']-data['origin'][2]
                ring = data['grading']['wall']['tris']
                bottom = {tuple(p[:2]):min(z,p[2])-.1 for tri in ring for p in tri}
                caps = [[[p[0],p[1],max(z,p[2])] for p in tri] for tri in ring]
                parts = slabs(layer,name,enumerate(caps),COLORS[key],.1,base=bottom)
            elif key=='step':
                parts = panels(layer,name,faces,COLORS[key],.15)
            else:
                parts = slabs(layer,name,enumerate(faces),COLORS[key],.30)
            for part in parts:
                writer.closed(part)

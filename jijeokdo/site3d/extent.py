"""Metric model extents in EPSG:5186 and bounded GetFeature windows."""
from math import ceil, floor, hypot

from shapely.geometry import Point, box


MAX_RADIUS = 3000


class ParcelCoverageError(ValueError):
    """Only report distances to parcels actually returned for this search window."""
    def __init__(self, radius, distances):
        self.nearest = self.suggested = None
        text = '지정한 범위 안에서 필지가 조회되지 않았습니다. 선택 위치와 생성 범위를 확인하세요.'
        if radius and distances:
            from math import isfinite
            candidate = min((d for d in distances if isfinite(d) and d > radius), default=None)
            if candidate is not None:
                self.nearest = round(candidate, 2)
                text = f'반경 {radius}m 안에 필지가 없습니다. 조회된 필지 중 가장 가까운 경계는 중심에서 {candidate:.1f}m입니다.'
                if candidate + 1 <= MAX_RADIUS:
                    self.suggested = min(MAX_RADIUS, ceil((candidate + 1) / 10) * 10)
                    text += f' 위치가 맞으면 반경 {self.suggested}m 이상으로 다시 시도하세요.'
        super().__init__(text)


def footprint(center, bounds, radius):
    if radius:
        return Point(*center).buffer(radius, quad_segs=360)
    return box(*bounds)


def extent(site, radius, margin):
    w,s,e,n = site.bounds
    if radius is not None:
        if not 1 <= radius <= MAX_RADIUS:
            raise ValueError(f'원형 반경은 1~{MAX_RADIUS}m 정수로 입력하세요.')
        x,y = (w+e)/2,(s+n)/2
        bounds = [x-radius,y-radius,x+radius,y+radius]
        if not footprint((x,y),bounds,radius).covers(site):
            need = ceil(max(hypot(a-x,b-y) for a,b in site.convex_hull.exterior.coords)+.005)
            raise ValueError(f'대지가 원 밖으로 나갑니다. 권장 반경 {need}m 이상 또는 사각 범위를 선택하세요.')
        return [x,y],bounds
    bounds = [floor(w)-margin,floor(s)-margin,ceil(e)+margin,ceil(n)+margin]
    if (bounds[2]-bounds[0])*(bounds[3]-bounds[1]) > 2000000:
        raise ValueError('사각 범위 2㎢ 초과 · 원형 범위를 선택하거나 주변 여유를 줄이세요.')
    return [round((w+e)/2),round((s+n)/2)],bounds


def windows(area):
    w,s,e,n = area.bounds
    if (e-w)*(n-s) <= 2_000_000:
        yield area.bounds
        return
    nx, ny = ceil((e-w)/1100), ceil((n-s)/1100)
    dx,dy = (e-w)/nx,(n-s)/ny
    for i in range(nx):
        for j in range(ny):
            bounds = w+i*dx,s+j*dy,w+(i+1)*dx,s+(j+1)*dy
            if area.intersects(box(*bounds)):
                yield bounds

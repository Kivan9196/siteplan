"""Clip the actual SKP terrain triangles to the site, retaining their planes."""
from shapely import constrained_delaunay_triangles, get_parts
from shapely.geometry import Polygon, Point
from shapely.affinity import translate
import numpy as np


def clip_terrain(data, site):
    x0, y0, _ = data['origin']
    boundary = translate(site, -x0, -y0)
    inside, outside = [], []
    for indices in data['triangles']:
        vertices = [data['nodes'][i] for i in indices]
        points = [p[:3] for p in vertices]
        triangle = Polygon([p[:2] for p in vertices])
        if not triangle.intersects(boundary):
            outside.append(points)
            continue
        plane = np.linalg.solve([[x,y,1] for x,y,_ in points], [p[2] for p in points])
        for dest,region in ((inside,triangle.intersection(boundary)),
                            (outside,triangle.difference(boundary))):
            for piece in get_parts(constrained_delaunay_triangles(region)):
                if piece.area < 1e-8:
                    continue
                dest.append([[x,y,float(plane[0]*x+plane[1]*y+plane[2])]
                             for x,y in piece.exterior.coords[:-1]])
    area = sum(Polygon(tri).area for tri in inside)
    if abs(area-site.area) > .001 or not inside:
        raise ValueError('계획 경계와 지형의 면적 차이를 확인하세요.')
    data['grading'] = dict(inside=inside, outside=outside, area=area)


def transition(data,site,width=3.0):
    x,y,z=data['origin']
    boundary=translate(site,-x,-y)
    core=boundary.buffer(-width,quad_segs=3)
    if core.is_empty:
        return
    output=[]
    for tri in data['grading']['inside']:
        face=Polygon([p[:2] for p in tri])
        plane=np.linalg.solve([[a,b,1] for a,b,h in tri],[p[2] for p in tri])
        for region in (face.intersection(core),face.difference(core)):
            for t in get_parts(constrained_delaunay_triangles(region)):
                if t.area<1e-8:
                    continue
                vertices=[]
                for a,b in t.exterior.coords[:-1]:
                    dist=boundary.boundary.distance(Point(a,b))
                    weight=1.0 if core.distance(Point(a,b))<1e-6 else min(1.,dist/width)
                    vertices.append([a,b,float(plane[0]*a+plane[1]*b+plane[2]),weight])
                output.append(vertices)
    if abs(sum(Polygon([p[:2] for p in t]).area for t in output)-boundary.area)>.001:
        raise ValueError('사면 면적 검증 실패')
    data['grading'].update(transition=output,width=width,core_area=core.area)


# Retaining wall thickness (m) for the vertical-boundary plan. Review value, not a design.
WALL_T = 0.3
# Height-difference bands for boundary review (m). Same values in grading.rb.
BANDS = ((0.3,'경미'),(1.0,'낮은 단차'),(2.0,'옹벽 검토'),(float('inf'),'높은 옹벽·안전시설 검토'))


def band(dh):
    return next(label for limit,label in BANDS if abs(dh)<=limit)


def balance(data):
    """Level whose cut equals fill over the vertical boundary: the area-weighted mean."""
    total = area = 0.0
    for tri in data['grading']['inside']:
        a = Polygon([p[:2] for p in tri]).area
        total += a*sum(p[2] for p in tri)/3
        area += a
    return total/area


def boundary(data, site, local, neighbour, step=2.0):
    """Ground just outside each boundary piece and what lies there.

    ``local(x, y)`` gives model-relative [x, y, z] from the terrain TIN. ``neighbour``
    maps an EPSG:5186 point to (kind, id). Pieces are about ``step`` metres long.
    """
    from shapely import segmentize
    x0, y0, _ = data['origin']
    rows = []
    for poly in get_parts(site):
        if poly.geom_type != 'Polygon':
            continue
        for ring in [poly.exterior, *poly.interiors]:
            coords = list(segmentize(ring, step).coords)
            for (ax,ay),(bx,by) in zip(coords, coords[1:]):
                length = float(np.hypot(bx-ax, by-ay))
                if length < 1e-3:
                    continue
                mx, my = (ax+bx)/2, (ay+by)/2
                nx, ny = (by-ay)/length, -(bx-ax)/length
                if site.covers(Point(mx+nx*.5, my+ny*.5)):
                    nx, ny = -nx, -ny
                try:
                    ground = local(mx+nx*.5, my+ny*.5)[2]
                except ValueError:
                    continue
                kind, ident = neighbour(mx+nx*.5, my+ny*.5)
                rows.append([ax-x0, ay-y0, bx-x0, by-y0, round(length,3), round(float(ground),4), kind, ident])
    data['grading']['edges'] = rows


def wall(data, site, local, thickness=WALL_T):
    """Wall ring inside the boundary plus the flat pad inside it.

    Each ring vertex carries the existing ground at the nearest boundary point, so
    the wall top across its thickness is max(plan level, neighbour ground) and its
    base is min(...). Built in SketchUp for whatever level the user picks.
    """
    from shapely import segmentize
    x0, y0, _ = data['origin']
    outline = segmentize(translate(site, -x0, -y0), 2.0)
    core = outline.buffer(-thickness, join_style=2)
    if core.is_empty:
        return
    ring = outline.difference(core)
    edge = outline.boundary
    cache = {}

    def ground(x, y):
        key = (round(x, 4), round(y, 4))
        if key not in cache:
            p = edge.interpolate(edge.project(Point(x, y)))
            cache[key] = round(float(local(p.x+x0, p.y+y0)[2]), 4)
        return [x, y, cache[key]]

    tris = []
    for t in get_parts(constrained_delaunay_triangles(ring)):
        if t.area < 1e-8:
            continue
        tris.append([ground(x, y) for x, y in t.exterior.coords[:-1]])
    sides = []
    for part in get_parts(ring):
        for line in [part.exterior, *part.interiors]:
            pts = list(line.coords)
            sides.extend([ground(*a), ground(*b)] for a, b in zip(pts, pts[1:]))
    pad = [[[x, y, 0.0] for x, y in t.exterior.coords[:-1]]
           for t in get_parts(constrained_delaunay_triangles(core)) if t.area >= 1e-8]
    if abs(sum(Polygon([p[:2] for p in t]).area for t in tris) + core.area - outline.area) > .001:
        raise ValueError('옹벽 면적 검증 실패')
    data['grading']['wall'] = dict(thickness=thickness, tris=tris, sides=sides, pad=pad,
                                   core_area=core.area)

"""Reconcile pedestrian surfaces once, before any paint or street furniture.

C3 type 4 lines are candidates, not proof of sidewalk width. An open line
needs an adjacent A2 ground lane on a consistent side. A ring can support a
pedestrian island only beside a mapped crossing and clear of all lanes.
"""
import numpy as np
import shapely as sh
from shapely.geometry import Polygon

MAX_BACK = 8.0
GRID = .001


def split_buildings(buildings):
    """Keep unknown and above-ground footprints. Ignore only explicit basements."""
    surface, below = [], []
    for fid,p,g in buildings:
        try:
            underground = (float(p['grnd_flr']) == 0 and float(p['height']) == 0
                           and float(p['ugrnd_flr']) > 0)
        except (ValueError, TypeError, KeyError):
            underground = False
        if underground:
            below.append((fid,g))
        else:
            surface.append(g)
    return surface,below


def polygons(geometry, minimum=.05):
    return [p for p in sh.get_parts(geometry) if p.geom_type=='Polygon' and p.area>=minimum]


def union(parts):
    if not len(parts):
        return Polygon()
    return sh.union_all(sh.make_valid(parts),grid_size=GRID)


def lines(geometry):
    return [q for q in sh.get_parts(geometry) if q.geom_type=='LineString' and q.length>.02]


def orientation(line,lanes):
    """Sample evenly along curves. Positive means the traffic is on the left."""
    if not len(lanes.geometries) or line.length<4:
        return 0
    count = max(4,int(np.ceil(line.length/1.8)))
    s = (np.arange(count)+.5)*line.length/count
    points = sh.line_interpolate_point(line,s)
    near = lanes.geometries[lanes.nearest(points)]
    rays = sh.shortest_line(points,near)
    v = sh.get_coordinates(sh.get_point(rays,-1))-sh.get_coordinates(points)
    t = sh.get_coordinates(sh.line_interpolate_point(line,s+.4))-sh.get_coordinates(sh.line_interpolate_point(line,s-.4))
    length = np.linalg.norm(v,axis=1)
    cross = (t[:,0]*v[:,1]-t[:,1]*v[:,0])/np.maximum(.0001,length*np.linalg.norm(t,axis=1))
    hits = (length>.65)&(length<=6.5)&(np.abs(cross)>.72)
    votes = np.sign(cross[hits])
    if len(votes)<.5*count or abs(votes.sum())<.75*len(votes):
        return 0
    return int(np.sign(votes.sum()))


def candidates(features, links, crossings, zone, roads):
    """Only join touching source segments. Never close the gap at a driveway."""
    if not features or not links or roads.is_empty:
        return [],[],[],[]
    lanes = sh.STRtree(links)
    zebra = sh.STRtree(crossings)
    edges, islands, origins, log = [],[],[],[]
    merged = sh.line_merge(sh.union_all(features,grid_size=.002))
    for raw in lines(merged):
        if raw.length<.4 or not raw.intersects(zone):
            continue
        line = raw.simplify(.045)
        mid = line.interpolate(.5,normalized=True)
        row = [round(mid.x,3),round(mid.y,3),round(line.length,2),'']
        log.append(row)
        if line.is_ring:
            p = Polygon(line)
            if (not p.is_valid or not 3<=p.area<=900 or not zone.covers(p)
                    or p.intersection(roads).area < .85*p.area or p.buffer(-.55).is_empty
                    or len(lanes.query(p.buffer(-.2),predicate='intersects'))
                    or not len(zebra.query(p,predicate='dwithin',distance=3))):
                row[-1] = '폐합선 · 횡단 연결 또는 내부 공간 미확인'
                continue
            islands.append(p)
            row[-1] = '폐합선 · 교통섬 추정'
            continue
        side = orientation(line,lanes)
        if not side:
            row[-1] = '차로 방향 근거 부족'
            continue
        # Single-sided buffering follows the surveyed corner curve. Keep the
        # road parcel as the back limit and leave both ends of a line open.
        band = line.buffer(-side*MAX_BACK,single_sided=True,quad_segs=5)
        if band.is_empty or band.area<1:
            row[-1] = '폭 부족'
            continue
        pieces = polygons(band.intersection(roads).intersection(zone),1.)
        use = False
        for piece in pieces:
            if piece.buffer(-.35).is_empty or piece.intersection(line.buffer(.08)).area<.10:
                continue
            # If the offset curled back onto a lane, do not fill that patch.
            if len(lanes.query(piece.buffer(-.2),predicate='intersects')):
                continue
            edges.append(piece)
            use = True
        if use:
            origins.append(line)
        row[-1] = '도로 필지 안 · 보도 추정' if use else '차로 침범 또는 유효 폭 부족'
    return edges,islands,origins,log


def clean(g, minimum=.45):
    return union([p for p in polygons(sh.make_valid(g),minimum) if not p.buffer(-.12).is_empty])


def solve(walk_q,walks,carriage,roads,site,buildings,features,links,crossings,zone,area,cycles):
    """Resolve overlaps in order. Return non-overlapping faces and their exposed curbs."""
    add,islands,origins,log = candidates(features,links,crossings,zone,roads)
    rule = union([Polygon(q) for q in walk_q])
    measured = union(walks)
    added = union(add+islands)
    road_limit = union([carriage,*cycles])
    covered = union([rule,measured,added])
    blockers = [site,road_limit]
    if buildings and not covered.is_empty:
        homes = sh.STRtree(buildings)
        ids = np.unique(homes.query(sh.get_parts(covered),predicate='intersects')[1])
        blockers.extend(homes.geometries[ids])
    blocked = union(blockers)
    original = rule.intersection(measured).area
    conflict = covered.intersection(blocked).area
    measured = clean(measured.difference(blocked).intersection(area))
    # Respect mapped sidewalks. Do not leave a parallel, narrow duplicate behind.
    added = clean(added.difference(blocked).difference(measured))
    if origins:
        # Remove width-based strips on the traffic side too.
        cut = sh.union_all(sh.buffer(origins,MAX_BACK,cap_style='round',quad_segs=4))
        rule = rule.difference(cut.intersection(zone))
    rule = clean(rule.intersection(roads).difference(blocked).difference(measured).difference(added))
    surfaces = [polygons(g) for g in (rule,measured,added)]
    stats = dict(walk_rule_area=round(rule.area,2),walk_survey_area=round(measured.area,2),
                 walk_edge_area=round(added.area,2),island_candidates=len(islands),
                 aligned_edges=len(origins),walk_blocked_area=round(conflict,2),
                 walk_duplicate_area=round(original,2))
    return surfaces,log,stats,islands


def exposed(surfaces,step):
    """A touching seam between two source layers is not a vertical wall."""
    merged = union([p for layer in surfaces for p in layer])
    outline = merged.boundary
    result = []
    for layer in surfaces:
        sides = []
        for p in layer:
            for ring in (p.exterior,*p.interiors):
                c = sh.get_coordinates(sh.segmentize(ring,step))
                sides.extend(zip(c[:-1],c[1:]))
        if sides and any(q for q in surfaces if q is not layer):
            ends = np.asarray(sides)
            mid = sh.points(ends.mean(axis=1))
            tree = sh.STRtree(sh.get_parts(outline))
            ids = np.unique(tree.query(mid,predicate='dwithin',distance=.002)[0])
            sides = [sides[i] for i in ids]
        result.append(sides)
    return result

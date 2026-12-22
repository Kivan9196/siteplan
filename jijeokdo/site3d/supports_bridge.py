"""Close a surveyed bridge approach only between corroborating source boundaries."""
from itertools import combinations

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points

from .underpass import paths

RAIL_SNAP = .16
NODE_SNAP = .12
MAX_LENGTH = 35.
MAX_GRADE_ERROR = .85
MAX_APPROACH_GRADE = .12
END_TOLERANCE = .005


def _point(line, distance):
    p = line.interpolate(distance)
    return np.asarray(p.coords[0])


def _rail_starts(deck, rails):
    results = []
    for key,line in rails:
        for side in (line,sh.reverse(line)):
            start = _point(side,0)
            here = Point(start[:2])
            seam = nearest_points(deck.footprint.boundary,here)[0]
            if here.distance(seam) > RAIL_SNAP or deck.footprint.covers(Point(_point(side,3)[:2])):
                continue
            xy = sh.get_coordinates(seam)
            faces = deck.tree.query(seam,predicate='dwithin',distance=.001)
            z = deck.height(xy,np.full(len(xy),faces[0]))[0] if len(faces) else None
            if z is not None:
                results.append((key,side,np.array([seam.x,seam.y,z])))
    return results


def _nodes(network, source):
    elevated = {}
    ground = []
    for props,geom in network:
        code = str(props.get('roadtype'))
        if code not in ('1','3') or (code == '3' and str(props.get('sectionid')) != source):
            continue
        for line in paths(geom):
            if not line.has_z or not np.isfinite(sh.get_coordinates(line,include_z=True)).all():
                continue
            for name,edge in (('fromnodeid',line),('tonodeid',sh.reverse(line))):
                if not props.get(name):
                    continue
                node = str(props[name])
                start = _point(edge,0.)
                if code == '3':
                    elevated.setdefault(node,[]).append(start)
                else:
                    ground.append((node,edge))
    return [(node,line) for node,line in ground
            if any(np.linalg.norm(_point(line,0)[:2]-raw[:2]) <= NODE_SNAP and
                   abs(_point(line,0)[2]-raw[2]) <= .50 for raw in elevated.get(node,()))]


def _sections(left, right, deck, road, blocked, links, heights, datum):
    other_left, other_right = left[2],right[2]
    chord = LineString([other_left[:2],other_right[:2]])
    width = chord.length
    if not 4. <= width <= 50. or not deck.footprint.boundary.buffer(RAIL_SNAP).covers(chord):
        return None
    if (abs(_point(left[1],0)[2]-datum-other_left[2]) > .35 or
        abs(_point(right[1],0)[2]-datum-other_right[2]) > .35):
        return None
    vector_left = _point(left[1],8)[:2] - other_left[:2]
    vector_right = _point(right[1],8)[:2] - other_right[:2]
    if vector_left @ vector_right < .90*np.linalg.norm(vector_left)*np.linalg.norm(vector_right):
        return None
    base = chord.buffer(RAIL_SNAP)
    section_nodes = [(key,line) for key,line in links if base.covers(Point(_point(line,0)[:2]))]
    if len({key for key,_ in section_nodes}) < 2:
        return None
    points = [chord.project(Point(_point(line,0)[:2])) for _,line in section_nodes]
    if np.ptp(points) < width*.35:
        return None
    limit = min(MAX_LENGTH,left[1].length,right[1].length)
    for dist in np.arange(4.,limit+.001,1.):
        a,b = _point(left[1],dist),_point(right[1],dist)
        end = LineString([a[:2],b[:2]])
        if end.length > width*1.35 or end.length < width*.70:
            break
        if road.intersection(end).length < .85*end.length:
            continue
        stations = np.linspace(0.,dist,1+int(np.ceil(dist/2.)))
        rails = np.array([[_point(item[1],s) for item in (left,right)] for s in stations])
        rails[:,:,2] -= datum
        rails[0] = [other_left,other_right]
        outer = [*rails[:,0,:2],*reversed(rails[:,1,:2])]
        approach = Polygon(outer)
        if (not approach.is_valid or approach.area < 5. or approach.intersection(blocked).area > .02 or
            approach.intersection(deck.footprint).area > .10 or approach.difference(road).area < 2.):
            continue
        # The matched road must actually continue through the measured corridor.
        anchored = {key for key,line in section_nodes if approach.intersection(sh.force_2d(line)).length >= .70*dist}
        if len(anchored)<2:
            continue
        checks = rails[-1,0] + (rails[-1,1]-rails[-1,0])*np.linspace(.12,.88,7)[:,None]
        ground_z = heights(checks[:,:2])
        if not np.isfinite(ground_z).all() or np.max(np.abs(checks[:,2]-ground_z)) > MAX_GRADE_ERROR:
            continue
        yield rails,approach,sorted(anchored)


def _breaks(line, tree):
    cuts = tree.query(line,predicate='intersects')
    for piece in tree.geometries[cuts]:
        xy = sh.get_coordinates(piece.boundary.intersection(line))
        yield from [round(line.project(Point(p),normalized=True),9) for p in xy]


def _connection_mesh(rails, deck, terrain, heights):
    """Interpolate only the new area and match the existing road's final cross section."""
    start,end = [LineString(row[:,:2]) for row in rails[[0,-1]]]
    # Reuse TIN crease positions to match the full width of the ground seam.
    tolerance = .001/max(start.length,end.length)
    measures = [0.]
    for position in sorted({*_breaks(start,deck.tree),*_breaks(end,terrain)}):
        if position-measures[-1]>tolerance and 1.-position>tolerance:
            measures.append(position)
    measures.append(1.)
    measure = np.asarray(measures)[None,:,None]
    sections = rails[:,0:1] + (rails[:,1:2]-rails[:,0:1])*measure
    start_xy = sections[0,:,:2]
    point_ids, triangle_ids = deck.tree.query(sh.points(start_xy),predicate='dwithin',distance=.002)
    if len(np.unique(point_ids)) != len(start_xy):
        return None
    sections[0,point_ids,2] = deck.height(start_xy[point_ids],triangle_ids)
    ground_end = heights(sections[-1,:,:2])
    correction = ground_end-sections[-1,:,2]
    if not np.isfinite(correction).all() or np.max(np.abs(correction))>MAX_GRADE_ERROR:
        return None
    t = np.linspace(0.,1.,len(sections))
    sections[:,:,2] += (t*t*(3.-2.*t))[:,None]*correction
    ground_xy = sections[-1,:,:2]
    middle_xy = (ground_xy[:-1]+ground_xy[1:])/2.
    end_z = sections[-1,:,2]
    middle_delta = heights(middle_xy)-(end_z[:-1]+end_z[1:])/2.
    if not np.isfinite(middle_delta).all() or np.max(np.abs(middle_delta))>END_TOLERANCE:
        return None
    longitudinal = np.diff(sections,axis=0)
    grade = np.max(np.abs(longitudinal[:,:,2])/np.linalg.norm(longitudinal[:,:,:2],axis=2))
    if not np.isfinite(grade) or grade > MAX_APPROACH_GRADE:
        return None
    return sections,dict(endGap=round(float(np.max(np.abs(middle_delta))),4),
                         maxAdjustment=round(float(np.max(np.abs(correction))),4),
                         maxGradePct=round(float(grade)*100.,2))


def attach(model, boundaries, network, road, site, buildings, heights):
    if not model.decks_enabled or not model.decks or road.is_empty:
        return
    rails = [(str(p['id']),line) for p,g in boundaries if p.get('id') and str(p.get('type'))=='4'
             for line in paths(g) if line.has_z and line.length>=8. and np.isfinite(sh.get_coordinates(line,include_z=True)).all()]
    if not rails:
        return
    datum = model.origin[2]
    blocked = sh.union_all([site,model.water,*buildings])
    terrain = None
    taken = []
    for ident,deck in list(model.decks.items()):
        mask = model.deck_masks[ident]
        source = model.deck_rows[ident]['source']
        ends = _rail_starts(deck,[(key,line) for key,line in rails if mask.dwithin(line,RAIL_SNAP)])
        if not ends:
            continue
        if len(ends)<2:
            model.record(source,'교량 육지 접속부',ident,'held','상판 끝과 만나는 반대편 C3 측량 경계 미확인')
            continue
        links = _nodes(network,source)
        attached = False
        for left,right in combinations(ends,2):
            if left[0] == right[0]:
                continue
            for rails_at,shape,nodes in _sections(left,right,deck,road,blocked,links,heights,datum):
                if any(part.intersection(shape).area>.02 for part in taken):
                    continue
                if terrain is None:
                    xy = np.array(model.data['nodes'])[:,:2] + model.origin[:2]
                    terrain = sh.STRtree(sh.polygons(xy[model.data['triangles']]))
                placed = _connection_mesh(rails_at,deck,terrain,heights)
                if placed is None:
                    continue
                sections,quality = placed
                sections[:,:,:2] -= model.origin[:2]
                triangles = []
                for row,next_row in zip(sections,sections[1:]):
                    for a,b,c,d in zip(row,row[1:],next_row,next_row[1:]):
                        triangles.extend([[a,b,c],[b,d,c]])
                triangles = np.asarray(triangles)
                if np.any(sh.area(sh.polygons(triangles[:,:,:2])) < 1.e-7):
                    continue
                model.add_approach(ident,triangles.tolist(),shape,[left[0],right[0]],nodes,quality)
                taken.append(shape)
                attached = True
                break
        if not attached:
            model.record(source,'교량 육지 접속부',ident,'held','양측 경계·공통 A2 노드·건조 도로 필지 또는 접점 표고 근거 부족')

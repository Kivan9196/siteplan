"""Streets: surveyed HD map where it exists, the user's width rule everywhere else.

Width rule (user, 2026-12-15). W is the road width in metres. The aim is a plausible
look, not a road design:
  W < 6     plain road, no centre line, no sidewalk
  W <= 9    centre line
  W <= 12   centre line, one sidewalk 1.5 m
  W <= 18   centre line and lanes, sidewalks 1.5 m both sides
  W <= 24   centre line and lanes, sidewalks 2 m both sides
  W > 24    centre line and lanes, sidewalks 3 m both sides
W is measured every STEP metres across the cadastral road parcels (지목 도로) plus any
strip the user's site boundary leaves outside the site along a road, minus the site.
A frontage changed by the user's boundary therefore follows the rule by itself.

Surveyed data (브이월드 정밀도로지도) replaces the rule where it exists: sidewalk
polygons, lane lines, crosswalks, speed bumps, guardrails. Signals and their
posts are left out (0.9.9): the survey point is the signal head, which hangs over the
road on an arm, so a pole stood there lands in the carriageway.
Within NEAR_SITE of the site the rule sidewalks win, because the user's boundary may
have moved the road edge there.

1.0.0: crosswalk bars are whole rectangles only, never clipped. Other surface marks
(arrows 537x, letters and speed numbers 538x, 533/534/544/543x) are left out: the data
holds only their bounding rectangle, which showed as plain white blocks in the lanes.
Street lights and street trees are placed by rule along the curb (``furnish``). Every
element can be left out (``on``, keys from elements.py); layers only an omitted element
needs are not requested.

1.0.1: sidewalks stand 200 mm above the road (user). The ground under them is the road
surface: detail.constraints no longer anchors it to surveyed sidewalk Z.
1.1.1: verified approach candidates allow an optional transition to a 20 mm lip.
C3 edges with A2 support refine the width rule inside the road parcels.
"""
import numpy as np
import shapely as sh
from jijeokdo.site3d import crossings as zebra, sidewalks, junctions, corrections, lane_spacing, underpass, paint_guard
from jijeokdo.site3d.elements import LINE_KEYS, MARK_KEYS, line_key
from shapely import (STRtree, get_parts, get_coordinates, segmentize, force_2d, contains_xy, prepare,
                     constrained_delaunay_triangles, linestrings, line_interpolate_point, points)
from shapely.geometry import shape, Point, Polygon, box
from shapely.ops import transform, unary_union
from pyproj import Transformer

from jijeokdo.site3d.detail import road_features
PROJECT = Transformer.from_crs(3857,5186,always_xy=True)
STEP = 4.0           # station spacing along centrelines (m)
WALK_LIFT = 0.20     # sidewalk (block) top above the road surface (m); user, 1.0.1
MARK_LIFT = 0.012     # paint above the ground (m)
LINE_W = 0.15        # painted line width (m)
STOP_W = 0.45        # stop line width (m)
DASH = (3.0,5.0)     # dashed line paint / gap (m)
LANE_W = 3.2         # typical lane width when counting lanes (m)
EDGE_IN = 0.3        # edge line distance inside the carriageway edge (m)
MAX_LANES = 5        # per direction
NEAR_SITE = 30.0     # rule sidewalks win over surveyed ones this close to the site (m)
EDGE_SKIP = 20.0     # no stations this close to the model edge (m)
STRIP_DEPTH = 8.0    # how far from the road a boundary leftover may count as road (m)
PAINT_RADIUS = 700.0 # paint and furniture only this close to the model centre (m); 0.15 m lines
                     # are sub-pixel in a whole-city view and would triple the face count
COLORS = {'1':'yellow','2':'white','3':'blue'}
LIGHT_STEP = 30.0    # street light spacing along a curb (m)
LIGHT_BACK = 0.5     # pole behind the curb, on the sidewalk (m)
EDGE_POLE = 0.3      # without a sidewalk the pole stands this far inside the road edge (m)
LIGHT_H = {'6~9m':6.,'9~12m':6.,'12~18m':8.,'18~24m':10.,'24m 초과':10.}
LIGHT_H_HD = 8.0     # surveyed sidewalks carry no road width
TREE_STEP = 8.0      # street tree spacing (m)
TREE_BACK = 1.0      # tree centre behind the curb (m)
TREE_MIN_WALK = 2.0  # sidewalks narrower than this get no trees (m)
TREE_CLEAR = 3.0     # trees keep this far from a light (m)
CROSS_CLEAR = 1.0    # lights and trees keep this far from a crosswalk (m)
HOUSE_CLEAR = 0.2    # ... and from a building (m)


def rule(width):
    """(label, (left, right) sidewalk widths, centre line, lanes, one sidewalk only)."""
    if width < 6:
        return '6m 미만',(0.,0.),False,False,False
    if width <= 9:
        return '6~9m',(0.,0.),True,False,False
    if width <= 12:
        return '9~12m',(1.5,0.),True,False,True
    if width <= 18:
        return '12~18m',(1.5,1.5),True,True,False
    if width <= 24:
        return '18~24m',(2.,2.),True,True,False
    return '24m 초과',(3.,3.),True,True,False


def nominal(width):
    """Measured width snapped to 0.5 m, as roads are planned at whole or half metres."""
    return np.round(np.asarray(width,float)*2)/2


RULES = {r[0]:r for r in map(rule,(5,7,10,15,20,30))}


def lane_count(half):
    """Lanes per direction for a carriageway half ``half`` metres wide."""
    return int(min(MAX_LANES,max(1,round(half/LANE_W))))


def wfs(layer, area, web, key, domain, warnings):
    """All features of a VWorld WFS layer touching ``area`` in EPSG:5186, quartering busy tiles."""
    found = {}

    def read(bounds, depth):
        params = dict(key=key,domain=domain,service='WFS',request='GetFeature',version='1.1.0',
                      typename=layer,output='application/json',srsname='EPSG:3857',maxfeatures=1000,
                      bbox=','.join(map(str,web.transform_bounds(*bounds))))
        rows = road_features(params)
        if len(rows)>=1000 and depth<5:
            l,b,h,t = bounds
            mx,my = (l+h)/2,(b+t)/2
            for q in ((l,b,mx,my),(mx,b,h,my),(l,my,mx,t),(mx,my,h,t)):
                if area.intersects(box(*q)):
                    read(q,depth+1)
            return
        if len(rows)>=1000:
            warnings.append(f'{layer} 일부 누락 가능')
        for f in rows:
            props = f.get('properties') or {}
            g = transform(PROJECT.transform,shape(f['geometry']))
            if g.is_empty or not area.intersects(g):
                continue
            fid = str(f.get('id') or props.get('id') or g.wkb_hex)
            if layer=='lt_c_b3surfacemark' and not props.get('id'):
                # Anonymous polygons must never share a correction record.
                props=dict(props,id=str(f.get('id') or corrections.signature({},g)))
            found.setdefault(fid,(props,g))

    try:
        read(area.bounds,0)
    except Exception as exc:
        warnings.append(f'{layer} 조회 미완료 · {type(exc).__name__}')
    return list(found.values())


def close(g, gap=.15, hole=6.):
    """Seal digitising gaps between neighbouring parcels and drop small holes."""
    g = g.buffer(gap,join_style=2).buffer(-gap,join_style=2)
    return unary_union([Polygon(p.exterior,[r for r in p.interiors if Polygon(r).area>=hole])
                        for p in get_parts(g) if p.geom_type=='Polygon'])


def road_area(parcels, site, area):
    """Road parcels, plus strips the site boundary gave up along a road, minus the site.

    Only the part of the leftover within STRIP_DEPTH of the road is considered, and it
    counts when a good share of its outline runs along the road: a front setback or a
    corner cut does, a side gap that only touches the road at one end does not.
    """
    roads, lots = [], []
    for _,p,g in parcels:
        if (p.get('jibun') or '').strip()[-1:]=='도':
            roads.append(g)
        elif g.intersects(site) and g.intersection(site).area>.3*g.area:
            lots.append(g)
    union = close(unary_union(roads)) if roads else Polygon()
    strips = []
    if lots and not union.is_empty:
        rest = unary_union(lots).difference(site).intersection(union.buffer(STRIP_DEPTH))
        edge = union.buffer(.3)
        for s in get_parts(rest):
            if s.geom_type!='Polygon' or s.area<.5:
                continue
            shared = s.boundary.intersection(edge).length
            if shared>=2 and shared>.25*s.length:
                strips.append(s)
    return unary_union([union,*strips]).difference(site).intersection(area),strips


class Edges:
    """Boundary segments of a polygon for fast ray casting."""

    def __init__(self, poly):
        segs = []
        for p in get_parts(poly):
            if p.geom_type!='Polygon':
                continue
            for ring in [p.exterior,*p.interiors]:
                c = np.asarray(ring.coords)[:,:2]
                segs.append(np.hstack([c[:-1],c[1:]]))
        self.seg = np.vstack(segs) if segs else np.zeros((0,4))
        self.tree = STRtree(linestrings(self.seg.reshape(-1,2,2))) if len(self.seg) else None

    def cast(self, origins, dirs, reach):
        """Distance along each unit direction to the first boundary crossing (nan if none)."""
        origins,dirs = np.asarray(origins,float),np.asarray(dirs,float)
        out = np.full(len(origins),np.inf)
        if self.tree is None or not len(origins):
            return np.full(len(origins),np.nan)
        rays = linestrings(np.stack([origins,origins+dirs*reach],axis=1))
        ri,si = self.tree.query(rays,predicate='intersects')
        if len(ri):
            p,d = origins[ri],dirs[ri]
            a,e = self.seg[si,:2],self.seg[si,2:]-self.seg[si,:2]
            den = d[:,0]*e[:,1]-d[:,1]*e[:,0]
            ok = np.abs(den)>1e-12
            w = a-p
            t = np.where(ok,(w[:,0]*e[:,1]-w[:,1]*e[:,0])/np.where(ok,den,1.),np.nan)
            t[~(t>.05)] = np.nan
            np.fmin.at(out,ri,t)
        out[~np.isfinite(out)] = np.nan
        return out


def blocks(valid):
    """(start, end) index pairs of consecutive True runs, end exclusive."""
    out, start = [], None
    for i,v in enumerate(valid):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start,i))
            start = None
    if start is not None:
        out.append((start,len(valid)))
    return out


def rolling(values, size, fn):
    half = size//2
    return np.array([fn(values[max(0,i-half):i+half+1]) for i in range(len(values))])


def runs(labels, minimum=4):
    """Group equal labels; fold runs shorter than ``minimum`` stations into the longer neighbour."""
    groups = []
    for i,v in enumerate(labels):
        if groups and groups[-1][2]==v:
            groups[-1][1] = i+1
        else:
            groups.append([i,i+1,v])
    while len(groups)>1:
        short = [k for k,(a,b,_) in enumerate(groups) if b-a<minimum]
        if not short:
            break
        k = min(short,key=lambda k:groups[k][1]-groups[k][0])
        if k==0:
            j = 1
        elif k==len(groups)-1:
            j = k-1
        else:
            j = k-1 if groups[k-1][1]-groups[k-1][0]>=groups[k+1][1]-groups[k+1][0] else k+1
        groups[j] = [min(groups[j][0],groups[k][0]),max(groups[j][1],groups[k][1]),groups[j][2]]
        del groups[k]
        merged = [groups[0]]
        for g in groups[1:]:
            if g[2]==merged[-1][2]:
                merged[-1][1] = g[1]
            else:
                merged.append(g)
        groups = merged
    return [tuple(g) for g in groups]


def offset(pts, dist):
    """Polyline shifted sideways (left positive) by ``dist``."""
    pts = np.asarray(pts,float)
    if len(pts)<2 or not dist:
        return pts
    seg = np.diff(pts,axis=0)
    seg /= np.maximum(np.hypot(seg[:,0],seg[:,1]),1e-9)[:,None]
    tan = np.vstack([seg[:1],seg[:-1]+seg[1:],seg[-1:]])
    tan /= np.maximum(np.hypot(tan[:,0],tan[:,1]),1e-9)[:,None]
    return pts+np.column_stack([-tan[:,1],tan[:,0]])*dist


def dashes(pts, dash=None):
    """Sub-polylines that carry paint. ``dash`` is (paint, gap) or None for solid."""
    pts = np.asarray(pts,float)
    if len(pts)<2:
        return []
    if not dash:
        return [pts]
    length = np.concatenate([[0],np.cumsum(np.hypot(*np.diff(pts,axis=0).T))])
    on,gap = dash
    out, start = [], 0.
    while start<length[-1]:
        stop = min(start+on,length[-1])
        if stop-start>.3:
            inner = [p for p,s in zip(pts,length) if start<s<stop]
            ends = [[np.interp(v,length,pts[:,0]),np.interp(v,length,pts[:,1])] for v in (start,stop)]
            out.append(np.array([ends[0],*inner,ends[1]]))
        start += on+gap
    return out


def ribbon(pts, width):
    """Quads (4 xy points) covering a polyline with a strip ``width`` wide."""
    quads = []
    for a,b in zip(pts[:-1],pts[1:]):
        d = np.subtract(b,a)
        n = np.hypot(*d)
        if n<.05:
            continue
        nx,ny = -d[1]/n*width/2,d[0]/n*width/2
        quads.append([(a[0]+nx,a[1]+ny),(b[0]+nx,b[1]+ny),(b[0]-nx,b[1]-ny),(a[0]-nx,a[1]-ny)])
    return quads


def polygon_tris(poly, step=3.0):
    """Triangles (3 xy points) of a polygon after densifying its edges."""
    out = []
    for t in get_parts(constrained_delaunay_triangles(segmentize(force_2d(poly),step))):
        if t.area>1e-4:
            out.append([tuple(c) for c in get_coordinates(t)[:3]])
    return out


def along(pts, step, start):
    """Points every ``step`` metres from ``start`` along a polyline, with their segment index."""
    pts = np.asarray(pts,float)
    seg = np.hypot(*np.diff(pts,axis=0).T)
    cum = np.concatenate([[0],np.cumsum(seg)])
    s = np.arange(start,cum[-1],step)
    if not len(s):
        return np.zeros((0,2)),np.zeros(0,int)
    k = np.clip(np.searchsorted(cum,s,side='right')-1,0,len(seg)-1)
    t = ((s-cum[k])/np.maximum(seg[k],1e-9))[:,None]
    return pts[k]+(pts[k+1]-pts[k])*t,k


def thin(rows, gap):
    """Drop rows whose (x, y) lies within ``gap`` of one already kept (first come first kept)."""
    out, grid = [], {}
    for row in rows:
        x,y = row[0],row[1]
        cx,cy = int(x//gap),int(y//gap)
        if any(np.hypot(x-a,y-b)<gap for i in (-1,0,1) for j in (-1,0,1) for a,b in grid.get((cx+i,cy+j),())):
            continue
        grid.setdefault((cx,cy),[]).append((x,y))
        out.append(row)
    return out


def furnish(rims, keep, houses=None, crossings=None, lights_on=True, trees_on=True):
    """Street lights and street trees along curbs, by rule.

    ``rims`` holds (curb xy (N,2), unit vectors into the sidewalk (N,2), sidewalk width per
    vertex (N,), light height m, first light offset m). Lights every LIGHT_STEP, LIGHT_BACK
    behind the curb (on the rim itself where there is no sidewalk), the arm over the road.
    Trees every TREE_STEP, TREE_BACK behind the curb where the sidewalk is TREE_MIN_WALK
    wide, clear of lights. Positions must lie in ``keep`` and clear of ``houses`` and
    ``crossings`` (STRtrees). Returns lights [(x, y, arm angle deg, height, on sidewalk)]
    and trees [(x, y, on sidewalk)].
    """
    lights, trees = [], []
    for pts,inw,wid,height,start in rims:
        if len(pts)<2:
            continue
        if lights_on:
            xy,k = along(pts,LIGHT_STEP,start)
            back = np.minimum(LIGHT_BACK,wid[k]/2)
            for (x,y),(ix,iy),b,w in zip(xy+inw[k]*back[:,None],inw[k],back,wid[k]):
                lights.append((float(x),float(y),float(np.degrees(np.arctan2(-iy,-ix))),height,bool(w>0)))
        if trees_on:
            xy,k = along(pts,TREE_STEP,TREE_STEP/2)
            back = np.minimum(TREE_BACK,wid[k]/2)
            for (x,y),w in zip(xy+inw[k]*back[:,None],wid[k]):
                if w>=TREE_MIN_WALK:
                    trees.append((float(x),float(y),True))

    def clear(rows):
        if not rows:
            return rows
        xy = np.array([r[:2] for r in rows])
        good = contains_xy(keep,xy[:,0],xy[:,1])
        for tree,gap in ((houses,HOUSE_CLEAR),(crossings,CROSS_CLEAR)):
            if tree is not None:
                good[tree.query(points(xy),predicate='dwithin',distance=gap)[0]] = False
        return [r for r,g in zip(rows,good) if g]

    lights = thin(clear(lights),LIGHT_STEP/3)
    trees = clear(trees)
    if lights and trees:
        near = STRtree(points(np.array([r[:2] for r in lights])))
        hit = set(near.query(points(np.array([r[:2] for r in trees])),predicate='dwithin',distance=TREE_CLEAR)[0].tolist())
        trees = [t for i,t in enumerate(trees) if i not in hit]
    return lights,thin(trees,TREE_STEP/2)


def lift3d(xy_list, heights, origin, lift):
    """Model-relative [x,y,z+lift] for nested xy polygons; drop any without ground."""
    flat = [p for poly in xy_list for p in poly]
    if not flat:
        return []
    z = heights(np.asarray(flat,float))
    out, i = [], 0
    x0,y0 = origin
    for poly in xy_list:
        zs = z[i:i+len(poly)]
        i += len(poly)
        if np.isfinite(zs).all():
            out.append([[round(x-x0,3),round(y-y0,3),round(float(h)+lift,3)] for (x,y),h in zip(poly,zs)])
    return out


class WalkSurface:
    """Split both the cap and the curb at every break in the actual terrain."""
    def __init__(self, data):
        import shapely as sh
        self.origin = np.asarray(data['origin'][:2])
        xyz = np.asarray(data['nodes'], float)[data['triangles'], :3]
        self.faces = sh.polygons(xyz[:, :, :2] + self.origin)
        self.tree = STRtree(self.faces)
        self.base = xyz[:, 0]
        edges = xyz[:, 1:] - self.base[:, None]
        self.gradient = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]

    def pieces(self, geometry):
        import shapely as sh
        src, tin = self.tree.query(geometry, predicate='intersects')
        return sh.intersection(geometry[src], self.faces[tin]), tin

    def project(self, xy, tin):
        local = xy - self.origin
        base = self.base[tin, None, :]
        z = base[:, :, 2] + ((local - base[:, :, :2]) * self.gradient[tin, None]).sum(2)
        return np.dstack((local, z)).round(6)

    def mesh(self, polygons, pairs, lift=WALK_LIFT):
        import shapely as sh
        if not polygons:
            return []
        # Polygon holes and concave outlines survive the intersection. Each
        # resulting triangle belongs to one plane, including at the model rim.
        cuts, tin = self.pieces(sh.make_valid(np.asarray(polygons, object)))
        tris, parent = get_parts(constrained_delaunay_triangles(cuts), return_index=True)
        xy = get_coordinates(tris).reshape(-1, 4, 2)[:, :3]
        top = self.project(xy, tin[parent])
        top[:, :, 2] += lift
        faces = top.round(6).tolist()
        if pairs:
            cuts, tin = self.pieces(linestrings(pairs))
            mask = sh.length(cuts) > 1e-6
            xy = get_coordinates(cuts[mask]).reshape(-1, 2, 2)
            bottom = self.project(xy, tin[mask])
            # A curb lying on a shared terrain edge touches both triangles.
            bottom = np.unique(bottom, axis=0)
            upper = bottom[:, ::-1].copy()
            upper[:, :, 2] += lift
            faces.extend(np.concatenate((bottom, upper), axis=1).round(6).tolist())
        return faces


def classify(left, right):
    """Per-station widths to labelled runs: [(start, end, label, median W, smoothed W, centre offset)]."""
    Wb = rolling(left+right,5,np.median)
    cb = rolling((left-right)/2,5,np.mean)
    return [(r0,r1,label,float(np.median(Wb[r0:r1])),Wb[r0:r1],cb[r0:r1])
            for r0,r1,label in runs([rule(w)[0] for w in nominal(Wb)])]


def generate(data, area, site, parcels, rows, buildings, heights, web, key, domain, on=None, underground=(), edits=None, local=None,
             support_model=None, lane_network=None):
    """Fill data['streets']; return the boundary strips to paint as road on the ground map.

    ``on`` holds the element keys to build (elements.KEYS); None builds all of them. The
    width rule always runs, so the review CSV and the light and tree rims do not depend on
    whether sidewalks or lanes are drawn.
    """
    want = (lambda k: True) if on is None else set(on).__contains__
    warnings = data['mapWarnings']
    X,Y,z0 = data['origin']
    roads,strips = road_area(parcels,site,area)
    water = support_model.water if support_model else Polygon()
    if not water.is_empty:
        roads = support_model.ground_clip(roads)
        strips = [part for strip in strips for part in sidewalks.polygons(support_model.ground_clip(strip), .0001)]
    prepare(roads)
    edges = Edges(roads)

    detail = area.intersection(Point(X,Y).buffer(PAINT_RADIUS,quad_segs=32))
    def fetch(layer, need):
        region = area if layer=='lt_l_sprd' else detail
        return wfs(layer,region,web,key,domain,warnings) if need else []
    prior_warnings=len(warnings)
    centre = fetch('lt_l_sprd',True)
    hd_lines = fetch('lt_l_b2surfacelinemark',any(map(want, LINE_KEYS)) or want('crosswalk'))
    hd_marks = fetch('lt_c_b3surfacemark',any(map(want,('crosswalk','walk','lights','street_trees'))))
    bumps = fetch('lt_c_c4speedbump',want('bumps'))
    need_walk = any(map(want,('walk','crosswalk','lights','street_trees'))) or any(map(want, LINE_KEYS))
    boundaries = fetch('lt_l_c3vehicleprotectionsafety',want('guards') or need_walk or want('underpass'))
    guards = boundaries if want('guards') else []
    deck_lines, deck_walks, deck_guards = [], [], []

    def elevated(g):
        """Surveyed feature sits on a deck well above the ground model."""
        if data.get('flat') or data.get('regional'):
            return any(g.intersection(decks.geometries[i]).length>.5*g.length
                       for i in decks.query(g,predicate='intersects'))
        c = get_coordinates(g,include_z=True)
        if not len(c) or c.shape[1]<3:
            return False
        d = c[:,2]-z0-heights(c[:,:2])
        d = d[np.isfinite(d)]
        return bool(len(d)) and float(np.median(d))>1.5

    decks = STRtree([force_2d(p) for kind,_,p,code in rows if kind=='차도' and str(code)=='3'])
    def at_grade(g):
        if data.get('flat') or data.get('regional'):
            return not elevated(g)
        c = get_coordinates(g,include_z=True)
        residual = c[:,2]-z0-heights(c[:,:2])
        residual = residual[np.isfinite(residual)]
        return not len(residual) or abs(float(np.median(residual)))<=3.

    def ground_items(features, role, prior_check=None, supported=None):
        if support_model is None:
            return list(features)
        retained = []
        for props,geom in features:
            ident = props.get('id','')
            floor, reason = support_model.resolves(geom,heights)
            xy = force_2d(geom)
            if floor is None and support_model.over_water(xy) and not support_model.deck_tree.query(xy,predicate='intersects').size:
                remainder = support_model.ground_clip(xy)
                if not remainder.is_empty and (prior_check is None or prior_check(geom)):
                    retained.append((props,remainder))
                    support_model.record(ident,role,'ground','clipped','수면과 중첩된 지상 부분 제외')
                    continue
            if floor == 'ground':
                retained.append((props,geom))
            elif floor is not None and supported is not None:
                supported.append((props,geom,floor))
                support_model.record(ident,role,floor,'assigned',reason)
            else:
                if floor is not None:
                    reason = '상판 위 연결·설치 근거 부족'
                support_model.record(ident,role,floor,'held',reason)
        return retained

    curb_source = [(p,g) for p,g in boundaries if need_walk and str(p.get('type'))=='4']
    curblines = [line for p,g in ground_items(curb_source,'보도 경계',at_grade) if at_grade(g)
                 for line in underpass.paths(force_2d(g))]
    rule_paint = any(map(want, ('centre','lane_lines','edge')))
    build_ramps = bool(want('underpass') and data.get('triangles') and not data.get('flat')
                       and not data.get('regional') and local is not None)
    deck_approaches = bool(support_model and support_model.decks_enabled and support_model.decks)
    if deck_approaches and not (want('guards') or need_walk or want('underpass')):
        boundaries = fetch('lt_l_c3vehicleprotectionsafety',True)
    if lane_network is None:
        network = fetch('lt_l_a2link',bool(curblines) or bool(hd_lines) or rule_paint or build_ramps or deck_approaches)
    else:
        network,issues=lane_network
        warnings.extend(issues)
    if rule_paint and any(w.startswith(('lt_l_a2link ','lt_l_b2surfacelinemark ','lt_l_c3vehicleprotectionsafety '))
                          for w in warnings[prior_warnings:]):
        rule_paint=False
        warnings.append('도로 경계·차로 자료 조회 불완전 · 추정 도색 생략')
    if deck_approaches and not any(w.startswith(('lt_l_a2link ','lt_l_c3vehicleprotectionsafety '))
                                   for w in warnings[prior_warnings:]):
        from jijeokdo.site3d import supports_bridge
        supports_bridge.attach(support_model,boundaries,network,roads,site,buildings,heights)
    lower,level_masks,approaches = underpass.scan(network,boundaries,detail,site,buildings,water)
    lower_tree=STRtree(level_masks)
    def below_street(g):
        if not lower or data.get('flat') or data.get('regional') or not g.has_z:
            return False
        coords=get_coordinates(g,include_z=True)
        delta=coords[:,2]-z0-heights(coords[:,:2])
        valid=np.isfinite(delta) & (coords[:,2]>-100)
        if not valid.any() or np.median(delta[valid])>=-2.:
            return False
        return bool(len(lower_tree.query(g.centroid,predicate='intersects')))
    def lower_feature(p,g):
        return underpass.underground(p,lower) or below_street(g)
    if lower and 'detail' in data:
        # The hidden median review lines are already draped on the upper TIN.
        # Match their XY to the corresponding unprojected C3 evidence.
        sunken=STRtree([force_2d(g) for p,g in boundaries if str(p.get('iscentral'))=='1' and below_street(g)])
        info=data['detail']
        def keep_median(line):
            geom=sh.LineString(np.asarray(line)[:,:2]+[X,Y])
            return not len(sunken.query(geom.interpolate(.5,normalized=True),predicate='dwithin',distance=.12))
        info['median']=[line for line in info.get('median',[]) if len(line)>1 and keep_median(line)]
    excluded = {str(p.get('id')) for p,g in hd_lines if lower_feature(p,g)}
    if support_model:
        for props,geom in [*hd_lines,*hd_marks]:
            if lower_feature(props,geom):
                ids = {str(props[k]) for k in ('r_linkid','l_linkid','linkid') if props.get(k)} & lower
                support = 'underpass:'+ids.pop() if len(ids)==1 else None
                support_model.record(props.get('id',''),'하부 도색',support,'held','지상 도색에 배치하지 않음')
    hd_lines = [(p,g) for p,g in hd_lines if not lower_feature(p,g)]
    hd_marks = [(p,g) for p,g in hd_marks if not lower_feature(p,g)]
    if build_ramps:
        # Only the model surface is cut. The interpolator still represents the upper road.
        underpass.build(data,approaches,site,water)
    if support_model:
        support_model.register_underpasses(lower,data.get('underpasses',[]),want('underpass'))
    holes=[Polygon(np.array(r['rim'])[:,:2]+[X,Y]) for r in data.get('underpasses',[])]
    opening=sh.union_all(holes)
    hd_lines = ground_items(hd_lines,'정밀 노면선',lambda g:not elevated(g),deck_lines)
    hd_marks = ground_items(hd_marks,'횡단보도',lambda g:not elevated(g))
    bumps = ground_items(bumps,'과속방지턱',lambda g:not elevated(g))
    ground_network = ground_items([(p,g) for p,g in network if str(p.get('roadtype'))=='1'],'지상 도로 링크',at_grade)
    ground_centres = ground_items(centre,'도로 중심선',at_grade)
    link_parts = [part for p,g in ground_network if at_grade(g) for part in underpass.paths(force_2d(g))]
    links = link_parts
    walk_features = [(dict(id=fid),p) for kind,fid,p,code in rows if kind=='보도' and str(code) not in ('3','4')]
    walks_hd = [part for p,g in ground_items(walk_features,'정밀 보도',at_grade,deck_walks if want('walk') else None)
                for part in sidewalks.polygons(force_2d(g),.0001)]
    walk_tree = STRtree(walks_hd) if walks_hd else None
    painted = [force_2d(g) for p,g in hd_lines if str(p.get('kind')) in ('501','503') and not elevated(g)]
    paint_tree = STRtree(painted) if painted else None
    houses = STRtree(buildings) if buildings else None
    near = site.buffer(NEAR_SITE)
    prepare(near)
    prepare(detail)

    walk_q, inferred, paint_log = [], [], []
    rims = []
    drawn = {k:0 for k in MARK_KEYS}
    report, stats = [], dict(stations=0,measured=0,hd_paint=0,hd_walk=0,rule_reduced=0)

    def rim(pts, inward, width, label, side):
        if len(pts)>=2:
            rims.append((np.array(pts,float),np.array(inward,float),np.full(len(pts),float(width)),
                         LIGHT_H[label],10. if side>0 else 25.))

    def close_run(chain, sw, label, side):
        """End a run of sidewalk quads: keep its curb for lights and trees."""
        if chain:
            rim([c[1] for c in chain]+[chain[-1][3]],[c[4] for c in chain]+[chain[-1][4]],sw,label,side)
            chain.clear()

    for props,g in ground_centres:
        try:
            bt = float(props.get('road_bt') or 0)
        except ValueError:
            bt = 0.
        limit = max(1.6*bt,bt+8) if bt>0 else 40.
        for part in get_parts(force_2d(g).intersection(area)):
            if part.geom_type!='LineString' or part.length<3*STEP:
                continue
            L = part.length
            s = np.arange(STEP/2,L,STEP)
            P = get_coordinates(line_interpolate_point(part,s))
            t = get_coordinates(line_interpolate_point(part,np.clip(s+1,0,L)))-get_coordinates(line_interpolate_point(part,np.clip(s-1,0,L)))
            t /= np.maximum(np.hypot(t[:,0],t[:,1]),1e-9)[:,None]
            n = np.column_stack([-t[:,1],t[:,0]])
            left = edges.cast(P,n,45.)
            right = edges.cast(P,-n,45.)
            W = left+right
            inside = contains_xy(roads,P[:,0],P[:,1])
            clear = area.boundary.distance(points(P))>EDGE_SKIP
            valid = inside&clear&np.isfinite(W)&(W<=limit)&(W>1.5)
            stats['stations'] += len(P)
            stats['measured'] += int(valid.sum())
            for a,b in blocks(valid):
                if b-a<3:
                    continue
                for r0,r1,label,width,Wb,cb in classify(left[a:b],right[a:b]):
                    idx = np.arange(a+r0,a+r1)
                    _,(wl,wr),has_centre,has_lanes,one = RULES[label]
                    if one:
                        score = []
                        for side,dist in ((1,left[idx]),(-1,right[idx])):
                            edge = P[idx]+n[idx]*(side*dist)[:,None]
                            touch = bool(site.distance(points(edge)).min()<3)
                            homes = 0
                            if houses is not None:
                                probe = points(P[idx]+n[idx]*(side*(dist+5))[:,None])
                                homes = len(np.unique(houses.query(probe,predicate='dwithin',distance=6)[1]))
                            score.append((touch,homes))
                        wl,wr = (1.5,0.) if score[0]>=score[1] else (0.,1.5)
                    replaced = 0
                    for side,sw,dist in ((1,wl,left),(-1,wr,right)):
                        if not sw:
                            continue
                        prev, chain = None, []
                        for i in idx:
                            d = dist[i]
                            ok = d>sw+.5
                            if ok and walk_tree is not None:
                                mid = Point(*(P[i]+n[i]*side*(d-sw/2)))
                                if not near.contains(mid) and len(walk_tree.query(mid,predicate='dwithin',distance=1.)):
                                    ok = False
                                    replaced += 1
                            if ok and prev is not None and prev[0]==i-1 and abs(prev[1]-d)<=1.2:
                                o0 = P[i-1]+n[i-1]*side*prev[1]
                                o1 = P[i]+n[i]*side*d
                                i0,i1 = o0-n[i-1]*side*sw,o1-n[i]*side*sw
                                quad = [tuple(o0),tuple(o1),tuple(i1),tuple(i0)] if side>0 else [tuple(o1),tuple(o0),tuple(i0),tuple(i1)]
                                walk_q.append(quad)
                                chain.append((o0,i0,o1,i1,n[i]*side))
                            else:
                                close_run(chain,sw,label,side)
                            prev = (i,d) if ok else None
                        close_run(chain,sw,label,side)
                    if has_centre and not (wl or wr):
                        # 6~9m: no sidewalk, so lights stand just inside one road edge.
                        pts, inward, prev = [], [], None
                        for i in idx:
                            if prev is not None and abs(prev-left[i])>1.2:
                                rim(pts,inward,0.,label,1)
                                pts, inward = [], []
                            pts.append(P[i]+n[i]*(left[i]-EDGE_POLE))
                            inward.append(n[i])
                            prev = left[i]
                        rim(pts,inward,0.,label,1)
                    stats['hd_walk'] += replaced
                    # Paint on the carriageway, one station short of each measured end.
                    keep = np.ones(len(idx),bool)
                    if r0==0:
                        keep[0] = False
                    if a+r1==b:
                        keep[-1] = False
                    keep &= np.hypot(P[idx,0]-X,P[idx,1]-Y)<=PAINT_RADIUS
                    if paint_tree is not None:
                        hits = np.unique(paint_tree.query(points(P[idx]),predicate='dwithin',distance=5.)[0])
                        keep[hits] = False
                        stats['hd_paint'] += len(hits)
                    mid = P[idx]+n[idx]*(cb+(wr-wl)/2)[:,None]
                    half = (Wb-wl-wr)/2
                    lanes = lane_count(float(np.median(half))) if has_lanes else 0
                    if has_lanes:
                        # Fit the complete run between the nearer yellow stripe
                        # and edge paint. Check both sides at each station.
                        raw_half = np.minimum(left[idx]-wl-cb-(wr-wl)/2,
                                              right[idx]-wr+cb+(wr-wl)/2)
                        room = np.minimum(half,raw_half)-.15-EDGE_IN
                        safe = lane_spacing.fit_count(lanes,room)
                        stats['rule_reduced'] += int(safe<lanes)
                        lanes = safe
                    for c0,c1 in blocks(keep) if rule_paint else ():
                        if c1-c0<2:
                            continue
                        seg,nn,hh = mid[c0:c1],n[idx][c0:c1],half[c0:c1]
                        if has_centre and want('centre'):
                            for off in ((-.15,.15) if has_lanes else (0.,)):
                                quads = ribbon(seg+nn*off,LINE_W)
                                inferred.extend(('centre',False,[q]) for q in quads)
                        if has_lanes:
                            for sgn in (1,-1):
                                for k in range(1,lanes) if want('lane_lines') else ():
                                    lateral = .15 + k*(hh-.15-EDGE_IN)/lanes
                                    for piece in dashes(seg+nn*(sgn*lateral)[:,None],DASH):
                                        quads = ribbon(piece,LINE_W)
                                        if quads:
                                            inferred.append(('lane_lines',True,quads))
                                if want('edge'):
                                    quads = ribbon(seg+nn*(sgn*(hh-EDGE_IN))[:,None],LINE_W)
                                    inferred.extend(('edge',False,[q]) for q in quads)
                    report.append([props.get('rn') or '',bt,round(width,2),label,round(len(idx)*STEP,1),
                                   wl,wr,'예' if has_centre else '',lanes,replaced,
                                   '예' if site.distance(points(P[idx])).min()<NEAR_SITE else ''])

    furnished = want('lights') or want('street_trees')
    carriage = unary_union([part for kind,fid,p,code in rows if kind=='차도' and str(code) not in ('3','4')
                            for part in (support_model.ground_parts(kind,fid,p,code) if support_model else [force_2d(p)])])
    curb_zone = carriage.buffer(.6) if not carriage.is_empty else None

    # Surveyed sidewalks away from the site, raised like the rule ones.
    tracks = sorted(((p,g) for p,g in hd_marks if str(p.get('kind'))=='5321' and detail.intersects(g)),
                    key=lambda item:str(item[0].get('id') or ''))
    non_ground = {str(p.get('id') or '') for p,g in tracks if elevated(g)}
    tracks,refs = corrections.apply(tracks,edits or {},(X,Y),warnings)
    def setting(p):
        return refs[str(p.get('id') or '')].get('edit',{})
    at_ground = [force_2d(g) for p,g in tracks if str(p.get('id') or '') not in non_ground and not setting(p).get('hide')]
    walk_parts = [part for poly in walks_hd for part in get_parts(poly.difference(near).intersection(area))
                  if part.geom_type=='Polygon' and part.area>=1]
    cycles = [force_2d(p) for kind,_,p,code in rows if kind=='자전거도로' and code!='3']
    layers,edge_log,extra_stats,islands = sidewalks.solve(walk_q,walk_parts,carriage,roads,site,buildings,
                                                curblines,links,at_ground,detail,area,cycles)
    stats.update(extra_stats)
    rule_parts,walk_parts,edge_parts = layers
    if holes:
        def cut(parts):
            return [q for g in parts for q in get_parts(g.difference(opening))
                    if q.geom_type=='Polygon' and q.area>.01]
        rule_parts,walk_parts,edge_parts = layers = [cut(parts) for parts in layers]
    if not water.is_empty:
        rule_parts,walk_parts,edge_parts = layers = [
            [part for shape in group for part in sidewalks.polygons(support_model.ground_clip(shape),.0001)]
            for group in layers]
    all_walks = rule_parts+walk_parts+edge_parts
    walk_index = STRtree(all_walks)
    island_index = STRtree(islands)
    if links:
        lane_zone = sh.union_all(sh.buffer(links,3.8,quad_segs=3))
        curb_zone = lane_zone if curb_zone is None else curb_zone.union(lane_zone)
    if furnished and curb_zone is not None:
        for part in walk_parts+edge_parts:
            if not detail.intersects(part) or len(island_index.query(part.representative_point(),predicate="within")):
                continue
            # Its curb is the outline next to a carriageway; widths by ray casting inward.
            inner = Edges(part)
            for line in get_parts(part.boundary.intersection(curb_zone)):
                if line.geom_type!='LineString' or line.length<4:
                    continue
                c = get_coordinates(segmentize(line,2.))
                tan = np.gradient(c,axis=0)
                tan /= np.maximum(np.hypot(tan[:,0],tan[:,1]),1e-9)[:,None]
                nrm = np.column_stack([-tan[:,1],tan[:,0]])
                probe = c+nrm*.3
                inward = np.where(contains_xy(part,probe[:,0],probe[:,1])[:,None],nrm,-nrm)
                width = np.nan_to_num(inner.cast(c+inward*.05,inward,15.),nan=0.)
                rims.append((c,inward,width,LIGHT_H_HD,10.))

    blocked = STRtree([*all_walks,site,*buildings,*holes,*([water] if not water.is_empty else [])])
    blocker_names = (['폭원 추정 보도']*len(rule_parts)+['정밀 보도']*len(walk_parts)+
                     ['경계 추정 보도']*len(edge_parts)+['사업대지']+['지상 또는 층수 미상 건물']*len(buildings)+
                     ['지하차도 진입부']*len(holes)+(['수면'] if not water.is_empty else []))
    below = STRtree([g for _,g in underground])
    ignored = []
    # Resolve all adjacent ground axes together, even when the user only
    # requests one colour. Keep the undrawn source coverage for rule masks.
    medians = [sh.LineString(np.asarray(line)[:,:2]+[X,Y])
               for line in data.get('detail',{}).get('median',[]) if len(line)>1]
    sources=hd_lines
    hd_lines,spacing,updates = lane_spacing.resolve(
        [(p,g) for p,g in hd_lines if not elevated(g)],medians,blocked.geometries)
    if local is not None:
        updates.update({ident:[] for ident in excluded})
        lane_spacing.update_review(data['detail'],updates,area,local)
    stats['lane_fits'] = sum(r[-1]=='중앙선·반대편 차선 정렬' for r in spacing)
    stats['lane_trims'] = len({r[0] for r in spacing if r[-1]!='중앙선·반대편 차선 정렬'})
    stops = STRtree([line for props,geom in hd_lines if str(props.get('kind'))=='530' and not elevated(geom)
                     for line in get_parts(force_2d(geom)) if line.geom_type=='LineString'])
    road = None
    if want('crosswalk') and (not roads.is_empty or not carriage.is_empty):
        road = roads.union(carriage).intersection(detail.buffer(1)).buffer(.35)
        prepare(road)

    # Surveyed paint, skipped on decks.
    hd_q = {'yellow':[],'white':[],'blue':[]}
    hd_stripes=[]
    hd_dashed=[]
    stop_q = []
    accepted, pending, audit = [], [], []
    for p,g in hd_lines:
        key_name = line_key(p.get('kind'))
        if not want(key_name) or elevated(g):
            continue
        kind,code = str(p.get('kind')),str(p.get('type') or '211').ljust(3,'1')
        color = COLORS.get(code[0],'white')
        width = STOP_W if kind=='530' else LINE_W
        for line in get_parts(force_2d(g).intersection(detail)):
            if line.geom_type!='LineString' or line.length<.3:
                continue
            pts = get_coordinates(segmentize(line,STEP))
            for off in ((-.15,.15) if code[1]=='2' else (0.,)):
                for piece in dashes(offset(pts,off),DASH if code[2]=='2' else None):
                    quads = ribbon(piece,width)
                    if not quads:
                        continue
                    if kind in ('503','506'):
                        hd_stripes.append((key_name,code[2]=='2',quads,color))
                    elif code[2]=='2' and kind not in ('530','525','502','531'):
                        hd_dashed.append((key_name,True,quads,color))
                    else:
                        (stop_q if kind=='530' else hd_q[color]).extend(quads)
                        drawn[key_name] += len(quads)
    crossings = []
    frames = zebra.paired_axes([force_2d(g) for _,g in tracks]) if want('crosswalk') else {}
    for track,(p,g) in enumerate(tracks):
        above = str(p.get('id') or '') in non_ground
        g = force_2d(g)
        if not above and not setting(p).get('hide'):
            crossings.append(g)
        if not want('crosswalk'):
            continue
        if setting(p).get('hide'):
            bars,method,status = [],'','사용자 숨김'
        elif above:
            bars,method,status = [],'','고가 또는 지형과 높이 불일치'
        elif road is None:
            bars,method,status = [],'','차도 자료 없음'
        else:
            manual = bool(setting(p))
            frame = None if manual else frames.get(track)
            if 'ends' in setting(p):
                frame = corrections.endpoint_frame(setting(p))
            bars,method,status = zebra.place(g,detail,blocked,None if manual else stops,road,accepted,
                                             frame,blocker_names)
            if manual:
                method = '수동 보정 · '+('두 끝점' if frame is not None else method)
        ignored.append([str(underground[j][0]) for j in below.query(g,predicate='intersects')])
        if bars:
            accepted.append(g)
            pending.append((len(audit),g,bars))
        audit.append([str(p.get('id','')),round(g.centroid.x,3),round(g.centroid.y,3),
                      p.get('updatedate',''),method,len(bars),status])
    medians.extend(force_2d(g) for p,g in hd_lines if str(p.get('kind'))=='501' and not elevated(g))
    missing = zebra.disconnected([(g,bars) for _,g,bars in pending],all_walks,road,medians)
    accepted,bar_shapes,groups = [],[],[]
    for i,(row,g,stripes) in enumerate(pending):
        if i in missing:
            audit[row][-2:] = [0,'보도·도로 끝 또는 다음 횡단 구간까지 연결 불명확']
        else:
            accepted.append(g)
            bar_shapes.extend(stripes)
            groups.append((audit[row][0],stripes))
    paths,approaches = junctions.landings(groups,all_walks)
    ramps = junctions.Ramps(paths if want('walk') and data.get('ramps',True) else [])
    stats['ramp_ends'] = len(ramps.paths.geometries)
    bars = len(bar_shapes)
    if want('crosswalk') and not accepted:
        incomplete = any(w.startswith('lt_c_b3surfacemark ') for w in warnings[prior_warnings:])
        missing = '조회 미완료' if incomplete else '범위 내 채택 가능한 원본 없음'
        warnings.append('횡단보도 · '+(missing if not audit else '모두 제외 · 횡단보도검토.csv 확인'))
    if rule_paint and not painted:
        warnings.append('정밀 중앙선·차선 없음 · 도로 폭으로 추정한 선만 사용 가능')

    def curbs(pairs):
        """Vertical faces from the ground up to the sidewalk top along edge pairs."""
        flat = lift3d([list(p) for p in pairs],heights,(X,Y),0.)
        return [[a,b,[b[0],b[1],round(b[2]+WALK_LIFT,3)],[a[0],a[1],round(a[2]+WALK_LIFT,3)]] for a,b in flat]

    def ground(rows, lift):
        """Model-relative [x, y, z] on the ground, plus ``lift`` where the row stands on a sidewalk."""
        if not rows:
            return []
        z = heights(np.array([r[:2] for r in rows],float))
        return [[round(r[0]-X,3),round(r[1]-Y,3),round(float(h)+(lift if r[-1] else 0.),3),*r[2:-1]]
                for r,h in zip(rows,z) if np.isfinite(h)]

    furniture = dict(bumps=[],guards=[],lights=[],trees=[])
    for p,g in bumps:
        for q in get_parts(force_2d(g)):
            if q.geom_type=='Polygon' and q.area>.01 and detail.contains(q) and not opening.intersects(q):
                furniture['bumps'].extend(lift3d(polygon_tris(q,2.),heights,(X,Y),.08))
    guard_source = [(p,g) for p,g in guards if str(p.get('iscentral'))!='1' and str(p.get('type'))!='4' and not below_street(g)]
    for p,g in ground_items(guard_source,'가드레일',lambda g:not elevated(g),deck_guards):
        if str(p.get('iscentral'))=='1' or str(p.get('type'))=='4' or elevated(g) or below_street(g):
            continue
        for line in get_parts(force_2d(g).intersection(detail).difference(opening)):
            if line.geom_type=='LineString' and line.length>.5:
                pts = get_coordinates(segmentize(line.simplify(.08),STEP))
                furniture['guards'].extend(lift3d([pts.tolist()],heights,(X,Y),0.))
    if furnished:
        lights,trees = furnish(rims,detail,houses,STRtree(crossings) if crossings else None,
                               want('lights'),want('street_trees'))
        def supported(items):
            if not items:
                return []
            xy = points(np.array([r[:2] for r in items]))
            inside = set(walk_index.query(xy,predicate='within')[0].tolist())
            island = set(island_index.query(xy,predicate="intersects")[0].tolist())
            ramp = set(ramps.paths.query(xy,predicate='dwithin',distance=2.65)[0].tolist())
            return [r for i,r in enumerate(items) if (i in inside)==r[-1] and i not in island
                    and i not in ramp and not site.covers(xy[i]) and not opening.covers(xy[i])
                    and not water.covers(xy[i])]
        lights,trees = supported(lights),supported(trees)
        if support_model:
            lights = support_model.furniture_clear(lights,2.,'가로등')
            trees = support_model.furniture_clear(trees,1.8,'가로수')
        lift = WALK_LIFT if want('walk') else 0.
        furniture['lights'] = [[x,y,z,round(a,1),h] for x,y,z,a,h in ground(lights,lift)]
        furniture['trees'] = ground(trees,lift)

    rule_mesh, hd_mesh, edge_mesh = [], [], []
    surface = None
    if data.get('triangles') and not data.get('flat') and (want('walk') or any(map(want,MARK_KEYS))):
        surface = WalkSurface(data)
    # An observed crossing takes precedence over both measured and inferred lane ribbons.
    protected = [*blocked.geometries,*[p.buffer(.10) for p in accepted]]
    stops_drawn = junctions.clip(stop_q,STRtree(protected),detail)
    if stop_q:
        limits = junctions.stop_limits(stops,accepted)
        stats['stop_approaches'] = len(limits)-sum(l.length>=1 for l in stops.geometries)
        protected.extend(limits)
    avoid = STRtree(protected)
    # Use all measured edges even when that colour is switched off. Keep
    # surface lane evidence on top of a covered underpass.
    borders=[sh.force_2d(g).buffer(.09) for p,g in hd_lines
             if str(p.get('kind')) in ('505','515','516')]
    borders.extend(sh.force_2d(g).buffer(.06) for p,g in boundaries if str(p.get('type')) in ('3','4'))
    border_tree=STRtree([*protected,*borders])
    extra_hd={color:[] for color in hd_q}
    for color in hd_q:
        for batch,obstacles in ((hd_stripes,border_tree),(hd_dashed,avoid)):
            items=[(k,d,q) for k,d,q,c in batch if c==color]
            shaped,counts=paint_guard.finish(items,obstacles,detail,LINE_W,paint_log,junctions.clip)
            for k,parts in shaped.items():
                extra_hd[color].extend(parts)
                drawn[k]+=counts[k]
    if inferred:
        changed=[(p,g) for p,g in hd_lines if str(p.get('id')) in updates]
        deck_blocks = [geom.difference(carriage) for geom in decks.geometries] if support_model else decks.geometries
        rules=paint_guard.restrictions(ground_network,sources+changed,ground_centres,boundaries,level_masks,deck_blocks)
        if not water.is_empty:
            rules.append(('수면',water))
        rules.extend(('중앙방호시설',g.buffer(.4)) for g in medians)
        inferred=paint_guard.guarded(inferred,rules,roads,paint_log)
    result,counts=paint_guard.finish(inferred,avoid,detail,LINE_W,paint_log,junctions.clip)
    for k,count in counts.items():
        drawn[k]+=count
    mark={'yellow':result['centre'],'white':result['lane_lines']+result['edge']}
    stats.update(underpass_links=len(lower),underpass_entries=len(holes),rejected_paint=len(paint_log),
                 short_dashes=sum(row[-1]=='짧은 점선' for row in paint_log),lower_marks=len(excluded))
    def paint(quads, extra=()):
        shapes = [*extra,*junctions.clip(quads,avoid,detail)]
        if surface is not None:
            return surface.mesh(shapes,[],MARK_LIFT)
        tris = [get_coordinates(t)[:3] for t in get_parts(constrained_delaunay_triangles(shapes))]
        return lift3d(tris,heights,(X,Y),MARK_LIFT)
    if want('walk'):
        def walk_mesh(parts,sides):
            parts,sides = ramps.split(parts,sides)
            if surface is not None:
                mesh = surface.mesh(parts,sides)
            else:
                tris = [t for part in parts for t in polygon_tris(part,STEP)]
                mesh = lift3d(tris,heights,(X,Y),WALK_LIFT)+curbs(sides)
            return ramps.lower(mesh,(X,Y))
        rule_mesh,hd_mesh,edge_mesh = [walk_mesh(ps,ss) for ps,ss in zip(layers,sidewalks.exposed(layers,STEP))]
    drawn['crosswalk'] = bars
    drawn['bumps'] = len(furniture['bumps'])
    mark_hd = {k:paint(hd_q[k],extra_hd[k]+(bar_shapes+stops_drawn if k=='white' else [])) for k in hd_q}
    supported_outputs = []

    def append_supported(target, faces, role, floor, color=None):
        if not faces:
            return
        item = dict(role=role,support=floor,start=len(target),count=len(faces))
        if color is not None:
            item['color'] = color
        target.extend(faces)
        supported_outputs.append(item)

    def supported_deck_marks(props,geometry):
        kind = str(props.get('kind'))
        style = str(props.get('type') or '211').ljust(3,'1')
        color = COLORS.get(style[0],'white')
        width = STOP_W if kind=='530' else LINE_W
        dashed = style[2]=='2' and kind not in ('530','525','502','531')
        for line in underpass.paths(force_2d(geometry).intersection(detail)):
            pts = get_coordinates(segmentize(line, STEP))
            for distance in ((-.15,.15) if style[1]=='2' else (0.,)):
                for piece in dashes(offset(pts,distance),DASH if dashed else None):
                    quads = ribbon(piece,width)
                    if quads:
                        yield color,width,dashed,quads

    if support_model:
        empty = STRtree([])
        for props,geom,floor in deck_lines:
            key_name = line_key(props.get('kind'))
            if not want(key_name):
                continue
            deck = support_model.decks[floor]
            for color,width,dashed,quads in supported_deck_marks(props,geom):
                pieces, counts = paint_guard.finish([(key_name,dashed,quads)],empty,deck.footprint,width,paint_log,junctions.clip)
                drawn[key_name] += counts[key_name]
                append_supported(mark_hd[color],deck.mesh(pieces[key_name],MARK_LIFT),'mark_hd',floor,color)
        for _,geom,floor in deck_walks:
            deck = support_model.decks[floor]
            faces = deck.mesh(sidewalks.polygons(force_2d(geom).intersection(detail),.001),WALK_LIFT)
            append_supported(hd_mesh,faces,'walk_hd',floor)
        for _,geom,floor in deck_guards:
            deck = support_model.decks[floor]
            for line in underpass.paths(force_2d(geom).intersection(detail)):
                append_supported(furniture['guards'],deck.path(line,STEP),'guards',floor)
    data['streets'] = dict(
        marking_pieces=drawn, lane_audit=spacing, paint_audit=paint_log,
        walk_rule=rule_mesh, walk_hd=hd_mesh, walk_edge=edge_mesh,
        crossing_audit=audit, underground_hits=ignored, edge_audit=edge_log, approaches=approaches,
        references=refs if want('crosswalk') else {},
        bars_xy={key:[(get_coordinates(p)[:4]-[X,Y]).round(3).tolist() for p in shapes]
                 for key,shapes in groups},
        mark_rule={k:paint([],v) for k,v in mark.items()},
        mark_hd=mark_hd, supported_outputs=supported_outputs,
        furniture=furniture, report=report,
        stats=dict(stats,centrelines=len(centre),hd_lines=sum(want(line_key(p.get('kind'))) for p,_ in hd_lines),
                   hd_marks=len(accepted),crossing_sources=len(audit),
                   bumps=len(bumps),guards=len(furniture['guards']),strips=len(strips),
                   rule_walk_m=round(len(walk_q)*STEP,1),crosswalk_bars=bars,
                   lights=len(furniture['lights']),trees=len(furniture['trees'])))
    return strips

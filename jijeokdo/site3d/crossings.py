"""Reconstruct paint within each B3 crossing, preserving intact zebra bars."""
import numpy as np
import shapely as sh
from shapely.geometry import Polygon, LineString

PITCH = .90
WIDTH = .45
# Location tolerance for reconstructed curbs (4 m station spacing) and the
# maximum unpainted span across a mapped dividing line, in metres.
LANDING = 5.25
DIVIDED_GAP = 9.


def axes(part, stops):
    corners = sh.get_coordinates(part.minimum_rotated_rectangle)
    sides = np.diff(corners,axis=0)[:2]
    lengths = np.linalg.norm(sides,axis=1)
    k = int(lengths.argmax())
    u = sides[k]/lengths[k]
    reason = '외곽 장축'
    # Stop lines run across traffic, in the pedestrian direction. Use only
    # a nearby line parallel to an axis, never a distant intersection arm.
    if stops is not None:
        choices = []
        for i in stops.query(part,predicate='dwithin',distance=5):
            line = stops.geometries[i]
            coords = sh.get_coordinates(line)
            delta = coords[-1]-coords[0]
            length = np.linalg.norm(delta)
            if length<1.8 or length<line.length*.95:
                continue
            direction = delta/length
            dot = abs(direction@u)
            if dot>.985 or (lengths[k]<1.35*lengths[1-k] and dot<.15):
                choices.append((line.distance(part),direction))
        if choices:
            u = min(choices,key=lambda x:x[0])[1]
            reason = '인접 정지선'
    v = np.array([-u[1],u[0]])
    return np.array([u,v]),reason


def paired_axes(polygons):
    """Mutual, side-by-side crossings share direction and a single 0.9 m grid."""
    tree = sh.STRtree(polygons)
    valid = {}
    for i,poly in enumerate(polygons):
        parts = sh.get_parts(poly)
        if len(parts)!=1 or not poly.is_valid or poly.area<4:
            continue
        basis,_ = axes(parts[0],None)
        size = np.ptp(sh.get_coordinates(poly)@basis.T,axis=0)
        if size[0]>1.4*size[1] and 1.2<size[1]<6:
            valid[i] = (basis,size,np.array(poly.centroid.coords[0]))
    partners = {}
    for i,(basis,size,mid) in valid.items():
        options = []
        for j in tree.query(polygons[i],predicate='dwithin',distance=1.1):
            if j==i or j not in valid:
                continue
            other,dims,c = valid[j]
            along,across = np.abs(basis@(mid-c))
            if (abs(basis[0]@other[0])>.994 and along<.3*min(size[0],dims[0]) and
                    .36*(size[1]+dims[1])<across<.5*(size[1]+dims[1])+1.1):
                options.append((along+across,int(j)))
        if options:
            partners[i] = min(options)[1]
    frames = {}
    for i,j in partners.items():
        if j<=i or partners.get(j)!=i:
            continue
        a,_,mid = valid[i]
        b,_,c = valid[j]
        u = a[0]+np.sign(a[0]@b[0])*b[0]
        u /= np.linalg.norm(u)
        frames[i] = frames[j] = (np.array([u,[-u[1],u[0]]]),(mid+c)/2)
    return frames


def stripes(poly, stops=None, frame=None):
    parts = [p for p in sh.get_parts(poly) if p.geom_type=='Polygon' and p.area>.05]
    result = []
    for p in parts:
        if not p.is_valid or p.interiors:
            continue
        rect = p.minimum_rotated_rectangle
        if rect.geom_type!='Polygon':
            continue
        coords = sh.get_coordinates(rect)
        widths = np.linalg.norm(np.diff(coords,axis=0),axis=1)
        if widths.min()<.85:
            if p.area>=.90*rect.area and .2<=widths.min()<=.8 and 1<=widths.max()<=12:
                result.append(('개별 막대',[rect]))
            continue
        if frame is None:
            basis,method = axes(p,stops)
            origin = np.array(p.centroid.coords[0])
        else:
            basis,origin = frame
            method = '평행 쌍 공통 간격'
        local = Polygon((sh.get_coordinates(p)-origin)@basis.T)
        l,b,r,t = local.bounds
        if r-l<2 or t-b<1 or t-b>14 or p.area<.52*rect.area:
            continue
        # Intersect both edges and the middle of each stripe. A skewed or
        # tapered outline may shift the stripe ends without cutting a wedge.
        count = int(np.floor((r-l+.15)/PITCH))
        centers = (r+l)/2+(np.arange(count)-(count-1)/2)*PITCH
        if frame is not None:
            centers = np.arange(np.ceil((l+WIDTH/2)/PITCH),np.floor((r-WIDTH/2)/PITCH)+1)*PITCH
        candidates = []
        for x in centers:
            cuts = [local.intersection(LineString([(q,b-1),(q,t+1)]))
                    for q in (x-WIDTH/2,x,x+WIDTH/2)]
            if any(c.geom_type!='LineString' or c.is_empty for c in cuts):
                continue
            lo,hi = max(c.bounds[1] for c in cuts),min(c.bounds[3] for c in cuts)
            if hi-lo>=1:
                candidates.append((x,lo,hi))
        if not candidates:
            continue
        typical = float(np.median([hi-lo for _,lo,hi in candidates]))
        bars = []
        for x,lo,hi in candidates:
            if not .78*typical<=hi-lo<=1.22*typical or hi-lo>12:
                continue
            h = min(hi-lo,typical)/2
            y = (lo+hi)/2
            xy = np.array([[x-WIDTH/2,y-h],[x+WIDTH/2,y-h],[x+WIDTH/2,y+h],[x-WIDTH/2,y+h]])
            bar = Polygon(xy@basis+origin)
            if bar.intersection(p).area>=.995*bar.area:
                bars.append(bar)
        if bars:
            result.append((method,bars))
    return result


def disconnected(groups,walks,road,medians=()):
    """Reject dangling stripes where adjacent sidewalk information is available.

    An end can meet a sidewalk, a road boundary, or the next B3 section along
    the same route. A parallel strip beside it does not complete that route.
    """
    if not walks or not groups:
        return set()
    curbs = sh.STRtree(walks)
    islands = sh.STRtree(medians)
    outlines = sh.STRtree([g for g,_ in groups])
    banks = road.boundary
    missing = set()
    neighbours = {}
    for i,(g,bars) in enumerate(groups):
        if not len(curbs.query(g,predicate='dwithin',distance=7)):
            continue
        first,last = [np.array(bar.centroid.coords[0]) for bar in (bars[0],bars[-1])]
        span = np.linalg.norm(first-last)
        if span<1:
            continue
        for pos,d,bar in [(first,(first-last)/span,bars[0]),(last,(last-first)/span,bars[-1])]:
            end = sh.Point(pos)
            # A short crossing must not use the same curb behind it twice.
            path = LineString([pos+d*.2,pos+d*LANDING])
            if (len(curbs.query(path,predicate='dwithin',distance=.65))
                    or LineString([pos,pos+d*3]).intersects(banks)):
                continue
            # On wide roads a refuge can split one route into two surveyed
            # pieces. Never fill the gap. Require aligned ends across it.
            def connects(j):
                other,run = groups[j]
                if i==j or (np.array(other.centroid.coords[0])-pos)@d<=1:
                    return False
                if other.distance(end)<=2.25:
                    return True
                if not len(islands.query(bar,predicate='dwithin',distance=6)):
                    return False
                direction = np.array(run[-1].centroid.coords[0])-np.array(run[0].centroid.coords[0])
                if abs(direction@d)<.98*np.linalg.norm(direction):
                    return False
                return any(abs((np.array(q.centroid.coords[0])-pos)@[-d[1],d[0]])<2
                           for q in (run[0],run[-1]))
            choices = {j for j in outlines.query(end,predicate='dwithin',distance=DIVIDED_GAP) if connects(j)}
            if not choices:
                missing.add(i)
                break
            neighbours.setdefault(i,[]).append(choices)
    # An excluded segment cannot serve as the landing for the next segment.
    while True:
        rejected = {i for i,ends in neighbours.items() if i not in missing and any(not (s-missing) for s in ends)}
        if not rejected:
            return missing
        missing.update(rejected)


def place(poly, detail, blocked, stops, road, existing, frame=None, blocker_names=None):
    if not poly.is_valid or poly.is_empty:
        return [],'','외곽 오류'
    if not detail.covers(poly):
        return [],'','표시 범위 경계'
    if any(poly.intersection(p).area>.15*min(poly.area,p.area) for p in existing if poly.intersects(p)):
        return [],'','중복 또는 다른 횡단보도와 중첩'
    groups = stripes(poly,stops,frame)
    result,methods = [],set()
    issue = '막대 수 부족'
    for method,bars in groups:
        good = []
        for bar in bars:
            hit = [i for i in blocked.query(bar,predicate='intersects')
                   if bar.intersection(blocked.geometries[i]).area>1e-6]
            if hit:
                issue = (' / '.join(sorted({blocker_names[i] for i in hit}))+' 충돌'
                         if blocker_names is not None else '보도·건물·대지 충돌')
                continue
            if road is not None and not road.covers(bar):
                issue = '차도 범위 이탈'
                continue
            good.append(bar)
        if method!='개별 막대':
            if len(good)<3 or len(good)<len(bars)*.65:
                continue
            if any(a.distance(b)>.55 for a,b in zip(good,good[1:])):
                issue = '중간 단절 · '+issue
                continue
        result.extend(good)
        methods.add(method)
    if len(result)<3:
        return [],'',issue if groups else '방향·폭 판정 불가'
    return result,', '.join(sorted(methods)),'생성'

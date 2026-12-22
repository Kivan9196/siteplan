"""Separate depressed road approaches from adjoining surface streets (EPSG:5186).

Only create an opening where an A2 lower road, both C3 side rails and their
mutual height difference agree. Site and volume calculations stay untouched.
"""
from dataclasses import dataclass
from itertools import combinations
import math
import numpy as np
import shapely as sh
from shapely.geometry import Polygon, LineString, Point
from shapely.affinity import translate


@dataclass
class Approach:
    key: str
    area: Polygon
    corners: np.ndarray   # outer left/right, inner right/left
    axis: LineString
    depth: float


def paths(g):
    g=sh.line_merge(g) if g.geom_type=='MultiLineString' else g
    for line in sh.get_parts(g):
        if line.geom_type=='LineString' and line.length>1.e-5:
            yield line


def _rails(axis, rails):
    """Collect parallel sides starting near this end, independent of digitising direction."""
    start=np.asarray(axis.coords[0][:2])
    vec=np.array(axis.interpolate(min(axis.length,50)).coords[0][:2])-start
    if np.linalg.norm(vec)<12:
        return
    along=vec/np.linalg.norm(vec)
    normal=np.array([-along[1],along[0]])
    for ix in rails.query(Point(start),predicate='dwithin',distance=24):
        line=rails.geometries[ix]
        xy=sh.get_coordinates(line,include_z=True)
        if not np.isfinite(xy).all() or np.any(xy[:,2] == -9999):
            continue
        stations=(xy[:,:2]-start)@along
        if stations[-1]<stations[0]:
            xy=xy[::-1]
            stations=stations[::-1]
        a,b=stations[0],stations[-1]
        if abs(a)>16 or not 14<b-a<200 or b-a<.94*line.length or b>axis.length*.72:
            continue
        offset=(xy[:,:2]-start)@normal
        if np.ptp(offset)>4.5 or abs(offset[0])>23:
            continue
        # Ignore a rail that bows away from its chord.
        chord=LineString(xy[[0,-1],:2])
        if np.max(sh.distance(chord,sh.points(xy[:,:2])))>1.4:
            continue
        yield (a,b,offset[0],xy[0],xy[-1])


def _pair(axis, left, right, detail):
    a,b,u,l0,l1=left
    c,d,v,r0,r1=right
    if not (u>0>v and 4.5<u-v<27 and abs(a-c)<6 and abs(b-d)<8):
        return
    if abs(l0[2]-r0[2])>1 or abs(l1[2]-r1[2])>1.3:
        return
    if abs((l0[2]+r0[2])*.5-axis.coords[0][2])>1.25:
        return
    s=axis.project(Point((l1[:2]+r1[:2])*.5))
    z=axis.interpolate(s).z
    depth=float((l1[2]+r1[2])*.5-z)
    if s<12 or not 1.8<=depth<=10 or depth/s>.13:
        return
    ends=np.array([l1[:2],r1[:2]])
    starts=np.array([l0[:2],r0[:2]])
    # Leave a small ledge below the rail. Keep the circular model boundary intact.
    def inset(pair):
        return pair+(pair[::-1]-pair)*(.32/np.linalg.norm(pair[0]-pair[1]))
    if np.linalg.norm(ends[0]-ends[1])<4.5:
        return
    starts,ends=inset(starts),inset(ends)
    if abs(np.linalg.norm(ends[0]-ends[1])-np.linalg.norm(starts[0]-starts[1]))>3.0:
        return
    for f in np.arange(0,.36,.025):
        corners=np.vstack([starts+(ends-starts)*f,ends[::-1]])
        shape=Polygon(corners)
        if shape.is_valid and detail.contains(shape.buffer(.6)):
            if shape.intersection(sh.force_2d(axis)).length>=.50*s:
                return shape,corners,depth
            return


def scan(links, boundaries, detail, site, buildings, water=None):
    rails=sh.STRtree([l for p,g in boundaries if str(p.get('type'))=='3'
                     for l in paths(g) if l.has_z and l.length>=14])
    hazards=sh.STRtree([site,*buildings] if water is None else [site,*buildings,water])
    lower=set()
    masks=[]
    approaches=[]
    for p,g in sorted(links,key=lambda row:str(row[0].get('id'))):
        if str(p.get('roadtype'))!='4':
            continue
        key=str(p.get('id') or '')
        if key:
            lower.add(key)
        masks.append(sh.force_2d(g).buffer(12))
        for line in paths(g):
            if not line.has_z or not np.isfinite(sh.get_coordinates(line,include_z=True)).all():
                continue
            for axis in (line,sh.reverse(line)):
                sides=sorted(_rails(axis,rails),key=lambda item:item[2],reverse=True)
                pairs=[]
                for l,r in combinations(sides,2):
                    result=_pair(axis,l,r,detail)
                    if result:
                        pairs.append(result)
                if len(pairs)!=1:
                    continue
                shape,corners,depth=pairs[0]
                masks.append(shape.buffer(1.0))
                if len(hazards.query(shape,predicate='dwithin',distance=1.0)):
                    continue
                if any(shape.distance(k.area)<.5 for k in approaches):
                    continue
                approaches.append(Approach(key,shape,corners,axis,depth))
    return lower,masks,approaches


def underground(p,lower):
    ids={str(p[k]) for k in ('r_linkid','l_linkid','linkid') if p.get(k)}
    return bool(ids) and ids<=lower


def _cut(data,approach):
    """Split only touched triangles. Reject slivers before changing any TIN node."""
    origin=np.array(data['origin'][:2])
    outline=translate(approach.area,*-origin)
    nodes=data['nodes']
    added=[]
    faces=[]
    rim=set()
    index={tuple(pt[:2]):i for i,pt in enumerate(nodes)}
    original=np.array(nodes)
    tiles=sh.polygons(original[data['triangles'],:2])
    affected=set(np.where(sh.intersects(tiles,outline))[0])
    removed=0.
    for i,ids in enumerate(data['triangles']):
        if i not in affected:
            faces.append(ids)
            continue
        poly=tiles[i]
        rest=poly.difference(outline)
        removed+=poly.area-rest.area
        abc=original[ids]
        mapping=np.linalg.solve(np.column_stack([abc[:,:2],np.ones(3)]),abc[:,2:])
        for tri in sh.get_parts(sh.constrained_delaunay_triangles(rest)):
            row=[]
            for x,y in list(tri.exterior.coords)[:3]:
                on=outline.boundary.distance(Point(x,y))<1.e-7
                key=(round(x,5),round(y,5))
                if key not in index:
                    index[key]=len(nodes)+len(added)
                    added.append([*key,*([*key,1.]@mapping).tolist()])
                row.append(index[key])
                if on:
                    rim.add(row[-1])
            if len(set(row))!=3 or tri.area<.00002 or tri.minimum_clearance<.001:
                return
            faces.append(row)
    if abs(removed-outline.area)>.001 or len(rim)<4:
        return
    all_nodes=nodes+added
    by_station=sorted(rim,key=lambda k:outline.exterior.project(Point(all_nodes[k][:2])))
    edge=np.array([all_nodes[k][:3] for k in by_station])
    if abs(Polygon(edge).area-outline.area)>.01:
        return
    # Preserve the road crossfall at the entry. Transition to the measured
    # depth relative to the model surface, never transplant a vertical datum.
    c=approach.corners-origin
    start=LineString(c[:2])
    lip=LineString(c[2:])
    def bottom(p):
        a=start.distance(Point(p[:2]))
        b=lip.distance(Point(p[:2]))
        t=a/(a+b)
        if a<.0001:
            t=0.
        return [*p[:2],p[2]-approach.depth*t]
    low=np.array([bottom(pt) for pt in edge])
    base=[]
    walls=[]
    shade=[]
    for i in range(len(edge)):
        j=(i+1)%len(edge)
        dest=shade if lip.distance(Point((edge[i,:2]+edge[j,:2])*.5))<.0001 else walls
        for tri in ([edge[i],edge[j],low[i]],[low[i],edge[j],low[j]]):
            if np.linalg.norm(np.cross(tri[1]-tri[0],tri[2]-tri[0]))>1.e-6:
                dest.append(np.array(tri).tolist())
    # Reuse boundary heights and interpolate the surveyed longitudinal profile
    # through internal stations, avoiding triangles spanning the entire ramp.
    from scipy.spatial import Delaunay
    points=low.tolist()
    # The TIN is quantized to 10 micrometres. Triangulating its rounded
    # rim as a convex hull creates hairline triangles outside the walls.
    # Use a rectangular parameter space for connectivity only, then restore
    # the shared XYZ vertices and reject any folded or missing faces.
    height_axis=approach.axis
    width=np.linalg.norm(c[1]-c[0])
    length=np.linalg.norm(c[2]-c[1])
    rect=np.array([[0.,0.],[width,0.],[width,length],[0.,length]])
    rect_edges=[LineString([rect[i-1],rect[i]]) for i in range(4)]
    sides=[LineString([c[i-1],c[i]]) for i in range(4)]
    uv=[]
    for pt in edge:
        near=np.linalg.norm(c-pt[:2],axis=1)
        if near.min()<.0001:
            uv.append(rect[near.argmin()])
        else:
            p=Point(pt[:2])
            i=min(range(4),key=lambda j:sides[j].distance(p))
            uv.append(rect_edges[i].interpolate(sides[i].project(p,normalized=True),normalized=True).coords[0])
    proj=LineString(np.vstack([edge,edge[0]]))
    for t in np.arange(.1,1.,.1):
        a,b=c[:2]*(1-t)+c[3:1:-1]*t
        mid=(a+b)*.5
        pos=height_axis.project(Point(mid+origin))
        z=height_axis.interpolate(pos).z-data['origin'][2]
        # Keep centre elevation within the side profile to avoid spikes
        # where a terrain contour and an HD survey use different vertical bases.
        side_z=[]
        for x,y in (a,b):
            side_z.append(proj.interpolate(proj.project(Point(x,y))).z-approach.depth*t)
        avg=np.mean(side_z)
        points.append([*mid,float(np.clip(z,avg-.18,avg+.18))])
        uv.append([width*.5,length*t])
    points=np.array(points)
    mesh=Delaunay(np.array(uv))
    if len(mesh.simplices)!=len(edge)+16:
        return
    for ids in mesh.simplices:
        tri=points[ids]
        if not sh.is_ccw(sh.LinearRing(tri[:,:2])) or Polygon(tri).area<.00005:
            return
        base.append(tri.tolist())
    for tri in base+walls+shade:
        a,b,d=np.array(tri)
        if min(np.linalg.norm(a-b),np.linalg.norm(b-d),np.linalg.norm(d-a))<.004 or np.linalg.norm(np.cross(b-a,d-a))<.00005:
            return
    if not shade or abs(sum(Polygon(tri).area for tri in base)-outline.area)>.01:
        return
    nodes.extend(added)
    data['triangles']=faces
    return dict(key=approach.key,supportId=f'underpass:{approach.key}' if approach.key else 'underpass:unidentified',
                depth=round(approach.depth,3),rim=edge.tolist(),
                floor=base,walls=walls,portal=shade)


def _connect(data, first, last, a, b, site):
    """Continue a straight, surveyed lower link only between its own two mouths."""
    x,y,z=data['origin']
    offset=np.array([x,y])
    c0=a.corners[2:]
    c1=b.corners[2:][::-1]
    start,end=c0.mean(axis=0),c1.mean(axis=0)
    length=np.linalg.norm(end-start)
    corridor=Polygon([*c0,*c1[::-1]])
    if (not corridor.is_valid or not 10<length<600 or corridor.intersects(site)
            or not a.axis.equals(b.axis) or a.axis.intersection(corridor).length<.96*length):
        return False
    u=(end-start)/length
    for c in (c0,c1):
        if abs(u@(c[1]-c[0]))>.3*np.linalg.norm(c[1]-c[0]):
            return False
    samples=[]
    lips=[]
    for entry,corner in ((first,c0),(last,c1)):
        lip=LineString(corner-offset)
        edge=np.array(entry['rim'])
        row=sorted([(lip.project(Point(p[:2]),normalized=True),p) for p in edge
                    if lip.distance(Point(p[:2]))<.0001],key=lambda r:r[0])
        if len(row)<2 or row[0][0]>.001 or row[-1][0]<.999:
            return False
        lips.append(row)
        samples.append(np.mean([p[2] for _,p in row])-entry['depth'])
    # Blend the survey to the model datum at both ends, retaining vertical clearance.
    axis=a.axis
    pos0,pos1=(axis.project(Point(pt)) for pt in (start,end))
    delta=[target-(axis.interpolate(pos).z-z) for target,pos in zip(samples,(pos0,pos1))]
    # Refuse to model a roof that could protrude above the upper street.
    from scipy.interpolate import LinearNDInterpolator
    nodes=np.array(data['nodes'])
    terrain=LinearNDInterpolator(nodes[:,:2],nodes[:,2])
    if max(map(abs,delta))>2.5:
        return False
    floor=[]
    lining=[]
    prev=None
    sections=math.ceil(length/6.)
    widths=[np.linalg.norm(c[0]-c[1]) for c in (c0,c1)]
    if abs(widths[0]-widths[1])>3.:
        return False
    for i,t in enumerate(np.linspace(0,1,sections+1)):
        if i==0 or i==sections:
            k=int(i==sections)
            depth=(first,last)[k]['depth']
            row=[(v,p-[0,0,depth],p-[0,0,.45]) for v,p in lips[k]]
        else:
            edges=(1-t)*c0+t*c1
            pos=(1-t)*pos0+t*pos1
            base=axis.interpolate(pos).z-z+(1-t)*delta[0]+t*delta[1]
            row=[]
            roof=float(np.min(terrain(np.linspace(*edges,7)-offset)))-.6
            for v,pt in enumerate(edges):
                if not np.isfinite(roof) or roof-base<1.4:
                    return False
                row.append((float(v),np.array([*(pt-offset),base]),np.array([*(pt-offset),roof])))
        if prev:
            # Stitch rows of unequal vertex counts without splitting the TIN rim.
            j=k=0
            while j+1<len(prev) or k+1<len(row):
                v,w=prev[j],row[k]
                if k+1==len(row) or (j+1<len(prev) and prev[j+1][0]<row[k+1][0]):
                    j+=1
                    p=prev[j]
                else:
                    k+=1
                    p=row[k]
                floor.append([v[1].tolist(),w[1].tolist(),p[1].tolist()])
                lining.append([p[2].tolist(),w[2].tolist(),v[2].tolist()])
            for h in (0,-1):
                _,f0,r0=prev[h]
                _,f1,r1=row[h]
                lining.extend([np.array(tri).tolist() for tri in ((f0,f1,r0),(f1,r1,r0))])
        prev=row
    if abs(sum(Polygon(tri).area for tri in floor)-corridor.area)>.02:
        return False
    for entry,row in zip((first,last),lips):
        entry['portal']=[]
        for (_,p),(_,q) in zip(row,row[1:]):
            f,g=p-[0,0,.45],q-[0,0,.45]
            entry['portal'].extend([np.array(tri).tolist() for tri in ((p,q,f),(q,g,f))])
        entry['through']=True
    first['tunnel']=floor
    first['lining']=lining
    return True


def build(data, approaches, site, water=None):
    from . import grading
    ramps=[]
    by_link={}
    for approach in approaches:
        ramp=_cut(data,approach)
        if ramp:
            ramps.append(ramp)
            if approach.key:
                by_link.setdefault(approach.key,[]).append((ramp,approach))
    for pair in by_link.values():
        if len(pair)==2:
            (r0,a),(r1,b)=pair
            blocked = site if water is None else site.union(water)
            _connect(data,r0,r1,a,b,blocked)
    if ramps:
        # Update the planned outer surface too. Reuse the clipped site's cuts,
        # fill calculations, slopes, and retaining wall from before the opening.
        tmp=dict(data)
        grading.clip_terrain(tmp,site)
        data['grading']['outside']=tmp['grading']['outside']
    data['underpasses']=ramps
    return ramps

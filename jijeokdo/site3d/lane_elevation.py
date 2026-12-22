"""Check initially interpolated grid elevations against neighbouring ground links.

Never alter the location, the connectivity or a source elevation of the TIN.
Coordinates are national grid metres in the lane records, local metres in nodes.
"""
from collections import Counter
import math

import numpy as np
import shapely as sh
from shapely.geometry import Point, Polygon

MAX_CHANGE = .20
MAX_GRADE = .12


def _sample(line, q):
    s = line.project(q)
    if min(s,line.length-s)<1.5:
        return
    a,p,b = [line.interpolate(s+off) for off in (-1,0,1)]
    if not (p.has_z and a.has_z and b.has_z and all(math.isfinite(pt.z) for pt in (a,p,b))):
        return
    if a.distance(b)<1.95 or max(abs(p.z-a.z),abs(p.z-b.z))>.10:
        return
    return p,(b.x-a.x,b.y-a.y)


def between(first, second, point):
    """Interpolate across two locally parallel, mutually linked lanes, never beyond them."""
    left,right = _sample(first,point),_sample(second,point)
    if not left or not right:
        return
    a,(dx,dy) = left
    b,(ex,ey) = right
    width = a.distance(b)
    da,db = a.distance(point),b.distance(point)
    if (not 2.5<=width<=4.5 or max(da,db)>width or da+db-width>.01 or dx*ex+dy*ey<3.8
            or abs(a.z-b.z)>.045*width or abs((a.x-b.x)*dx+(a.y-b.y)*dy)>.20*width):
        return
    return (db*a.z+da*b.z)/(da+db)


def refine(nodes, fill, triangles, origin, network, roads, site, obstacles):
    """Return logged proposals; the caller commits only after all checks succeed."""
    rejected = Counter()
    report = dict(source='브이월드 정밀도로지도 A2_LINK · 인접 지상 차로 표고 보간',
                  eligible=len(fill), candidates=0, applied=0, changes=[], held={})
    if not fill or not network or not roads:
        return report
    lanes,skip = {},[]
    for p,g in network:
        ident = str(p.get('id') or '')
        if str(p.get('roadtype'))!='1':
            skip.append(sh.force_2d(g))
            continue
        if not ident or str(p.get('linktype'))!='6':
            continue
        if g.geom_type=='MultiLineString' and len(g.geoms)==1:
            g=g.geoms[0]
        if ident in lanes:
            lanes[ident]=None
        elif g.geom_type=='LineString' and g.is_simple and g.has_z and g.length>=5:
            lanes[ident]=(p,g)
    pairs={}
    for ident,row in lanes.items():
        if not row:
            continue
        p,line=row
        right=str(p.get('r_linkid') or '')
        neighbour=lanes.get(right)
        if not neighbour or right==ident or str(neighbour[0].get('l_linkid'))!=ident:
            continue
        if not p.get('updatedate') or p['updatedate']!=neighbour[0].get('updatedate'):
            continue
        pairs[ident,right]=(line,neighbour[1])
    if not pairs:
        return report
    ids=list(pairs)
    search=sh.STRtree([pairs[k][0] for k in ids])
    road=sh.STRtree(roads)
    blocking=sh.STRtree([*obstacles,site,*skip])
    points=np.array(nodes,dtype=float)[:,:3]
    triangles=np.asarray(triangles,dtype=int)
    x,y,z=origin
    possible=[]
    for idx in sorted(fill):
        px,py,h=nodes[idx][:3]
        q=Point(x+px,y+py)
        nearby=search.query(q,predicate='dwithin',distance=4.55)
        if not len(nearby):
            continue
        report['candidates']+=1
        if not len(road.query(q,predicate='within')) or len(blocking.query(q,predicate='dwithin',distance=6)):
            rejected['도로 밖·대지·건물·물가·입체도로 인접']+=1
            continue
        hits=[]
        for i in nearby:
            value=between(*pairs[ids[i]],q)
            if value is not None:
                hits.append((ids[i],value))
        if len(hits)!=1:
            rejected['유일한 인접 차로 단면 없음']+=1
            continue
        pair,el=hits[0]
        dz=el-z-h
        if not .001<=abs(dz)<=MAX_CHANGE:
            rejected['변화 미미 또는 표고 차이 20cm 초과']+=1
            continue
        possible.append((abs(dz),idx,pair,el))
    incident={i:[] for _,i,_,_ in possible}
    if incident:
        for face in triangles:
            for i in face:
                if i in incident:
                    incident[i].append(face)
    for _,idx,pair,el in sorted(possible):
        # Validate all incident triangles, including edits to adjacent nodes.
        ok=bool(incident[idx])
        target=round(el-z,4)
        for tri in incident[idx]:
            xyz=points[tri].copy()
            xy=xyz[1:,:2]-xyz[0,:2]
            if abs(np.linalg.det(xy))<.0001:
                ok=False
                break
            poly=Polygon(xyz[:,:2]+[x,y])
            if (not len(road.query(poly,predicate='covered_by')) or
                    len(blocking.query(poly,predicate='dwithin',distance=1.0))):
                ok=False
                break
            xyz[tri==idx,2]=target
            gradient=np.linalg.solve(xy,xyz[1:,2]-xyz[0,2])
            if np.linalg.norm(gradient)>MAX_GRADE:
                ok=False
                break
        if not ok:
            rejected['인접 면 보호·경사 또는 도로 경계']+=1
            continue
        before=nodes[idx][2]
        points[idx,2]=target
        report['changes'].append(dict(node=idx,links=list(pair),beforeEl=round(z+before,4),
                                      afterEl=round(z+target,4),changeM=round(target-before,4)))
    report.update(applied=len(report['changes']),held=dict(rejected))
    return report

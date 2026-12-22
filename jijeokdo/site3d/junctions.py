"""Build crossing approaches once for sidewalks, stop bars and other paint."""
import numpy as np
import shapely as sh
from shapely.geometry import Point,LineString
from .sidewalks import polygons, lines


def landings(groups,walks):
    """Find the first sidewalk in front of either end, preserving refuge gaps."""
    tree = sh.STRtree(walks)
    result,log=[],[]
    for ident,bars in groups:
        a,b = [np.array(p.centroid.coords[0]) for p in (bars[0],bars[-1])]
        length=np.linalg.norm(b-a)
        if length<1:
            continue
        for label,pt,d in [('A',a,(a-b)/length),('B',b,(b-a)/length)]:
            ray=LineString([pt,pt+d*5.25])
            choices=[]
            for i in tree.query(ray,predicate='intersects'):
                for section in lines(ray.intersection(walks[i])):
                    if section.length>=.60:
                        choices.append((section.distance(Point(pt)),section))
            if not choices:
                log.append([ident,label,None,None,None,'연결 미확인'])
                continue
            gap,section=min(choices,key=lambda item:item[0])
            center=pt+d*gap
            cross=np.array([-d[1],d[0]])
            if gap>3.25:
                log.append([ident,label,*center.round(3),round(gap,2),'이격 과다'])
                continue
            result.append(LineString([center-.60*cross,center+.60*cross]))
            log.append([ident,label,*center.round(3),round(gap,2),'접속 후보'])
    return result,log


class Ramps:
    """Illustrative landing. A 20 mm lip rises to the 200 mm curb over 2.16 m."""
    def __init__(self,paths):
        self.paths=sh.STRtree(paths)
        self.zones=[sh.union_all(sh.buffer(paths,r,quad_segs=4)) for r in (.34,1.42,2.50)] if paths else []

    def split(self,parts,sides):
        if not self.zones or not parts:
            return parts,sides
        def split_geometries(objects,kind):
            output=[]
            for region in self.zones:
                following=[]
                for geom in objects:
                    if not region.intersects(geom):
                        following.append(geom)
                        continue
                    output.extend(kind(geom.intersection(region)))
                    following.extend(kind(geom.difference(region)))
                objects=following
            return output+objects
        for region in self.zones:
            sh.prepare(region)
        split=split_geometries(parts,lambda g:polygons(g,.00001))
        edges=split_geometries([LineString(ab) for ab in sides],lines)
        return split,[(a,b) for line in edges for a,b in zip(line.coords,line.coords[1:])]

    def lower(self,mesh,origin):
        if not mesh or not self.zones:
            return mesh
        # Top and wall share the very same height function. Wall base stays on the TIN.
        pts=[p for face in mesh for p in (face if len(face)==3 else face[2:])]
        if not pts:
            return mesh
        xy=sh.points(np.array(pts)[:,:2]+origin)
        indices,dist=self.paths.query_nearest(xy,max_distance=2.5,return_distance=True,all_matches=False)
        for i,delta in zip(indices[0],np.clip((2.5-dist)/2.16,0,1)*.18):
            pts[i][2]=round(pts[i][2]-float(delta),6)
        return mesh


def stop_limits(stops,accepted):
    """Stop paint outranks lane stripes. Reserve only its own approach width."""
    tree=sh.STRtree(accepted)
    reserves=[]
    for line in stops.geometries:
        if line.length<1:
            continue
        reserves.append(line.buffer(.25,cap_style='flat'))
        xy=sh.get_coordinates(line)
        d=xy[-1]-xy[0]
        norm=np.linalg.norm(d)
        if norm<.96*line.length:
            continue
        axis=d/norm
        normal=np.array([-axis[1],axis[0]])
        center=(xy[-1]+xy[0])/2
        hits=[]
        for i in tree.query(line,predicate='dwithin',distance=5):
            part=accepted[i]
            corners=sh.get_coordinates(part.minimum_rotated_rectangle)
            sides=np.diff(corners,axis=0)
            u=sides[np.argmax(np.linalg.norm(sides,axis=1))]
            if abs(axis@u)<.94*np.linalg.norm(u):
                continue
            proj=(sh.get_coordinates(part)-center)@np.array([axis,normal]).T
            if min(proj[:,0].max(),norm/2)-max(proj[:,0].min(),-norm/2)<min(norm*.4,1.8):
                continue
            lo,hi=proj[:,1].min(),proj[:,1].max()
            if hi<0 or lo>0:
                gap=hi if hi<0 else lo
                if abs(gap)<5:
                    hits.append(gap)
        if hits:
            gap=min(hits,key=abs)
            reserves.append(sh.Polygon([xy[0],xy[-1],xy[-1]+normal*gap,xy[0]+normal*gap]))
    return reserves


def clip(quads,avoid,detail,indexed=False):
    """Preserve the rest of a stripe when a single end touches a crossing."""
    if not quads:
        return []
    polys=sh.polygons(np.asarray(quads))
    ids,hits=avoid.query(polys,predicate='intersects')
    masks={}
    for i,j in zip(ids,hits):
        masks.setdefault(i,[]).append(avoid.geometries[j])
    result=[]
    inside=sh.covers(detail,polys)
    for i,p in enumerate(polys):
        if i not in masks and inside[i]:
            result.append((i,p) if indexed else p)
            continue
        if not inside[i]:
            p=p.intersection(detail)
        if i in masks:
            p=p.difference(sh.union_all(masks[i]))
        result.extend(((i,q) if indexed else q) for q in polygons(p,.04) if q.area>=.18*polys[i].area)
    return result

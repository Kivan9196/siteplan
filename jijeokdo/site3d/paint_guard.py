"""Spatial guards for synthetic road paint, independent of selected colours."""
import numpy as np
import shapely as sh
from shapely.geometry import Point, LineString
from collections import defaultdict
from .underpass import paths

MIN_DASH=1.5  # Model display threshold in metres, for a nominal three-metre dash.


def bends(line):
    if line.length<5:
        return False
    a,b=line.coords[0],line.coords[-1]
    return Point(a).distance(Point(b))<.78*line.length


def restrictions(links, marks, centre, barriers, lower, decks):
    """Keep inferred paint out of grade changes and turning pockets.
    A2 endpoint clustering works even when node IDs are not populated.
    """
    regions=[('입체도로',g) for g in [*lower,*decks]]
    ends=defaultdict(list)
    nodes=defaultdict(list)
    branches=[]
    for props,geom in links:
        if str(props.get('roadtype','1'))!='1':
            continue
        for line in paths(sh.force_2d(geom)):
            if bends(line):
                regions.append(('회차·급곡선',line.buffer(5.5)))
            if str(props.get('linktype'))=='1' or str(props.get('laneno')) in {'91','92','93','94'}:
                regions.append(('교차·분기',line.buffer(4.0)))
            for j,key in ((0,'fromnodeid'),(-1,'tonodeid')):
                point=Point(line.coords[j])
                ends[j].append(point)
                if props.get(key):
                    nodes[j,str(props[key])].append(point)
    for group in nodes.values():
        if len(group)>1:
            branches.extend(group)
    for pts in ends.values():
        if pts:
            i,j=sh.STRtree(pts).query(pts,predicate='dwithin',distance=.45)
            branches.extend(pts[k] for k in np.unique(i[i!=j]))
    if branches:
        regions.extend(('차로 합류·분기',p.buffer(8)) for p in set(branches))
    for props,g in marks:
        kind=str(props.get('kind'))
        if kind in ('502','525','531'):
            regions.append(('유턴·교차로',sh.force_2d(g).buffer(5)))
        if kind in ('501','503','504','505','506','515','516','530'):
            regions.append(('정밀 노면선',sh.force_2d(g).buffer(.42)))
    for p,g in barriers:
        if str(p.get('type')) in {'3','4','5'} or str(p.get('iscentral'))=='1':
            regions.append(('도로 경계',sh.force_2d(g).buffer(.35)))
    # Without HD coverage, use intersections of independent road axes.
    axes=[]
    for p,g in centre:
        try:
            width=float(p.get('road_bt') or 0)
        except (ValueError,TypeError):
            width=0
        if 0<width<3:
            continue
        for line in paths(sh.force_2d(g)):
            axes.append((line,max(4,min(22,width*.52))))
            if bends(line) and line.length<55:
                regions.append(('도로 급곡선',line.buffer(axes[-1][1])))
    tree=sh.STRtree([l for l,_ in axes])
    for i,(line,w) in enumerate(axes):
        for j in tree.query(line,predicate='intersects'):
            if i>=j:
                continue
            other,ww=axes[j]
            for p in sh.get_parts(line.intersection(other)):
                if p.geom_type!='Point':
                    continue
                # Two collinear segments simply continue the same road.
                def direction(g):
                    t=g.project(p)
                    a=g.interpolate(max(0,t-3))
                    b=g.interpolate(t+3)
                    d=np.subtract(b.coords[0],a.coords[0])
                    return d/max(np.linalg.norm(d),.01)
                if abs(direction(line)@direction(other))<.97:
                    regions.append(('도로 교차·분기',p.buffer(max(w,ww)+1)))
    return regions


def guarded(rules, regions, roads, audit):
    """Validate the entire width of a stroke, including offsets from the road axis."""
    shapes=[g for _,g in regions]
    tree=sh.STRtree(shapes)
    if not rules:
        return []
    ribbons=sh.polygons([q for _,_,group in rules for q in group])
    parts=np.repeat(np.arange(len(rules)),[len(group) for _,_,group in rules])
    i,j=tree.query(ribbons,predicate='intersects')
    exclude={parts[a]:regions[b][0] for a,b in zip(i,j)}
    for a in np.where(~sh.covers(roads,ribbons))[0]:
        exclude[parts[a]]='도로 필지 밖'
    keep=[]
    for k,(key,dash,group) in enumerate(rules):
        if k not in exclude:
            keep.append((key,dash,group))
        else:
            note(audit,key,group,exclude[k])
    return keep


def note(audit,key,group,reason):
    x,y=np.mean(group[0],axis=0)
    audit.append([key,round(x,3),round(y,3),reason])


def finish(items, avoid, detail, width, audit, clip):
    """Clip all strips, then reject short disconnected paint left at either end.
    Group by original dash, not by its tessellation into sections or TIN faces.
    """
    out=defaultdict(list)
    counts=defaultdict(int)
    if not items:
        return out,counts
    quads=[q for _,_,group in items for q in group]
    indices=np.repeat(np.arange(len(items)),[len(group) for _,_,group in items])
    fragments=defaultdict(list)
    for k,p in clip(quads,avoid,detail,indexed=True):
        fragments[indices[k]].append(p)
    for i,parts in fragments.items():
        key,dashed,group=items[i]
        if dashed:
            if len(parts)>1:
                # A small gap between mitres must not split a smooth curved dash.
                connected=sh.union_all(parts).buffer(.003,quad_segs=2)
                clusters=[[p for p in parts if area.covers(p.representative_point())]
                          for area in sh.get_parts(connected)]
            else:
                clusters=[parts]
            parts=[]
            for cluster in clusters:
                if sum(p.area for p in cluster)+1.e-8<MIN_DASH*width:
                    note(audit,key,group,'짧은 점선')
                else:
                    parts.extend(cluster)
        if parts:
            out[key].extend(parts)
            counts[key]+=len(parts)
    return out,counts

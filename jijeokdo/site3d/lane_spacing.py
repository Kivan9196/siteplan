"""Keep usable lane spacing in the visual model, in projected metres.

The pitch limit is a drawing heuristic, not a road design standard. All
changes are made on copies of the ground-level B2 axes before generating
dashes. The original observations and A2 paths are never edited.
"""
from dataclasses import dataclass
import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points, substring

MIN_PITCH = 2.70
DIVIDERS = {'503','506'}
BORDERS = {'501','505','515'}


@dataclass
class Mark:
    props: dict
    g: LineString

    @property
    def kind(self):
        return str(self.props.get('kind'))

    @property
    def key(self):
        return str(self.props.get('id') or '')

    @property
    def links(self):
        return {v for v in (self.props.get('l_linkid'),self.props.get('r_linkid')) if v}

    @property
    def extra(self):
        return .15 if str(self.props.get('type',''))[1:2]=='2' else 0.


def fit_count(proposed,room):
    """Keep one shared count and enough room at the tightest station."""
    return max(1,min(proposed,int(np.floor((min(room)+1e-8)/MIN_PITCH))))


def chord(line):
    xy=sh.get_coordinates(line)
    d=xy[-1]-xy[0]
    return d/max(np.linalg.norm(d),1.e-9)


def straighten(marks,i,j,near,barriers):
    """Propose a single coherent repair for a straight divided carriageway.

    Require a stable divider and outer edge, a paired median and an opposing
    lane with space to move. Reject the entire proposal on any conflict.
    """
    white,centre=marks[i],marks[j]
    if (white.kind!='503' or min(white.g.length,centre.g.length)<18
        or white.extra or centre.extra or not white.links & centre.links):
        return {}
    first,last=sh.get_coordinates(white.g)[[0,-1]]
    if Point(first).distance(centre.g)<Point(last).distance(centre.g):
        first,last=last,first
    length=np.linalg.norm(last-first)
    if length<.995*white.g.length:
        return {}
    # x increases toward the narrow end, y toward the median.
    u=(last-first)/length
    v=np.array([-u[1],u[0]])
    if (sh.get_coordinates(centre.g)[0]-first)@v<0:
        v=-v
    frame=np.array([u,v])
    def local(g):
        return (sh.get_coordinates(g)-first)@frame.T
    def profile(g):
        a=local(g)
        if a[0,0]>a[-1,0]:
            a=a[::-1]
        if (a[0,0]<-6 or a[0,0]>length*.15 or a[-1,0]<length*.85 or
            a[-1,0]>length+6 or np.any(np.diff(a[:,0])<0)):
            return None
        return a
    c=profile(centre.g)
    if c is None or np.max(np.abs(local(white.g)[:,1]))>.22:
        return {}
    start,end=c[0,1],c[-1,1]
    if not (2.76<=start<=3.75 and .65<=end<=2.53 and .65<=start-end<=2.1):
        return {}
    slope=(start-end)/(c[-1,0]-c[0,0])
    if slope>.064 or np.max(np.abs(c[:,1]-start+slope*(c[:,0]-c[0,0])))>.20:
        return {}
    outer,twin=[],[]
    for k in near:
        m=marks[k]
        if k==j or m.kind not in BORDERS:
            continue
        a=profile(m.g)
        if a is None:
            continue
        if m.kind=='501':
            gaps=a[:,1]-np.interp(a[:,0],c[:,0],c[:,1])
            if min(gaps)>.38 and max(gaps)<1.42 and np.ptp(gaps)<.34 and not m.extra:
                twin.append(k)
        elif (white.links & (m.links-centre.links) and np.ptp(a[:,1])<.50
              and -4.65<=min(a[:,1]) and max(a[:,1])<=-MIN_PITCH):
            outer.append(k)
    if not outer or len(twin)!=1 or len(barriers.query(centre.g,predicate='dwithin',distance=3.)):
        return {}
    k=twin[0]
    opposite=[a for a in near if marks[a].kind in DIVIDERS and marks[a].links & marks[k].links
              and abs(chord(marks[a].g)@u)>.97]
    if not opposite:
        return {}
    far=sh.union_all([marks[a].g for a in opposite])
    if far.distance(marks[k].g)<MIN_PITCH or np.ptp(local(far)[:,0])<.68*length:
        return {}
    bundle={j,k,*opposite}
    for a in near:
        m=marks[a]
        if (m.kind=='501' and a not in bundle and m.g.length<9
                and abs(chord(m.g)@u)>.97
                and any(m.g.distance(marks[b].g)<.06 for b in (j,k))
                and np.min(local(m.g)[:,0])>length-10):
            bundle.add(a)
    def move(g):
        xy=sh.get_coordinates(g)
        x=(xy-first)@u
        shift=np.clip((x-c[0,0])*slope,0,start-end)
        # Hold the upstream joins of the staggered lanes fixed.
        if g is not centre.g:
            shift*=np.clip((x-length*.10)/(length*.15),0,1)
        return LineString(xy+shift[:,None]*v)
    proposal={a:move(marks[a].g) for a in bundle}
    # A flaring pair of edge lines can become almost coincident. Retain the
    # stable outer stroke only if there is room for the adjacent lane.
    other_links=set().union(*(marks[a].links for a in opposite))-marks[k].links
    for a in near:
        m=marks[a]
        if m.kind!='505' or not m.links & other_links:
            continue
        moved=move(m.g)
        peers=[b for b in near if b!=a and marks[b].kind=='505'
               and m.g.distance(marks[b].g)<.10 and moved.hausdorff_distance(marks[b].g)<.65]
        if len(peers)!=1:
            return {}
        if any(proposal[b].distance(marks[peers[0]].g)<MIN_PITCH for b in opposite):
            return {}
        proposal[a]=LineString()
    # Check that there is room beyond the opposing divider, especially
    # at the end of the fit where the transverse shift is largest.
    if any(proposal[a].distance(proposal[k])<MIN_PITCH+marks[a].extra for a in opposite):
        return {}
    beyond=[local(marks[a].g) for a in near if a not in proposal
            and marks[a].kind in BORDERS|DIVIDERS and abs(chord(marks[a].g)@u)>.96]
    offset=max(local(proposal[a])[:,1].max() for a in opposite)
    if not any(b[:,0].min()<=length*.75 and b[:,0].max()>=length*.85
               and b[:,1].min()>=offset+MIN_PITCH and b[:,1].max()<=offset+5.5 for b in beyond):
        return {}
    for a,g in list(proposal.items()):
        if g.is_empty:
            continue
        for b in near:
            if b in proposal:
                continue
            other=marks[b]
            if other.kind=='530':
                xy=sh.get_coordinates(other.g)
                for z in [0,-1]:
                    pt=Point(xy[z])
                    if a in (j,k) and pt.distance(marks[a].g)<.08:
                        hit=g.intersection(other.g)
                        if hit.is_empty and g.distance(other.g)<.002:
                            # Projected coordinates can miss an exact end hit by roundoff.
                            hit=nearest_points(g,other.g)[1]
                        if hit.geom_type!='Point' or hit.is_empty or pt.distance(hit)>2.5:
                            return {}
                        t=other.g.project(hit)
                        tip=substring(other.g,t,other.g.length) if z==0 else substring(other.g,0,t)
                        if tip.length<1:
                            return {}
                        proposal[b]=tip
            elif other.kind in BORDERS|DIVIDERS and abs(chord(other.g)@u)>.94:
                limit=.38 if marks[a].kind==other.kind=='501' else MIN_PITCH-.02
                if (g.distance(other.g)<limit and
                    g.distance(other.g)+.08<marks[a].g.distance(other.g)):
                    return {}
                if marks[a].g.distance(other.g)<.06 and g.distance(other.g)>.10:
                    return {}
    if proposal[j].distance(white.g)<MIN_PITCH or proposal[j].distance(proposal[k])<.36:
        return {}
    return proposal


def adjacent(a,b):
    """Only compare boundaries of the same traffic lane.

    A divider may meet its own continuation end to end. Ignore such joins,
    transverse lines, and neighbouring roads. Without link IDs require a
    sustained parallel overlap, never a single close endpoint.
    """
    shared=a.links & b.links
    u=chord(a.g)
    if not shared and b.kind=='501' and abs(u@chord(b.g))>.85:
        # Two turn pockets may start at the same point. The outside
        # divider then shares no link ID with the centre although both
        # strokes originate at the tip of the same fork.
        x=sh.get_coordinates(a.g)[[0,-1]]
        y=sh.get_coordinates(b.g)[[0,-1]]
        d=np.linalg.norm(x[:,None]-y[None,:],axis=2)
        k,h=np.unravel_index(d.argmin(),d.shape)
        if (d[k,h]<.08 and min(a.g.length,b.g.length)>=3
            and (x[1-k]-x[k])@(y[1-h]-y[h])>0):
            return True
    if a.links and b.links and not shared:
        return False
    if abs(u@chord(b.g)) < (.74 if shared else .96):
        return False
    lo,hi=np.min(sh.get_coordinates(a.g)@u),np.max(sh.get_coordinates(a.g)@u)
    offsets=sh.get_coordinates(b.g)@u
    overlap=min(hi,max(offsets))-max(lo,min(offsets))
    if not shared:
        # Without topology require at least two full 3 m dash lengths.
        return b.kind=='501' and overlap>=6.
    return overlap>.35


def inside(g,region):
    """Keep lines without dimension changes at a clipping point."""
    return [p for p in sh.get_parts(g.intersection(region))
            if p.geom_type=='LineString' and p.length>=.30]


def parts(g):
    return [p for p in sh.get_parts(g) if p.geom_type=='LineString' and not p.is_empty]


def resolve(source,medians,blocked=()):
    """Reconcile HD markings before visibility switches, segmentation and dashes."""
    marks=[Mark(p,line) for p,g in source for line in parts(sh.force_2d(g)) if line.length>.02]
    axes=[m.g for m in marks]
    tree=sh.STRtree(axes)
    barriers=sh.STRtree(medians)
    obstacles=sh.STRtree(blocked)
    changed=set()
    rows=[]
    def log(i,j,label,before,after):
        p=sh.get_coordinates(sh.shortest_line(axes[i],axes[j]))[0]
        rows.append([marks[i].key,marks[j].key,round(p[0],3),round(p[1],3),
                     round(before,3),None if after is None else round(after,3),label])

    # First try to keep all lanes. The source masks independently selected
    # overlays, so switching a white line off cannot move the median.
    order=sorted((i for i,m in enumerate(marks) if m.kind in DIVIDERS),
                 key=lambda i:(marks[i].kind!='506',-marks[i].g.length,marks[i].key))
    for i in order:
        m=marks[i]
        if m.kind!='503' or i in changed or len(m.links)!=2:
            continue
        for j in sorted(tree.query(m.g,predicate='dwithin',distance=MIN_PITCH)):
            if marks[j].kind!='501' or j in changed or not adjacent(m,marks[j]):
                continue
            near=sorted(tree.query(marks[j].g,predicate='dwithin',distance=14))
            proposal=straighten(marks,i,j,near,barriers)
            if not proposal or changed.intersection(proposal):
                continue
            if any(not g.is_empty and (len(obstacles.query(g,predicate='intersects'))
                                       or len(barriers.query(g,predicate='dwithin',distance=.25)))
                   for g in proposal.values()):
                continue
            log(i,j,'중앙선·반대편 차선 정렬',m.g.distance(axes[j]),m.g.distance(proposal[j]))
            for k,g in proposal.items():
                axes[k]=g
            changed.update(proposal)
            break

    # At merges, keep the centre and the edge. Terminate the lower priority
    # separator where its usable spacing ends. Never stretch a turning lane.
    tree=sh.STRtree(axes)
    kept=set()
    for i in order:
        m=marks[i]
        g=axes[i]
        masks=[]
        conflicts=[]
        for j in sorted(tree.query(g,predicate='dwithin',distance=MIN_PITCH+.31)):
            b=marks[j]
            if b.kind not in BORDERS and j not in kept:
                continue
            limit=MIN_PITCH+m.extra+b.extra
            d=g.distance(axes[j])
            if d>=limit or not adjacent(m,b):
                continue
            masks.append(axes[j].buffer(limit+.008,quad_segs=20))
            conflicts.append((j,d))
        if masks:
            remain=[p for p in parts(g.difference(sh.union_all(masks))) if p.length>=1.5]
            cut=sh.MultiLineString(remain) if remain else LineString()
            for j,d in conflicts:
                log(i,j,'좁은 부분 단축' if remain else '폭 부족으로 구분선 생략',d,
                    cut.distance(axes[j]) if remain else None)
            axes[i]=cut
            changed.add(i)
        if not axes[i].is_empty:
            kept.add(i)
    updates={marks[k].key:[] for k in changed if marks[k].key}
    result=[]
    for m,g in zip(marks,axes):
        for line in parts(g):
            result.append((m.props,line))
            if m.key in updates:
                updates[m.key].append(line)
    return result,rows,updates


def update_review(info,updates,area,local):
    """Use the same corrected paths for 3D DXF and SketchUp review tag 15."""
    ids=info.pop('marking_ids',[])
    if not ids or not updates:
        return
    output=[]
    seen=set()
    for ident,(code,path) in zip(ids,info['markings'],strict=True):
        if ident not in updates:
            output.append([code,path])
        elif ident not in seen:
            for line in updates[ident]:
                for piece in inside(line,area):
                    output.append([code,[local(x,y) for x,y in sh.segmentize(piece,4.).coords]])
            seen.add(ident)
    info['markings']=output

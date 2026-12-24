"""Closed road, block and civil geometry shared by both native exporters (metres).

Partition the original TIN on vector boundaries. Carry surface Z, UV and source
triangle identity through each cut. Only exposed edges get vertical side walls.
"""
from collections import Counter, defaultdict
from itertools import chain
import math

import numpy as np
import shapely as sh
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

EXTRACT = '08_사업지형_추출용'
SITE = '01_현황지형'
ROAD = '01_도로'
BLOCK = '01_블록'
GREEN = '01_녹지'
GROUND = (SITE, ROAD, BLOCK, GREEN)
PALETTE = {SITE:'EAB678', BLOCK:'D7D2C5', ROAD:'626A73', GREEN:'90AF84'}
PAVING = 'C9C3B6'
MARKINGS = {'yellow':'E3B23C','blue':'3C6FB4','white':'F1F1EC'}
WALK = '22_보도 (폭원 규칙·정밀도로)'
MEDIAN = '20_중앙분리대'
FENCE = '24_가드레일'
BUMP = '24_과속방지턱'
PAINT = '23_노면표시'
UNDER = '27_지하차도 진입부 추정'
DECK = '14_고가·교량 추정 상판'
PIER = '35_교량 교각'
PARAPET = '36_교량 방호벽'
WATER = '28_수면'
BORDER = '04_사업대지'
SKIRT = '19_건물 지면 접합부'
# Visual defaults, not surveyed construction sections.
THICKNESS = {SITE:.30, BLOCK:.30, GREEN:.30, ROAD:.20, WALK:.20, PAINT:.012,
             DECK:.35, BUMP:.08, WATER:.15}


def _areas(g):
    if g.is_empty:
        return
    if g.geom_type == 'Polygon':
        yield g
    elif hasattr(g, 'geoms'):
        for part in g.geoms:
            yield from _areas(part)


def _mask(polys):
    return sh.union_all([part for g in polys for part in _areas(g if g.is_valid else sh.make_valid(g))])


def footprint(items, center):
    """Store polygons with holes from exactly the ground roads painted by LandMap."""
    x,y = center
    return [[[[round(a-x,6),round(b-y,6)] for a,b,*_ in ring.coords[:-1]]
             for ring in (p.exterior,*p.interiors)] for p in _areas(_mask(items))]


def _ring(points):
    return Polygon([p[:2] for p in points])


def _rings(rows):
    # Legacy parcel output lists each interior with its exterior PNU.
    result = Polygon()
    for r in rows:
        if len(r)>=3:
            result = result.symmetric_difference(sh.make_valid(_ring(r)))
    return result


def road_mask(d):
    if 'roadFootprint' in d:
        return _mask(Polygon(loops[0],loops[1:]) for loops in d['roadFootprint'] if loops)
    parts = defaultdict(list)
    for ident,road,loop in d.get('parcels',()):
        if road and len(loop)>=3:
            parts[ident].append(loop)
    roads = [_rings(rows) for rows in parts.values()]
    for line in d.get('detail',{}).get('lines',{}).get('차도',[]):
        if len(line)>=4 and line[0][:2]==line[-1][:2]:
            roads.append(_ring(line))
    return _mask(roads)


def green_mask(d):
    # Current models record complete clipped polygons including holes. In older
    # snapshots only recover closed, non-degenerate planning boundaries.
    if 'greenFootprint' in d:
        return _mask(Polygon(r[0],r[1:]) for r in d['greenFootprint'] if r)
    loops = [r for r in (d.get('linework') or {}).get('parks',[])
             if len(r) >= 4 and r[0][:2] == r[-1][:2]]
    return _rings(loops)


def _triangles(poly):
    for piece in _areas(poly):
        if piece.area <= 1e-12:
            continue
        if len(piece.exterior.coords)==4 and not piece.interiors:
            yield list(piece.exterior.coords[:3])
        else:
            for t in sh.constrained_delaunay_triangles(piece).geoms:
                yield list(t.exterior.coords[:3])


def _cut(polys, mask):
    """Yield (input index, inside, triangle or fragment), cutting boundary hits only."""
    if mask.is_empty:
        for i,p in enumerate(polys):
            yield i, False, p
        return
    sh.prepare(mask)
    within = sh.covers(mask,polys)
    hits = sh.intersects(mask,polys)
    # Use a local subset for detailed cadastral masks on large sites.
    components = list(_areas(mask))
    index = sh.STRtree(components)
    for i,p in enumerate(polys):
        if within[i] or not hits[i]:
            yield i,bool(within[i]),p
            continue
        for j in index.query(p,predicate='intersects'):
            g = components[j]
            part = p.intersection(g)
            if part.area>0:
                yield i, True, part
                p = p.difference(g)
            if p.is_empty:
                break
        if not p.is_empty and p.area>0:
            yield i, False, p


def _project(t, points):
    a,b,c = t
    bx,by,cx,cy = b[0]-a[0],b[1]-a[1],c[0]-a[0],c[1]-a[1]
    det = bx*cy-by*cx
    for x,y in points:
        u = ((x-a[0])*cy-(y-a[1])*cx)/det
        v = (bx*(y-a[1])-by*(x-a[0]))/det
        yield [x,y]+[a[i]+u*(b[i]-a[i])+v*(c[i]-a[i]) for i in range(2,5)]


def terrain(d, tiles=None):
    source = np.asarray(d['nodes'],dtype=float)
    ids = np.asarray(d['triangles'],dtype=int)
    if (len(ids)==0 or ids.min()<0 or ids.max()>=len(source) or ids.shape[1]!=3
            or source.shape[1]<5 or not np.isfinite(source).all()):
        raise ValueError('지형 삼각형·좌표 오류')
    tris = source[ids]
    polygons = sh.polygons(tris[:,:,:2])
    targets = _rings(d.get('site',[]))
    roads = road_mask(d)
    if 'roadFootprint' in d and not roads.is_empty:
        # TIN points are rounded to 0.01 mm. The clipped road outline keeps
        # 0.001 mm. Share coincident vertices instead of creating hairline islands.
        roads = _mask([sh.snap(roads,sh.multipoints(source[:,:2]),.000015)])
    buckets = defaultdict(list)
    patches = {j:i for i,t in enumerate(tiles or []) for j in t['ids']}
    outside,lookup = [],[]
    for i,inside,g in _cut(polygons,targets):
        if inside:
            buckets[SITE,patches.get(i)].append((i,g))
        else:
            outside.append(g)
            lookup.append(i)
    # Road priority is intentional. A park boundary may also include streets.
    geometric = d.get('scene_mode') == 'geometry'
    green = green_mask(d) if geometric else Polygon()
    blocks, parents = [], []
    for j,road,g in _cut(outside,roads):
        i = lookup[j]
        if road or green.is_empty:
            buckets[ROAD if road else BLOCK,patches.get(i)].append((i,g))
        else:
            blocks.append(g)
            parents.append(i)
    if blocks:
        for j,park,g in _cut(blocks,green):
            i = parents[j]
            buckets[GREEN if park else BLOCK,patches.get(i)].append((i,g))
    check = np.zeros(len(tris))
    for (layer,tile),values in buckets.items():
        def stream():
            for src,poly in values:
                if poly is polygons[src]:
                    yield src,tris[src].tolist()
                else:
                    for ring in _triangles(poly):
                        yield src,list(_project(tris[src].tolist(),ring))
        color = PALETTE[layer] if geometric else ('B6AD9F' if layer!=ROAD else '797D80')
        for body in slabs(layer, {SITE:'사업대지 지반',BLOCK:'블록',ROAD:'도로',GREEN:'공원·녹지 계획 경계'}[layer],
                          stream(), color, THICKNESS[layer],
                          support='ground', textured=True):
            body['tile'] = tile
            pts = np.asarray(body['p'])[:,:2]
            tri = pts[np.asarray(body['f'][:body['n']])]
            b,c = (tri[:,k]-tri[:,0] for k in (1,2))
            areas = (b[:,0]*c[:,1]-b[:,1]*c[:,0])*.5
            np.add.at(check,body['ids'],areas)
            body['area'] = round(float(areas.sum()),8)
            yield body
    delta = np.abs(check-sh.area(polygons))
    if delta.max()>.001 or delta.sum()>max(.01,sh.area(polygons).sum()*1e-7):
        raise ValueError(f'지형 분리 전후 삼각면 면적 차이 {delta.sum():.5f}㎡')


def _components(faces):
    """Join along opposite edge pairs, never across a point or a branch."""
    edges = {}
    neighbours = [[] for _ in faces]
    for i,tri in enumerate(faces):
        for a,b in zip(tri,tri[1:]+tri[:1]):
            key = (a,b) if a<b else (b,a)
            if key not in edges:
                edges[key] = (i,a)
            else:
                j,other = edges[key]
                if j>=0 and other!=a:
                    neighbours[j].append(i)
                    neighbours[i].append(j)
                edges[key] = (-1,a)
    seen = set()
    for start in range(len(faces)):
        if start in seen:
            continue
        part = [start]
        seen.add(start)
        for i in part:
            for j in neighbours[i]:
                if j not in seen:
                    part.append(j)
                    seen.add(j)
        yield from _regular(faces,part)


def _regular(faces,part):
    # A pinched boundary (two rings touching at a single point) needs separate
    # solids. Isolate the incident triangles instead of closing across a hole.
    if len(part)==1:
        yield part
        return
    edges, bad = set(),set()
    for i in part:
        tri = faces[i]
        for a,b in zip(tri,tri[1:]+tri[:1]):
            if (b,a) in edges:
                edges.remove((b,a))
            elif (a,b) in edges:
                bad.update((a,b))
            else:
                edges.add((a,b))
    bad.update(a for a,n in Counter(a for a,b in edges).items() if n>1)
    if not bad:
        yield part
        return
    keep = []
    for i in part:
        if bad.intersection(faces[i]):
            yield [i]
        else:
            keep.append(i)
    if keep:
        for sub in _components([faces[i] for i in keep]):
            yield [keep[j] for j in sub]


def _piece(layer,name,color,support,points,faces,n,thickness):
    return dict(layer=layer,name=name,color=color,support=support,p=points,f=faces,n=n,depth=thickness)


def slabs(layer,name,rows,color,depth,support=None,*,textured=False,base=None):
    points,indices,faces,srcs = [],{},[],[]
    for src,row in rows:
        for j in range(1,len(row)-1):
            a,b,c = row[0],row[j],row[j+1]
            area = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
            # Sub-tolerance slivers from clipping rounded map coordinates have no
            # stable plane in the CAD kernel. Account for losses per source TIN.
            span = max(math.hypot(u[0]-v[0],u[1]-v[1]) for u,v in ((a,b),(b,c),(c,a)))
            if (abs(area)<1.e-12 or (layer!=PAINT and
                    abs(area)<max(1.e-10,span*0.00003,span**2*3.e-6))):
                continue
            tri = []
            for p in ((a,b,c) if area>0 else (a,c,b)):
                key = tuple(round(v,8) for v in p[:3])
                if key not in indices:
                    indices[key] = len(points)
                    points.append(list(p[:5 if textured else 3]))
                tri.append(indices[key])
            if len(set(tri))<3:
                continue
            faces.append(tri)
            srcs.append(src)
    for part in _components(faces):
        lookup = {}
        top = [[lookup.setdefault(v,len(lookup)) for v in faces[i]] for i in part]
        pts = [points[k] for k in lookup]
        n = len(pts)
        perimeter = {}
        for t in top:
            for a,b in zip(t,t[1:]+t[:1]):
                if (b,a) in perimeter:
                    del perimeter[b,a]
                else:
                    perimeter[a,b] = True
        bottom = [[x,y,base.get((x,y),z-depth) if base else z-depth,*rest] for x,y,z,*rest in pts]
        back = [[v+n for v in reversed(t)] for t in top]
        sides = [[a,a+n,b+n,b] for a,b in perimeter]
        body = _piece(layer,name,color,support,pts+bottom,top+back+sides,len(top),depth)
        if textured:
            body['ids'] = [srcs[i] for i in part]
        yield body

def ribbon(layer,name,line,color,width,height,*,rise=0.,top_width=None,support=None):
    """Miter adjacent stations, follow longitudinal slope and close both caps."""
    path = []
    for p in line:
        if not path or math.dist(path[-1][:2],p[:2])>.0002:
            path.append(p[:3])
    if len(path)<2:
        return
    closed = len(path)>3 and path[0]==path[-1]
    if closed:
        path.pop()
    def tangent(a,b):
        dx,dy = b[0]-a[0],b[1]-a[1]
        length = math.hypot(dx,dy)
        return dx/length,dy/length
    axes = [tangent(p,q) for p,q in zip(path,path[1:]+path[:1] if closed else path[1:])]
    pts, faces = [],[]
    for i,(x,y,z) in enumerate(path):
        a = axes[i-1] if i or closed else axes[0]
        b = axes[min(i,len(axes)-1)]
        denom = 1.+a[0]*b[0]+a[1]*b[1]
        if denom < .5:  # no long spikes at reversals
            for u,v in zip(path,path[1:]+path[:1] if closed else path[1:]):
                yield from ribbon(layer,name,[u,v],color,width,height,rise=rise,top_width=top_width,support=support)
            return
        dx,dy = (a[1]+b[1])/denom, -(a[0]+b[0])/denom
        w,h = width/2,(top_width or width)/2
        for off,lift in ((w,0),(-w,0),(-h,height),(h,height)):
            pts.append([x+off*dx,y+off*dy,z+rise+lift])
    if not closed:
        n = len(pts)
        faces.extend([[3,2,1,0],[n-4,n-3,n-2,n-1]])
    for i in range(len(axes)):
        a,b = 4*i,4*((i+1)%len(path))
        for j in range(4):
            k = (j+1)%4
            faces.extend([[a+j,a+k,b+k],[a+j,b+k,b+j]])
    yield _piece(layer,name,color,support,pts,faces,0,width)


def panels(layer,name,polys,color,depth,support=None):
    """On upright faces offset horizontally. Pair coplanar triangles before closing."""
    sets = defaultdict(list)
    for poly in polys:
        for j in range(1,len(poly)-1):
            tri = [poly[0][:3],poly[j][:3],poly[j+1][:3]]
            a,b,c = tri
            vx = (b[1]-a[1])*(c[2]-a[2])-(b[2]-a[2])*(c[1]-a[1])
            vy = (b[2]-a[2])*(c[0]-a[0])-(b[0]-a[0])*(c[2]-a[2])
            size = math.hypot(vx,vy)
            if size<1e-10:
                if _ring(tri).area>1e-10:
                    yield from slabs(layer,name,[(0,tri)],color,depth,support)
                continue
            nx,ny = round(vx/size,7),round(vy/size,7)
            if (nx,ny)<(0,0):
                nx,ny = -nx,-ny
            # Rotated right-handed frame: horizontal tangent, vertical, face normal.
            sets[nx,ny].append([[-ny*x+nx*y,z,nx*x+ny*y] for x,y,z in tri])
    for (nx,ny),faces in sets.items():
        for body in slabs(layer,name,enumerate(faces),color,depth,support):
            body['p'] = [[nx*w-ny*u,ny*w+nx*u,v] for u,v,w in body['p']]
            body['n'] = 0
            yield body


def _batches(faces,refs):
    offset = 0
    for row in sorted(refs,key=lambda r:r['start']):
        a,b = row['start'],row['start']+row['count']
        if not offset<=a<=b<=len(faces):
            raise ValueError('입체 지지면 범위 오류')
        if offset<a:
            yield 'ground',faces[offset:a]
        yield row.get('support',row.get('id')),faces[a:b]
        offset = b
    if offset<len(faces):
        yield 'ground', faces[offset:]


def surface_batches(data, role, color=None, *, projected=False):
    """One partition for both exporters and the projected texture.

    Never drape surfaces that belong to a deck, tunnel or unknown support.
    The source lists and their indices stay intact for DXF, grade and undo.
    """
    st = data.get('streets') or {}
    faces = st.get(role, []) if color is None else st.get(role, {}).get(color, [])
    refs = [r for r in st.get('supported_outputs', [])
            if r['role'] == role and r.get('color') == color]
    for support, batch in _batches(faces, refs):
        bake = data.get('scene_mode') == 'projection' and support == 'ground'
        if bake == projected:
            yield support, batch


def median_sections(lines):
    """Avoid overlapping paired strips on opposite surveys of a narrow median."""
    used = set()
    for i,line in enumerate(lines):
        if i in used or len(line)<2:
            continue
        matches = []
        for j in range(i+1,len(lines)):
            if j in used or len(lines[j])!=len(line):
                continue
            other = lines[j][::-1]
            if math.dist(line[0][:2],other[0][:2])>.30:
                continue
            gaps = [math.dist(p[:2],q[:2]) for p,q in zip(line,other)]
            if (min(gaps)<.025 or max(gaps)>.30 or max(gaps)-min(gaps)>.015
                    or any(abs(a[2]-b[2])>.05 for a,b in zip(line,other))):
                continue
            # Edges must lie consistently on one side and across the axis.
            lateral = []
            for p,q,r in zip(line,other,line[1:]):
                dx,dy = r[0]-p[0],r[1]-p[1]
                lateral.append((dx*(q[1]-p[1])-dy*(q[0]-p[0]))/max(1e-10,math.hypot(dx,dy)))
            if all(v>.85*w for v,w in zip(lateral,gaps)) or all(v<-.85*w for v,w in zip(lateral,gaps)):
                matches.append((j,other,sum(gaps)/len(gaps)))
        if len(matches)==1:
            j,other,width = matches[0]
            used.add(j)
            axis = [[(x+y)/2 for x,y in zip(p[:3],q[:3])] for p,q in zip(line,other)]
            yield f'중앙분리대 {i+1}·{j+1}',axis,width
        else:
            yield f'중앙분리대 {i+1}',line,.30


def features(d):
    on = d.get('elements')
    def want(k):
        return on is None or k in on
    info = d.get('detail') or {}
    st = d.get('streets') or {}
    refs = defaultdict(list)
    for row in st.get('supported_outputs',[]):
        refs[row['role'],row['color']].append(row)
    for i,line in enumerate(d.get('site',[])):
        yield from ribbon(BORDER,f'대지경계 {i+1:02d}',line,'EE5127',.06,1.,rise=.10)
    if want('skirts'):
        for b in d.get('buildings',[]):
            depth = b['base']-b.get('foot',b['base'])
            if b.get('target') or depth<.18:
                continue
            loops = b['loops']
            poly = Polygon(loops[0],loops[1:])
            yield from slabs(SKIRT,b['name'],enumerate(
                [[x,y,b['base']] for x,y in tri] for tri in _triangles(poly)),'ABA9A3',depth,b['id'])
    if want('median'):
        for name,line,width in median_sections(info.get('median',[])):
            yield from ribbon(MEDIAN,name,line,'B9B8B1',width,.80,top_width=width*16/30)
    if want('decks'):
        depths, parts = {}, []
        if (d.get('cityDetail') or {}).get('enabled') and d.get('civil21'):
            from .civil21 import details
            depths, parts = details(d)
        for support,rows in _batches(info.get('decks',[]),info.get('deck_sources',[])):
            title = '교량 상판 · 지정 두께' if support in depths else '교량 상판'
            yield from slabs(DECK,title,enumerate(rows),'80858A',depths.get(support,THICKNESS[DECK]),support)
        yield from parts
    if want('underpass'):
        for i,row in enumerate(d.get('underpasses',[])):
            for key,title,c in [('floor','경사로','535D67'),('walls','옹벽','A7A49E'),
                                ('portal','지하 연결부','273038'),('tunnel','지하차도 노면','404953'),
                                ('lining','지하차도 내벽','646A71')]:
                label = f'{i+1} {title}'
                faces = row.get(key,[])
                if key in ('floor','tunnel'):
                    yield from slabs(UNDER,label,enumerate(faces),c,.20,row.get('supportId'))
                else:
                    yield from panels(UNDER,label,faces,c,.20,row.get('supportId'))
    if want('walk'):
        for key,title in [('walk_rule','폭원 규칙'),('walk_hd','정밀도로지도'),('walk_edge','경계·교통섬')]:
            for support,rows in surface_batches(d,key):
                # Ramp ends may be lowered. Reuse the original curb toe at the boundary.
                base = {}
                for poly in rows:
                    if len(poly)==4:
                        for a,b in ((poly[0],poly[3]),(poly[1],poly[2])):
                            if a[:2]==b[:2] and .001<=abs(b[2]-a[2])<=.201:
                                base[tuple(a[:2])] = min(a[2],b[2])
                yield from slabs(WALK,'보도 · '+title,enumerate(p for p in rows if len(p)==3),
                                 PAVING,THICKNESS[WALK],support,base=base)
    for key in ('mark_rule','mark_hd'):
        for color,faces in st.get(key,{}).items():
            c = MARKINGS.get(color,MARKINGS['white'])
            for support,rows in surface_batches(d,key,color):
                title = ('정밀 노면표시' if key=='mark_hd' else '폭원 규칙')+' '+color
                for body in slabs(PAINT,title,enumerate(rows),c,THICKNESS[PAINT],support):
                    body['role'] = key
                    yield body
    furniture = st.get('furniture',{})
    if want('bumps'):
        yield from slabs(BUMP,'과속방지턱',enumerate(furniture.get('bumps',[])),'D9B44A',.08,'ground')
    if want('guards'):
        for support,lines in _batches(furniture.get('guards',[]),refs['guards',None]):
            for line in lines:
                yield from ribbon(FENCE,'가드레일 상부',line,'767E84',.10,.12,rise=.68,support=support)
                for i,p in enumerate(line):
                    if len(line)<2:
                        break
                    q = line[i+1] if i+1<len(line) else line[-2]
                    delta = math.dist(p[:2],q[:2])
                    if delta<.001:
                        continue
                    end = [x+min(.06/delta,.4)*(y-x) for x,y in zip(p,q)]
                    yield from ribbon(FENCE,'가드레일 지주',[p,end],'767E84',.06,.68,support=support)
    for row in (d.get('hydro') or {}).get('surfaces',[]):
        if row.get('surfaceOutput'):
            yield from slabs(WATER,'수면',enumerate(row['triangles']),'619ABE',THICKNESS[WATER],row['id'])
            yield from panels(WATER,'물가 접합',row.get('bankFaces',[]),'A8A599',.10,row['id'])


def generate(data,tiles=None):
    yield from terrain(data,tiles)
    yield from slabs(EXTRACT,'추출용 사업지반',enumerate((data.get('grading') or {}).get('inside',[])),
                     'D7CEB6',THICKNESS[SITE])
    yield from features(data)

def _paint_frame(body):
    """Condition needle triangles in a local frame without moving any world vertex."""
    if body['layer']!=PAINT or not body['n']:
        return
    xyz=np.asarray(body['p'],dtype=float)
    top=np.asarray(body['f'][:body['n']],dtype=int)
    def score(points):
        t=points[top,:2]
        edges=t-np.roll(t,1,axis=1)
        lens=(edges*edges).sum(axis=2)
        cross=abs(edges[:,0,0]*edges[:,1,1]-edges[:,0,1]*edges[:,1,0])
        ratio=cross/np.maximum(lens.max(axis=1),1e-20)
        i=ratio.argmin()
        return ratio[i],edges[i,lens[i].argmax()]
    quality,longest=score(xyz)
    if quality>=5e-6 or quality<=0:
        return
    u,v=longest/np.linalg.norm(longest)
    origin=xyz[0].copy()
    transformed=xyz-origin
    transformed[:,:2]=transformed[:,:2]@np.array([[u,-v],[v,u]])
    best=quality
    for factor in (8,32,128,512,2048):
        candidate=transformed.copy()
        candidate[:,1]*=factor
        # Avoid trading a sliver in one direction for a worse one on another edge.
        measured,_=score(candidate)
        if measured>best:
            best=measured
            body.update(frame=[*origin.tolist(),float(u),float(v),factor],
                        world=xyz.tolist(),p=candidate.tolist())
            if measured>=2e-5:
                break


def write_plan(d,path):
    """One body per line keeps native import memory bounded on large models."""
    import json
    from scipy.spatial import cKDTree
    from . import confidence
    from .auto_history import store
    store(path.parent,'자료신뢰도.json',dict(
        buildings=[confidence.metadata(confidence.building(r),r.get('estimated')) for r in d.get('buildings',[])],
        levels=confidence.LEVELS))
    with path.open('w',encoding='utf8') as stream:
        for body in generate(d):
            if not body['f']:
                continue
            body['confidence']=confidence.civil(body,d)
            _paint_frame(body)
            # Scale up only parts with small facets before SketchUp's vertex weld.
            xyz = np.asarray(body['p'])[np.asarray([t[:3] for t in body['f']]),:3]
            area = np.linalg.norm(np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0]),axis=1)
            edge = np.linalg.norm(xyz-np.roll(xyz,1,axis=1),axis=2).max(axis=1)
            # Different, non-adjacent edges can approach more closely than
            # the smallest face altitude at a clipped round map perimeter.
            vertices = np.asarray(body['p'])[:,:3]
            gap = float(cKDTree(vertices).query(vertices,k=2)[0][:,1].min())
            body['scale'] = int(min(10000,max(1,math.ceil(.0003/max(1.e-10,np.min(area/edge))),
                                              math.ceil(.00008/max(1.e-10,gap)))))
            stream.write(json.dumps(body,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')

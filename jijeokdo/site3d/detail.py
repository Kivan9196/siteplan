"""Ground constraints, grade-separated transport and optional massing context."""
from collections import defaultdict
from jijeokdo.site3d.elements import REVIEW_CODES, line_key
from jijeokdo.site3d import supports
import math
import numpy as np
from shapely import (get_parts,get_coordinates,segmentize,constrained_delaunay_triangles,
                     force_2d,STRtree)
from shapely.geometry import shape,Point
from shapely.ops import transform,unary_union
from pyproj import Transformer


# Water level: low percentile of shore elevations. Bank band (m) where ground eases to it.
WATER_PERCENTILE = 5
WATER_BANK = 15.0
# Sidewalk and cycle path edges take the carriageway Z within this reach (m), 1.0.1.
WALK_REACH = 15.0


def _offshore_samples(polygon, fn, distance):
    from shapely import contains_xy

    inside = polygon.buffer(-distance)
    if inside.is_empty:
        return None
    west,south,east,north = inside.bounds
    step = max(30.,max(east-west,north-south)/70.)
    x,y = np.meshgrid(np.arange(west+step/2,east,step),np.arange(south+step/2,north,step))
    ok = contains_xy(inside,x,y)
    xy = np.column_stack((x[ok],y[ok]))
    if len(xy)<12 or min(np.ptp(xy,axis=0))<50.:
        return None
    z = np.asarray(fn(xy))
    samples = z[np.isfinite(z)]
    if len(samples)<max(12,.8*len(xy)):
        return None
    level = float(np.median(samples))
    mad = float(np.median(np.abs(samples-level)))
    spread = float(np.ptp(samples))
    if mad>.10 or spread>.50:
        return None
    return level,len(samples),mad,spread,distance


def _coastal_level(polygon, fn):
    """Move offshore if mixed coastal DEM cells prevent a level estimate."""
    for distance in (30.,60.,90.):
        estimate = _offshore_samples(polygon,fn,distance)
        if estimate is not None:
            return estimate
    return None


def road_features(params, timeout=35):
    """Use the same bounded retry policy for A2, B2, C3 and road sections."""
    import time
    import requests
    for attempt in range(6):
        try:
            response=requests.get('https://api.vworld.kr/req/wfs',params=params,timeout=timeout)
            response.raise_for_status()
            return response.json()['features']
        except (requests.RequestException, ValueError, KeyError):
            if attempt==5:
                raise
            time.sleep(min(3.,.45*2**attempt))


def transport(area,web,key,domain,warnings):
    from shapely.geometry import box
    project = Transformer.from_crs(3857,5186,always_xy=True)
    rows = []
    missing_decks = set()
    for layer in ('lt_c_a3drivewaysection','lt_c_a4subsidiarysection'):
        seen = set()
        def read(bounds,depth=0):
            params = dict(key=key,domain=domain,service='WFS',request='GetFeature',
                          version='1.1.0',typename=layer,output='application/json',
                          srsname='EPSG:3857',maxfeatures=1000,
                          bbox=','.join(map(str,web.transform_bounds(*bounds))))
            features = road_features(params)
            if len(features)>=1000 and depth<3:
                l,b,h,t=bounds
                for x in (l,(l+h)/2):
                    for y in (b,(b+t)/2):
                        read((x,y,x+(h-l)/2,y+(t-b)/2),depth+1)
                return
            if len(features)>=1000:
                warnings.append(layer+' 일부 누락 가능')
            for f in features:
                props = f['properties']
                fid = str(props.get('id') or f['id'])
                if fid in seen:
                    continue
                seen.add(fid)
                kind = ('차도' if 'a3' in layer else props.get('name'))
                if kind not in ('차도','보도','자전거도로'):
                    continue
                code = str(props.get('roadtype',''))
                deck = kind == '차도' and code == '3'
                g = transform(project.transform,shape(f['geometry']))
                if (not deck and not g.has_z) or not g.is_valid or not area.intersects(g):
                    continue
                for p in get_parts(g.intersection(area)):
                    if p.geom_type!='Polygon' or p.area<1:
                        continue
                    p = p.simplify(.085)
                    coords = get_coordinates(p,include_z=True)
                    if not np.isfinite(coords).all() or np.max(np.abs(coords[:,2]))>2000:
                        if not deck:
                            continue
                        p = force_2d(p)
                        missing_decks.add(fid)
                    rows.append((kind,fid,p,code))
        try:
            read(area.bounds)
        except Exception as exc:
            warnings.append(layer+' 조회 미완료 '+type(exc).__name__)
    if missing_decks:
        warnings.append(f'정밀 차도 상판 후보 {len(missing_decks)}건 · 표고 근거 부족')
    return rows


def constraints(rows,water,fn,site,area,center,flat,water_records=(),*,regional=False,water_observations=None):
    """Retain bridge Z, keep uncertain road elevations out of the ground TIN.

    Sidewalk and cycle path edges anchor the ground at the carriageway Z beside them
    (1.0.1): mean of the nearest carriageway edge points within WALK_REACH, weighted
    by inverse distance. Their own surveyed Z sits a metre or more off the carriageway
    in places; as ground points it made a steep step at the curb, and the sidewalk
    raised on top stood like a wall. Dropping those points outright let stray contour
    points through as mounds under the sidewalk. The ground under a sidewalk is now
    the road surface and every sidewalk sits streets.WALK_LIFT above it. Without a
    carriageway within reach a sidewalk adds no ground points.
    """
    from scipy.spatial import cKDTree
    x0,y0=center
    result = dict(profiles=[],decks=[],deck_sources=[],deck_holds={},water=[],water_sources={},anchors=0)
    samples = []
    water_mask = unary_union(water)
    observed = {}
    if water_observations:
        from jijeokdo.site3d.observed_water import resolve
        observed, result['observedWater'] = resolve(
            water_observations, water, water_records, site, flat or regional, fn)
    for index,p in enumerate(water):
        record = water_records[index] if index < len(water_records) else None
        ident = supports.water_id(water_records, index)
        source = dict(heightEl=None, heightBasis=None, status='held', reason='물가 표고 근거 부족')
        result['water_sources'][ident] = source
        if p.intersects(site):
            source['reason'] = '사업대지와 수계가 중첩되어 지형 보정 보류'
            continue
        explicit = record.height_el if record else None
        if explicit is not None and math.isfinite(explicit):
            level, basis = float(explicit), '사용자 승인 표고'
        elif ident in observed:
            observation = observed[ident]
            source['observation'] = observation
            level = observation['heightEl']
            basis = f"관측·측량 표고 · {observation['stationId']} · {observation['observedAt']} · MODEL_EL"
        elif regional and record and record.kind == 'sea':
            estimate = _coastal_level(p,fn)
            if estimate is None:
                source['reason'] = '해안에서 이격된 광역 표고의 표본 또는 일관성 부족'
                continue
            level,count,mad,spread,distance = estimate
            basis = f'해안 경계에서 바다 쪽 {distance:g}m 이상 광역 표고 중앙값 · 조감용'
            source.update(samples=count,offshoreDistance=distance,mad=round(mad,4),spread=round(spread,4))
        elif flat or (record and record.kind != 'river'):
            source['reason'] = '승인 수위 또는 정밀 지형 근거 없음'
            continue
        else:
            # Prefer the actual bank over the clipping circle or artificial tile edge.
            width = 2. * p.area / p.length
            edge = get_coordinates(segmentize(shoreline(p,area),max(1.,min(10.,width))))
            if len(edge)<6:
                continue
            z = np.asarray(fn(edge))
            z = z[np.isfinite(z)]
            if len(z)<6 or np.ptp(np.percentile(z,[25,75]))>6.:
                source['reason'] = '물가 표고의 유효 표본 부족 또는 높이 변화 과다'
                continue
            level = float(np.percentile(z,WATER_PERCENTILE))
            basis = '정밀 지형의 실제 물가 하위 5백분위 추정'
        source.update(heightEl=level, heightBasis=basis, status='represented', reason=basis)
        result['water'].append([level,p.area,index])
        if flat:
            continue
        width = 2. * p.area / p.length
        for q in (p, p.buffer(-min(4., width*.15)), p.buffer(5).intersection(area)):
            for section in get_parts(q):
                if section.is_empty or section.geom_type!='Polygon':
                    continue
                for ring in (section.exterior, *section.interiors):
                    xy=get_coordinates(segmentize(ring.simplify(.1),max(1.,min(12.,width))))
                    samples.extend((x,y,float(h)) for (x,y),h in zip(xy,fn(xy)) if math.isfinite(h))
    if flat:
        return result,samples
    road_pts, walk_xy = [], []
    candidates = STRtree([force_2d(p) for kind,_,p,code in rows if kind=='차도' and str(code)=='3'])
    wet_levels = [level for level,_,_ in result['water']]
    wet_tree = STRtree([water[index] for _,_,index in result['water']])
    for kind,fid,p,code in rows:
        code = str(code)
        candidate = kind=='차도' and code=='3'
        if not p.has_z:
            if candidate:
                result['deck_holds'][str(fid)] = 'A3 원본 상판 표고 없음'
            continue
        coords = get_coordinates(p.exterior,include_z=True)
        delta = coords[:,2]-fn(coords[:,:2])
        median = float(np.nanmedian(delta))
        if not math.isfinite(median):
            continue
        bridge = False
        if candidate:
            outline = get_coordinates(p,include_z=True)
            nearest = cKDTree(outline[:,:2])
            faces = []
            clearances = []
            for tri in get_parts(constrained_delaunay_triangles(force_2d(p))):
                if tri.area<.001:
                    continue
                xy=get_coordinates(tri)[:3]
                ids=nearest.query(xy)[1]
                zs = outline[ids,2]
                touching = wet_tree.query(tri,predicate='intersects')
                if len(touching):
                    gradient = np.linalg.solve(xy[1:]-xy[0],zs[1:]-zs[0])
                    for i in touching:
                        overlap = wet_tree.geometries[i].intersection(tri)
                        if overlap.area > 1.e-6:
                            wet_z = zs[0] + (get_coordinates(overlap) - xy[0]) @ gradient
                            clearances.append(float(wet_z.min() - wet_levels[i]))
                faces.append([[x-x0,y-y0,float(z)] for (x,y),z in zip(xy,zs)])
            clearance = min(clearances,default=None)
            has_water_support = clearance is not None and clearance >= supports.DECK_CLEARANCE
            compatible = clearance is None or clearance > .05
            bridge = bool(faces) and compatible and (median > supports.DECK_CLEARANCE or has_water_support)
            if bridge:
                reason = 'A3 원본 표고와 지형 이격 확인'
                if has_water_support:
                    reason = f'A3 원본 표고와 확인된 수면 사이 최소 {clearance:.3f}m'
                result['deck_sources'].append(dict(id=f'deck:{fid}',source=str(fid),start=len(result['decks']),
                                                   count=len(faces),reason=reason,waterClearance=clearance))
                result['decks'].extend(faces)
            else:
                result['deck_holds'][str(fid)] = ('A3 상판과 확인된 수면의 표고가 충돌' if not compatible else
                                                  'A3 표고와 지형·수면 사이 이격 근거 부족')
        elif code not in ('3','4') and abs(median)<2.5:
            limit = supports.HEIGHT_TOLERANCE if candidates.query(p,predicate='intersects').size else 2.5
            for (x,y,z),dz in zip(coords,delta):
                pt = Point(x,y)
                if abs(dz)<=limit and site.distance(pt)>1 and not water_mask.covers(pt):
                    if kind=='차도':
                        road_pts.append((x,y,z))
                    else:
                        walk_xy.append((x,y))
        result['profiles'].append(['고가추정' if bridge else kind,fid,round(p.area,2),round(median,3),
                                   round(float(coords[:,2].min()),3),round(float(coords[:,2].max()),3)])
    if road_pts and walk_xy:
        road = np.array(road_pts)
        k = min(3,len(road))
        dist,idx = cKDTree(road[:,:2]).query(np.array(walk_xy),k=k,distance_upper_bound=WALK_REACH)
        dist,idx = dist.reshape(len(walk_xy),k),idx.reshape(len(walk_xy),k)
        for (x,y),d,i in zip(walk_xy,dist,idx):
            ok = np.isfinite(d)
            if ok.any():
                w = 1/np.maximum(d[ok],.5)
                samples.append((x,y,float((road[i[ok],2]*w).sum()/w.sum())))
                result['anchors']+=1
    # Carriageway points last: terrain() takes the latest sample in each 2 m cell first.
    samples.extend(road_pts)
    result['anchors'] += len(road_pts)
    return result,samples


def shoreline(p,area=None):
    """Polygon boundary minus the cut made by the modelling circle or box."""
    shore = p.boundary
    if area is not None:
        shore = shore.difference(area.boundary.buffer(.5))
    return shore


def flatten(nodes,water,levels,center,z0,site,band=None,area=None):
    """Set the water interior to its supported level while preserving banks and islands."""
    if not levels or not nodes:
        return
    band = WATER_BANK if band is None else band
    xy = np.asarray([p[:2] for p in nodes]) + center
    from shapely import covers, points
    locations = points(xy)
    protected = covers(site,locations)
    for h,_,index in levels:
        p = water[index]
        shore = shoreline(p,area)
        # Keep the usual bank profile except where it would span a narrow channel.
        width = 2.*p.area/p.length
        bank = max(.10,.175*width) if width < band else band
        for i in np.flatnonzero(covers(p,locations) & ~protected):
            d = shore.distance(locations[i]) if not shore.is_empty else bank
            z = nodes[i][2]+z0
            if d>=bank or z<=h:
                z = h
            else:
                z = h+(z-h)*(1-d/bank)
            nodes[i][2]=round(z-z0,4)


def context(data,rows,layers,site,local,building_geoms,area,support_model=None):
    details=data['detail']
    lines=defaultdict(list)
    for kind,fid,p,code in rows:
        parts = support_model.ground_parts(kind,fid,p,code) if support_model else ([p] if str(code)!='3' else [])
        for part in parts:
            for ring in [part.exterior,*part.interiors]:
                lines[kind].append([local(x,y) for x,y in segmentize(force_2d(ring),5).coords])
    details['lines']=dict(lines)
    # Illustrative canopy placement only within planned parks and outside conflicts.
    exclusion=STRtree([site,*building_geoms,*layers['water'],*(p for _,_,p,_ in rows)])
    trees=[]
    for park in layers['parks']:
        poly=park.buffer(-4)
        if poly.is_empty:
            continue
        l,b,r,t=poly.bounds
        for x in np.arange(l+3,r,16):
            for y in np.arange(b+3,t,16):
                q=Point(x+2*math.sin(y),y+2*math.cos(x))
                if poly.contains(q) and not len(exclusion.query(q,predicate='dwithin',distance=3)):
                    trees.append(local(q.x,q.y))
    details['trees']=trees



def _supported_lines(geom, area, local, support_model, ident, role, step, minimum):
    xy = force_2d(geom).intersection(area)
    if support_model is None:
        floor, label = supports.GROUND, ''
    else:
        floor, label = support_model.resolves(geom)
        if floor is None and not support_model.deck_tree.query(xy, predicate='intersects').size:
            xy = support_model.ground_clip(xy)
            floor = supports.GROUND
        if floor != supports.GROUND:
            support_model.record(ident,role,floor,'held' if floor is None else 'assigned',label)
    for line in get_parts(xy):
        if line.geom_type!='LineString' or line.length<=minimum:
            continue
        if floor == supports.GROUND:
            yield [local(x,y) for x,y in segmentize(line.simplify(.08),step).coords]
        elif floor is not None:
            yield from support_model.decks[floor].path(line,step)


def facilities(data,area,local,web,key,domain,support_model=None):
    import re,requests
    from shapely.geometry import box
    ll=Transformer.from_crs(5186,4326,always_xy=True)
    back=Transformer.from_crs(4326,5186,always_xy=True)
    result=data['detail']
    result.update(exits=[],markings=[],marking_ids=[])
    params=dict(key=key,domain=domain)
    try:
        r=requests.get('https://api.vworld.kr/req/search',params=dict(params,service='search',
            request='search',version='2.0',type='place',query='출입구',format='json',size=100,
            crs='EPSG:4326',bbox=','.join(map(str,ll.transform_bounds(*area.bounds)))),timeout=15).json()['response']
        if r['status'] not in ('OK','NOT_FOUND'):
            raise ValueError()
        for item in r.get('result',{}).get('items',[]):
            name=item['title']
            if not re.search(r'역 *[0-9-]+번 *출입구',name):
                continue
            q=item['point']
            x,y=back.transform(float(q['x']),float(q['y']))
            if area.contains(Point(x,y)) and (support_model is None or not support_model.over_water(Point(x,y))):
                result['exits'].append([name,local(x,y)])
    except Exception:
        data['mapWarnings'].append('지하철 출입구 조회 미완료')
    selected = {code for code in REVIEW_CODES
                if 'elements' not in data or line_key(code) in data['elements']}
    if not selected:
        return
    project=Transformer.from_crs(3857,5186,always_xy=True)
    seen=set()
    def collect(tile):
        if tile.is_empty:
            return
        rows=road_features(dict(params,service='WFS',request='GetFeature',
            version='1.1.0',typename='lt_l_b2surfacelinemark',output='application/json',
            srsname='EPSG:3857',maxfeatures=1000,bbox=','.join(map(str,web.transform_bounds(*tile.bounds)))),timeout=25)
        if len(rows)>=1000 and tile.area>100000:
            l,b,r,t=tile.bounds
            for x in (l,(l+r)/2):
                for y in (b,(b+t)/2):
                    collect(tile.intersection(box(x,y,x+(r-l)/2,y+(t-b)/2)))
            return
        if len(rows)>=1000:
            data['mapWarnings'].append('노면선 일부 누락 가능')
        for row in rows:
            props=row['properties']
            if props['id'] in seen or str(props['kind']) not in selected:
                continue
            seen.add(props['id'])
            geom=transform(project.transform,shape(row['geometry']))
            for line in _supported_lines(geom,area,local,support_model,props['id'],'노면 검토선',6.,.4):
                result['marking_ids'].append(str(props['id']))
                result['markings'].append([str(props['kind']),line])
    try:
        collect(area)
    except Exception:
        data['mapWarnings'].append('노면선 조회 미완료')

def dividers(data,area,local,web,key,domain,support_model=None):
    info=data['detail']
    info['median']=[]
    try:
        rows=road_features(dict(key=key,domain=domain,service='WFS',
            request='GetFeature',version='1.1.0',typename='lt_l_c3vehicleprotectionsafety',
            output='application/json',srsname='EPSG:3857',maxfeatures=1000,
            bbox=','.join(map(str,web.transform_bounds(*area.bounds)))),timeout=30)
        if len(rows)>=1000:
            data['mapWarnings'].append('중앙방호시설 최대 건수 도달')
        project=Transformer.from_crs(3857,5186,always_xy=True)
        for row in rows:
            if str(row['properties'].get('iscentral'))!='1':
                continue
            g=transform(project.transform,shape(row['geometry']))
            info['median'].extend(_supported_lines(g,area,local,support_model,row['properties'].get('id',''),
                                                   '중앙방호시설',5.,.5))
    except Exception:
        data['mapWarnings'].append('중앙방호시설 미조회')

def road_sections(rows):
    # Opposing pavement edges at a local normal. No design slope assumed.
    from shapely.geometry import LineString
    result=[]
    for kind,fid,poly,code in rows:
        if kind!='차도' or not poly.has_z:
            continue
        edge=poly.exterior
        polygon=force_2d(poly)
        for station in np.arange(4,edge.length,10):
            a=edge.interpolate(station)
            q=edge.interpolate(max(0,station-1))
            r=edge.interpolate(min(edge.length,station+1))
            dx,dy=r.x-q.x,r.y-q.y
            norm=math.hypot(dx,dy)
            if norm<.5:
                continue
            nx,ny=-dy/norm,dx/norm
            for sign in (-1,1):
                if not polygon.contains(Point(a.x+sign*nx*.1,a.y+sign*ny*.1)):
                    continue
                ray=LineString([(a.x+sign*nx*.1,a.y+sign*ny*.1),(a.x+sign*nx*60,a.y+sign*ny*60)])
                hits=[p for p in get_parts(polygon.boundary.intersection(ray)) if p.geom_type=='Point']
                if not hits:
                    continue
                hit=min(hits,key=a.distance)
                if edge.distance(hit)>.001:
                    continue
                b=edge.interpolate(edge.project(hit))
                width=a.distance(b)
                if 2.5<width<40:
                    result.append([fid,station,a.x,a.y,a.z,b.x,b.y,b.z,width,100*(b.z-a.z)/width])
    return result


def road_grades(rows, min_length=10.0):
    """Longitudinal and cross slope of each carriageway piece from its own edge Z.

    A plane is fitted to the polygon's 3D outline. The long side of the minimum
    rotated rectangle gives the running direction. ``rms`` shows how far the piece
    departs from one plane (curves, crests, junctions) and so how much to trust it.
    """
    result = []
    for kind,fid,poly,code in rows:
        if kind!='차도':
            continue
        xyz = get_coordinates(poly.exterior,include_z=True)[:-1]
        if len(xyz)<3 or not np.isfinite(xyz[:,2]).all():
            continue
        rect = get_coordinates(force_2d(poly).minimum_rotated_rectangle.exterior)
        sides = [rect[1]-rect[0],rect[2]-rect[1]]
        long_side = max(sides,key=lambda v:np.hypot(*v))
        length = float(np.hypot(*long_side))
        if length<min_length:
            continue
        ux,uy = long_side/length
        cx,cy = xyz[:,:2].mean(axis=0)
        A = np.column_stack([xyz[:,0]-cx,xyz[:,1]-cy,np.ones(len(xyz))])
        (a,b,c),*_ = np.linalg.lstsq(A,xyz[:,2],rcond=None)
        rms = float(np.sqrt(np.mean((A@[a,b,c]-xyz[:,2])**2)))
        result.append([fid,'고가추정' if code=='3' else '일반',round(length,2),
                       round(abs(100*(a*ux+b*uy)),3),round(abs(100*(-a*uy+b*ux)),3),
                       round(float(xyz[:,2].min()),3),round(float(xyz[:,2].max()),3),round(rms,3),
                       round(float(cx),3),round(float(cy),3)])
    return result

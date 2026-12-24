import detail,os
import elements
import grading
import math
import statistics
import json

import numpy as np
import city
from scipy.interpolate import LinearNDInterpolator
from shapely import get_parts, segmentize
from shapely.affinity import affine_transform
from shapely.geometry import Point, box


from site_data import AREA, CENTER, LL, WEB, OUT, configure, query, topo, RADIUS



X, Y = CENTER
WEST, SOUTH, EAST, NORTH = WEB.transform_bounds(*AREA.bounds)
WIDTH = 1536
HEIGHT = 1228

def uv(x, y):
    mx, my = WEB.transform(x, y)
    return [(mx-WEST)/(EAST-WEST), (NORTH-my)/(NORTH-SOUTH)]

def terrain(spec,site,layers,roads,water_records=(),water_observations=None,road_context=None):
    import seoul
    from scipy.spatial import Delaunay
    from shapely.geometry import MultiPoint
    clip = AREA.buffer(1800 if RADIUS>=400 else 150)
    folder = OUT.parent.parent/'수치지형도'
    if not any(folder.rglob('*.dxf')) and os.getenv('JIJEOK_TOPO'):
        folder = type(folder)(os.environ['JIJEOK_TOPO'])
    points,contours,spots = [],[],[]
    regional = False
    if spec['flat']:
        source = '평지 · 표고 미적용'
        fn = lambda x,y: 0.
    else:
        def read(folder):
            raw = topo.load(str(folder),CENTER,CENTER,clip_cad=box(*[(v-CENTER[i%2])*1000 for i,v in enumerate(clip.bounds)]))
            if not raw:
                raise ValueError('사용 가능한 표고 자료 없음')
            samples,lines,markers = [],[],[]
            for x,y,z in raw['spots']:
                p = (x/1000+X,y/1000+Y,z)
                samples.append(p)
                if AREA.covers(Point(p[:2])):
                    markers.append(p)
            for line,z,_ in raw['contours']:
                for part in get_parts(line):
                    if part.geom_type != 'LineString':
                        continue
                    g = affine_transform(part,[.001,0,0,.001,X,Y]).simplify(.15)
                    samples.extend((x,y,z) for x,y in segmentize(g,5).coords)
                    for section in get_parts(g.intersection(AREA)):
                        if section.geom_type=='LineString' and section.length>.02:
                            lines.append([[x-X,y-Y,z] for x,y in section.coords])
            if len(samples)<3 or not MultiPoint([p[:2] for p in samples]).convex_hull.covers(AREA):
                raise ValueError('표고 범위 부족')
            return samples,lines,markers,raw['crs']
        try:
            points,contours,spots,crs = read(folder)
            source = '작업본 수치지형도 DXF · '+crs+' → EPSG:5186'
        except ValueError as exc:
            print('로컬 수치지형도',exc,flush=True)
            if 180000<X<220000 and 530000<Y<575000:
                print('서울시 경사도 자료 확인 중',flush=True)
                try:
                    points,contours,spots,crs = read(seoul.extract())
                    source = seoul.SOURCE
                except seoul.SeoulSourceError as err:
                    print('서울시 지형 ·',err,flush=True)
                except Exception as err:
                    print('서울시 표고 범위 부족 또는 조회 실패',type(err).__name__,flush=True)
            if not points:
                if not spec.get('allowRegional'):
                    raise ValueError('수치지형도 DXF를 추가하거나 광역 지형 또는 평지를 선택하세요.')
                from jijeokdo.site3d.regional import samples, SOURCE, NOTICE
                try:
                    points = samples(AREA)
                except Exception as err:
                    raise ValueError(f'광역 지형 미확보 ({type(err).__name__}). 연결·rasterio를 확인하거나 평지로 생성하세요.') from err
                source = SOURCE
                regional = True
                (OUT/'광역지형_출처.txt').write_text(SOURCE+'\n'+NOTICE+'\nhttps://registry.opendata.aws/copernicus-dem/',encoding='utf-8-sig')
                print(source,flush=True)
        values = np.asarray(points)
        fn = LinearNDInterpolator(values[:,:2],values[:,2])
    info,extra = detail.constraints(roads,layers['water'],fn,site,AREA,CENTER,spec['flat'] or regional,
                                    water_records=water_records,regional=regional,
                                    water_observations=water_observations)
    z0 = round(float(fn(X,Y)),4)
    if not math.isfinite(z0):
        raise ValueError('중심 표고 없음')
    w,s,e,n = AREA.bounds
    step = max(5,math.ceil(math.sqrt(AREA.area/3600)))
    # Preserve source elevations and avoid near-coincident SketchUp vertices.
    nodes = {}
    grid=set()
    def put(x,y,z,interpolated=False):
        key = (round(x*10),round(y*10))
        if RADIUS and abs(math.hypot(x-X,y-Y)-RADIUS)<.0001:
            key = ('rim',round(x,5),round(y,5))
        if key not in nodes:
            nodes[key] = [round(x-X,5),round(y-Y,5),round(float(z)-z0,4),*uv(x,y)]
            if interpolated:
                grid.add(key)
        if not interpolated:
            grid.discard(key)
    if not spec['flat']:
        # Preserve the source terrain at and near the grading boundary.
        for poly in polygons(site):
            for ring in [poly.exterior,*poly.interiors]:
                for x,y in segmentize(ring,2).coords:
                    if AREA.boundary.distance(Point(x,y))>.25:
                        put(x,y,fn(x,y))
        # A surveyed spot takes precedence over a regular interpolation cell.
        # Preserve site edges and leave the original exclusion strip at the rim.
        for x,y,z in spots:
            if AREA.contains(Point(x,y)) and AREA.boundary.distance(Point(x,y))>.25:
                put(x,y,z)
        for x in np.arange(X-120,X+121,6):
            for y in np.arange(Y-120,Y+121,6):
                if AREA.contains(Point(x,y)) and AREA.boundary.distance(Point(x,y))>.25:
                    put(x,y,fn(x,y),True)
        occupied=set()
        for x,y,z in reversed(extra):
            cell=(round(x/2),round(y/2))
            if cell not in occupied and AREA.contains(Point(x,y)) and AREA.boundary.distance(Point(x,y))>.25:
                put(x,y,z)
                occupied.add(cell)
    if RADIUS:
        for x,y in AREA.exterior.coords[:-1]:
            put(x,y,fn(x,y))
        occupied = set()
        for x,y,z in [*spots,*points]:
            distance = math.hypot(x-X,y-Y)
            if distance >= RADIUS-.15:
                continue
            band = int(distance//100)
            spacing = max(.2,(band*100-180)/75)
            cell = (band,round((x-X)/spacing),round((y-Y)/spacing))
            if cell not in occupied:
                occupied.add(cell)
                put(x,y,z)
    else:
        for x,y,z in points:
            if w+.1<x<e-.1 and s+.1<y<n-.1:
                put(x,y,z)
    for x in np.linspace(w,e,math.ceil((e-w)/step)+1):
        for y in np.linspace(s,n,math.ceil((n-s)/step)+1):
            if not RADIUS or math.hypot(x-X,y-Y)<RADIUS-.15:
                put(x,y,fn(x,y),True)
    fill=[i for i,k in enumerate(nodes) if k in grid]
    nodes = list(nodes.values())
    detail.flatten(nodes,layers['water'],info['water'],CENTER,z0,site,area=AREA)
    for tri in info['decks']:
        for p in tri:
            p[2]-=z0
    xy = np.array([p[:2] for p in nodes])
    tin = Delaunay(xy)
    if road_context and not spec['flat'] and not regional and source==seoul.SOURCE:
        from jijeokdo.site3d import lane_elevation
        import shapely as sh
        parcels,buildings,network,warnings=road_context()
        try:
            mask=sh.union_all([sh.force_2d(g) for _,p,g in parcels if city.land_code(p.get('jibun'))==1])
            blockers=[g for _,_,g in buildings]+list(layers['water'])
            blockers.extend(sh.force_2d(g) for kind,_,g,code in roads if kind!='차도' or str(code) in ('3','4'))
            report=lane_elevation.refine(nodes,fill,tin.simplices,[X,Y,z0],network,
                                         polygons(mask),site,blockers)
        except (ValueError,TypeError,KeyError,IndexError,sh.errors.GEOSException,ArithmeticError,np.linalg.LinAlgError):
            warnings.append('인접 차로 표고 대조 실패 · 지형 보간값 유지')
        else:
            info['laneElevation']=report
            for change in report['changes']:
                node=nodes[change['node']]
                node[2]=round(change['afterEl']-z0,4)
                change['xyLocalM']=node[:2]
            print('양쪽 차로 기반 표고 보간',report['applied'],flush=True)
    interpolator = LinearNDInterpolator(tin,[p[2] for p in nodes])
    def local(x,y):
        h = float(interpolator(x-X,y-Y))
        if not math.isfinite(h):
            if RADIUS and math.hypot(x-X,y-Y)<=RADIUS+.0001:
                h = float(fn(x,y))-z0
            else:
                raise ValueError('지형 범위 밖 경계')
        return [round(x-X,5),round(y-Y,5),round(h,4)]
    return dict(detail=info,regional=regional,origin=[X,Y,z0],source=source,samples=len(points),nodes=nodes,
                triangles=tin.simplices.tolist(),spots=[[x-X,y-Y,z-z0] for x,y,z in spots],
                contours=[[[x,y,z-z0] for x,y,z in line] for line in contours]),local

def polygons(geom):
    return [p for p in get_parts(geom) if p.geom_type=='Polygon' and p.area>.0001]

def build(spec,site,parcel_rows=None,*,actual_args=None):
    configure()
    from site_data import coastline, vworld
    control = OUT.parent.parent/'수계확정.geojson'
    control_limit = 6 * 1024 * 1024
    try:
        raw_control = None
        if control.stat().st_size <= control_limit:
            with control.open('rb') as source:
                raw_control = source.read(control_limit + 1)
    except OSError:
        pass
    else:
        if raw_control is not None and len(raw_control) <= control_limit:
            control = OUT/control.name
            control.write_bytes(raw_control)
    layers,warnings,hydrology = city.context_with_hydro(
        query, AREA, coastline=coastline, controls_path=control)
    roads=detail.transport(AREA,WEB,vworld._key(),os.environ['VWORLD_DOMAIN'],warnings)
    print('정밀도로 차도·보도·자전거도로',len(roads),flush=True)
    print('브이월드 지적·건물 조회 중',flush=True)
    from concurrent.futures import ThreadPoolExecutor
    outside_distances=[]
    def collect(layer):
        if layer=='LP_PA_CBND_BUBUN':
            return parcel_rows if parcel_rows is not None else list(query(layer,beyond=outside_distances))
        return list(query(layer))
    with ThreadPoolExecutor(max_workers=3) as pool:
        parcels,buildings,addresses = pool.map(collect,('LP_PA_CBND_BUBUN','LT_C_BLDGINFO','LT_C_SPBD'))
    from shapely import prepare
    prepare(AREA)
    print('필지·건물·주소',len(parcels),len(buildings),len(addresses),flush=True)
    from shapely.geometry import shape
    from shapely import STRtree
    if not parcels:
        from jijeokdo.site3d.extent import ParcelCoverageError
        raise ParcelCoverageError(RADIUS,outside_distances)
    import streets
    lane_network=None
    def lane_context():
        nonlocal lane_network
        region=AREA.intersection(Point(*CENTER).buffer(streets.PAINT_RADIUS,quad_segs=32))
        issues=[]
        network=streets.wfs('lt_l_a2link',region,WEB,vworld._key(),os.environ['VWORLD_DOMAIN'],issues)
        lane_network=network,issues
        return parcels,buildings,network if not (issues or warnings) else [],warnings
    data,local = terrain(spec,site,layers,roads,water_records=hydrology.faces,
                         water_observations=getattr(actual_args,"actual_water",None),road_context=lane_context)
    data['ramps'] = spec.get('ramps',True)
    from jijeokdo.site3d import corrections, supports, water_output
    edits = corrections.read(OUT.parent.parent)
    data['detail']['sections']=detail.road_sections(roads)
    data['detail']['grades']=detail.road_grades(roads)
    def ring(line,detail=False):
        step = 2 if detail or RADIUS<400 else 12
        return [local(x,y) for x,y in segmentize(line,step).coords]
    data.update(radius=RADIUS,address=spec['name'],flat=spec['flat'],cadOrigin=spec['org'],
                site=[ring(line,True) for geo in spec['sites'] for poly in polygons(shape(geo))
                      for line in [poly.exterior,*poly.interiors]], parcels=[], buildings=[],
                siteArea=site.area, omitted=[], layers=[len(parcels),len(buildings),len(addresses)],
                elements=elements.enabled(spec.get('off')))
    support_model = supports.Model(data,layers['water'],roads,AREA,water_records=hydrology.faces)
    grading.clip_terrain(data,site)
    if not spec['flat'] and not data['regional']:
        grading.transition(data,site)
        lots = STRtree([g for _,_,g in parcels])
        from shapely import force_2d
        ways = [(kind,fid,force_2d(p)) for kind,fid,p,code in roads if code!='3']
        ways_tree = STRtree([p for _,_,p in ways])
        def neighbour(x,y):
            pt = Point(x,y)
            for i in ways_tree.query(pt,predicate='intersects'):
                return ways[i][0],ways[i][1]
            for i in lots.query(pt,predicate='intersects'):
                _,p,_ = parcels[i]
                jimok = (p.get('jibun') or '').strip()[-1:]
                return {'도':'도로','천':'하천','구':'구거','제':'제방','공':'공원'}.get(jimok,'대지'),p.get('pnu','')
            return '미확인',''
        grading.boundary(data,site,local,neighbour)
        grading.wall(data,site,local)
    for tri in data['grading']['outside']:
        for p in tri:
            if len(p)==3: p.extend(uv(X+p[0],Y+p[1]))
    data['linework'] = city.linework(layers,local)
    levees = [g for _,p,g in parcels if (p.get('jibun') or '').strip()[-1:]=='제']
    data['linework']['levee'] = city.linework({'levee':[q for g in levees for q in polygons(g if AREA.covers(g) else g.intersection(AREA))]},local)['levee']
    data['mapWarnings'] = warnings
    data['mapAreas'] = {k:round(sum(p.area for p in polys),2) for k,polys in layers.items()}
    print('하천망·공원녹지·계획도로', data['mapAreas'],warnings,flush=True)
    paint = city.LandMap(4096 if RADIUS>=400 else 2048,uv)
    for poly in layers['parks']:
        paint.polygon(poly,4)
    road_polygons = []
    for _,p,geom in parcels:
        code = city.land_code(p.get('jibun'))
        for poly in polygons(geom if AREA.covers(geom) else geom.intersection(AREA)):
            for line in [poly.exterior,*poly.interiors]:
                data['parcels'].append([p['pnu'],code==1,ring(line)])
            paint.polygon(poly,code)
            if code==1:
                road_polygons.append(poly)
    for kind,fid,p,code in roads:
        for part in support_model.ground_parts(kind,fid,p,code):
            if kind=='차도':
                road_polygons.append(part)
            paint.polygon(part,{'차도':1,'보도':9,'자전거도로':10}[kind])
    from jijeokdo.site3d.sidewalks import split_buildings
    surface_buildings, underground = split_buildings(buildings)
    detail.context(data,roads,layers,site,local,surface_buildings,AREA,support_model=support_model)
    detail.dividers(data,AREA,local,WEB,vworld._key(),os.environ['VWORLD_DOMAIN'],support_model=support_model)
    detail.facilities(data,AREA,local,WEB,vworld._key(),os.environ['VWORLD_DOMAIN'],support_model=support_model)
    surface = LinearNDInterpolator(np.array([q[:2] for q in data['nodes']]),[q[2] for q in data['nodes']])
    heights = lambda xy: surface(xy[:,0]-X,xy[:,1]-Y)
    print('도로 폭원 규칙·정밀 노면표시 생성 중',flush=True)
    strips = streets.generate(data,AREA,site,parcels,roads,surface_buildings,heights,
                              WEB,vworld._key(),os.environ['VWORLD_DOMAIN'],on=data['elements'],
                              underground=underground,edits=edits,local=local,support_model=support_model,
                              lane_network=lane_network)
    levels = {ident: {**row, 'height': row['heightEl'] - data['origin'][2]}
              for ident,row in data['detail']['water_sources'].items() if row['heightEl'] is not None}
    hydro = hydrology.model_data(local, levels)
    water = water_output.prepare(data, hydro, site, local)
    data['supports'] = support_model.report()
    rows = {row['id']: row for row in hydro['surfaces']}
    for support in data['supports']['surfaces']:
        if support['kind'] == 'water' and support['id'] in rows:
            row = rows[support['id']]
            if support['status'] == 'represented' and not row['surfaceOutput']:
                support.update(status='disabled' if 'water_surface' not in data['elements'] else 'held',
                               reason='수면 생성 꺼짐' if 'water_surface' not in data['elements'] else '수면 형상 출력 보류')
    water_output.separate_terrain(data, water, lambda x,y: uv(x+X,y+Y))
    if data.get('underpasses'):
        for tri in data['grading']['outside']:
            for p in tri:
                if len(p)==3:
                    p.extend(uv(X+p[0],Y+p[1]))
    for strip in strips:
        paint.polygon(strip,1)
        road_polygons.append(strip)
    from jijeokdo.site3d.bodies import footprint
    data['roadFootprint'] = footprint(road_polygons,CENTER)
    if spec.get('scene_mode') in ('geometry','projection'):
        data['greenFootprint'] = footprint(layers['parks'],CENTER)
    print('도로 규칙',data['streets']['stats'],flush=True)
    # The water entity owns its color. Unconfirmed or disabled water never becomes a raster fill.
    paint.finish({**layers, 'water': []},site,data['contours'],CENTER,OUT)
    append_buildings(data,buildings,addresses,site,ring,warnings)
    from jijeokdo.site3d import actual
    if actual_args is not None:
        actual.apply(data, actual_args, footprints=buildings, addresses=addresses, new_terrain=True)
        actual.record(OUT,data,spec)
    else:
        actual.provenance(OUT,data)
        (OUT/'model.json').write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding='utf8')
    print(data['source'], '면적',round(site.area,2),'지형',len(data['triangles']),'건물',len(data['buildings']),flush=True)
    return data


def append_buildings(data,buildings,addresses,site,ring,warnings,*,skip_void=False):
    from shapely import STRtree
    tree = STRtree([g for _,_,g in addresses])
    from jijeokdo.site3d.building_solid import COURTYARD_CLEARANCE_M, separate_courtyards
    rows = sorted(buildings,key=lambda row:float(row[1]['height'] or 0),reverse=True)
    accepted = set()
    index = STRtree([r[2] for r in rows])
    for idx,(fid,p,g) in enumerate(rows):
        actual = float(p['height'] or 0)
        floors = int(p['grnd_flr'] or 0)
        if actual<=0 and floors<=0:
            data['omitted'].append([fid,'높이·층수 없음'])
            continue
        if any(g.intersection(rows[i][2]).area/g.union(rows[i][2]).area>.90 for i in index.query(g) if i in accepted):
            data['omitted'].append([fid,'중복'])
            continue
        accepted.add(idx)
        match = max((addresses[i] for i in tree.query(g)),key=lambda row:g.intersection(row[2]).area,default=None)
        addr = match[1]['bd_mgt_sn'] if match and g.intersection(match[2]).area/g.union(match[2]).area>.55 else ''
        iou = g.intersection(match[2]).area/g.union(match[2]).area if match else 0.
        offset = g.centroid.distance(match[2].centroid) if match and iou else -1.
        for poly in polygons((g if AREA.covers(g) else g.intersection(AREA)).simplify(.035)):
            if poly.area<.15:
                data['omitted'].append([fid,'영역 가장자리 조각'])
                continue
            original_area = poly.area
            poly, clearance_status, minimum_gap = separate_courtyards(poly)
            if clearance_status == '분리':
                warnings.append(f'{fid} 건물 중정 접점 분리 · 실제 최소 간격 {minimum_gap*1000:.3f}mm · '
                                f'허용 변위 {COURTYARD_CLEARANCE_M*1000:g}mm · '
                                f'중정 면적 {poly.area-original_area:.8f}㎡ 감소')
            elif clearance_status == '보류':
                warnings.append(f'{fid} 건물 중정 접점 보류 · {COURTYARD_CLEARANCE_M*1000:g}mm 분리로 중정 보존을 확인할 수 없음')
            try:
                exterior = ring(poly.exterior)
            except ValueError:
                if not skip_void:
                    raise
                data['omitted'].append([fid,'지형 공백'])
                continue
            base = statistics.median(pt[2] for pt in exterior[:-1])
            target = poly.intersection(site).area > poly.area*.5
            loops = [[[x-X,y-Y] for x,y in line.coords[:-1]] for line in [poly.exterior,*poly.interiors]]
            data['buildings'].append(dict(id=fid,name=p['bld_nm'] or fid,addr=addr,
                loops=loops,base=base,height=actual if actual>0 else floors*3.3,
                foot=min(pt[2] for pt in exterior),estimated=actual<=0,floors=floors,target=target,clipped=not AREA.covers(g)))
            data['buildings'][-1].update(usage=p.get('usability') or '',facade_source='none',iou=round(iou,4),offset_m=round(offset,3),review=iou<.75 or offset>2)

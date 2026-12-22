"""Write local CAD millimetres with the original workbook XY origin and EL in Z."""
import csv
import json
import ezdxf
from pathlib import Path
from jijeokdo.cad_versions import dxf_version


def ground_paint(streets):
    for role in ('mark_rule','mark_hd'):
        for color,faces in (streets.get(role) or {}).items():
            skipped = set()
            for row in streets.get('supported_outputs',[]):
                if row['role']==role and row.get('color')==color:
                    skipped.update(range(row['start'],row['start']+row['count']))
            layer = f'AUTO_PAINT_{role.upper()}_{color.upper()}'
            yield layer,color,[face for i,face in enumerate(faces) if i not in skipped]


def support_attribute(entity, ident, kind):
    entity.set_xdata('SITEPLAN_SITE', [(1000, ident), (1000, kind)])
    return entity


def _water_geometry(doc, space, data, point):
    hydro = data.get('hydro') or {}
    for layer, color in (('WATER_SURFACE', 151), ('WATER_SHORE', 142), ('WATER_BANK_JOIN', 94),
                         ('WATER_CANDIDATE_WORLDCOVER', 141)):
        doc.layers.add(layer, color=color)
    for row in hydro.get('surfaces', []):
        ident = row['id']
        if row.get('surfaceOutput'):
            for role, layer in (('triangles', 'WATER_SURFACE'), ('bankFaces', 'WATER_BANK_JOIN')):
                for face in row.get(role, []):
                    entity = space.add_3dface([point(p) for p in face], dxfattribs={'layer': layer})
                    support_attribute(entity, ident, role)
        if row.get('shoreOutput'):
            for line in row['shore']:
                points = [point([x, y, row['height']]) for x, y in line]
                entity = space.add_polyline3d(points, dxfattribs={'layer': 'WATER_SHORE'})
                support_attribute(entity, ident, 'shore')
    for row in hydro.get('candidates', []):
        for line in row.get('reviewLines', []):
            entity = space.add_polyline3d([point(p) for p in line], close=True,
                                           dxfattribs={'layer': 'WATER_CANDIDATE_WORLDCOVER'})
            support_attribute(entity, row['id'], 'candidate')


def _supported_road_geometry(doc, space, streets, point):
    layers = {'walk_hd': ('ELEVATED_WALK', 8), 'mark_hd': ('ELEVATED_MARK', 7),
              'guards': ('ELEVATED_GUARD', 8)}
    for row in streets.get('supported_outputs', []):
        role = row['role']
        if role not in layers:
            continue
        layer, color = layers[role]
        if layer not in doc.layers:
            doc.layers.add(layer, color=color)
        if role == 'guards':
            shapes = streets['furniture'][role]
        elif role == 'mark_hd':
            shapes = streets[role][row['color']]
        else:
            shapes = streets[role]
        for shape in shapes[row['start']:row['start'] + row['count']]:
            points = [point(p) for p in shape]
            entity = (space.add_polyline3d(points, dxfattribs={'layer': layer}) if role == 'guards'
                      else space.add_3dface(points, dxfattribs={'layer': layer}))
            support_attribute(entity, row['support'], role)


def review_map(folder, data):
    """A local report from the very same XY meshes passed to SketchUp."""
    st = data.get('streets') or {}
    rows = st.get('crossing_audit')
    if not rows:
        return
    x,y = data['origin'][:2]
    def paths(rings):
        for ring in rings:
            if len(ring)<3:
                continue
            xs,ys = zip(*[p[:2] for p in ring])
            if min(xs)>790 or max(xs)<-790 or min(ys)>790 or max(ys)<-790:
                continue
            yield 'M'+' '.join(f'{u:.2f},{-v:.2f}' for u,v in zip(xs,ys))+'Z'
    def layer(rings):
        return ''.join(paths(rings))
    layers = [
        ['#637487',layer([r for _,is_road,r in data['parcels'] if is_road])],
        ['#637487',layer(data['detail']['lines'].get('차도',[]))],
        ['#c0c9d1',layer([r for b in data['buildings'] for r in b['loops']])],
        ['#eed5a7',layer(st['walk_rule'])],
        ['#9bc6ce',layer(st.get('walk_edge',[]))],
        ['#b6d7b2',layer(st['walk_hd'])],
        ['#77c8b6',layer(data['site'])],
    ]
    for key,color in [('white','#ffffff'),('yellow','#ffcf43'),('blue','#60c2ff')]:
        layers.append([color,layer(st['mark_hd'].get(key,[])+st['mark_rule'].get(key,[]))])
    ref=st.get('references',{})
    (folder/'도로보정기준.json').write_text(json.dumps({k:r['hash'] for k,r in ref.items()}),encoding='utf8')
    payload = json.dumps(dict(rows=rows, origin=[x,y], layers=layers, ref=ref, run=folder.name,
                              approaches=st.get('approaches',[]), bars=st.get('bars_xy',{})),
                         ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    source = Path(__file__).with_name('crossing_review.html').read_text(encoding='utf8')
    (folder/'횡단보도검토.html').write_text(source.replace('/*DATA*/null',payload),encoding='utf8')


def export(folder: Path, data, *, verify_paint=False):
    doc = ezdxf.new(dxf_version())
    doc.units = 4
    doc.appids.add('SITEPLAN_SITE')
    space = doc.modelspace()
    x,y,z = data['origin']
    east,north = data['cadOrigin']

    def point(p):
        return ((p[0]+x-east)*1000,(p[1]+y-north)*1000,(p[2]+z)*1000)

    def want(key):
        return data.get('elements') is None or key in data['elements']

    if 'hydro' in data:
        _water_geometry(doc, space, data, point)
    for name,color in [('SITE_BOUNDARY',1),('SITE_TIN',30),('SURROUND_TIN',8),
                       ('CONTOUR',94),('SPOT',3),('BUILDING_TOP',7),('TOP_ESTIMATED',9)]:
        doc.layers.add(name,color=color)
    for key,lines in data.get('linework',{}).items():
        if key == 'water' and 'hydro' in data and not want('review'):
            continue
        name,color = {'water':('WATER_NETWORK',5),'parks':('PARK_PLAN',3),
                      'plans':('ROAD_PLAN',6),'levee':('LEVEE_PARCEL',30)}[key]
        doc.layers.add(name,color=color)
        for ring in lines:
            space.add_polyline3d([point(p) for p in ring[:-1]],close=True,dxfattribs={'layer':name})
    if 'detail' in data:
        info=data['detail']
        with (folder/'차도횡단검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['차도ID','경계누가거리m','시작X5186','시작Y5186','시작EL','종료X5186','종료Y5186','종료EL','단면폭m','양단평균경사%'])
            writer.writerows(info.get('sections',[]))
        doc.layers.add('ROAD_SECTION_Z',color=4)
        for row in info.get('sections',[]):
            space.add_line(*[((row[i]-east)*1000,(row[i+1]-north)*1000,row[i+2]*1000) for i in (2,5)],dxfattribs={'layer':'ROAD_SECTION_Z'})
        with (folder/'도로종단검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['차도ID','구분','길이m','종단경사%','횡단경사%','최저EL','최고EL','평면 잔차RMSm','중심X5186','중심Y5186'])
            writer.writerows(info.get('grades',[]))
        with (folder/'도로표고검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['구분','원본ID','면적㎡','원지형 대비 Z중앙차m','최저EL','최고EL'])
            writer.writerows(info['profiles'])
        if data.get('streets'):
            with (folder/'횡단보도검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['원본ID','중심X5186','중심Y5186','원본수정일','방향 근거','막대수','판정'])
                writer.writerows(data['streets'].get('crossing_audit',[]))
            st = data['streets']
            _supported_road_geometry(doc, space, st, point)
            if verify_paint:
                for layer,color,faces in ground_paint(st):
                    if faces:
                        doc.layers.add(layer,color={'yellow':2,'white':7,'blue':5}[color])
                        for face in faces:
                            entity = space.add_3dface([point(p) for p in face],dxfattribs={'layer':layer})
                            support_attribute(entity,'ground','paint')
            with (folder/'노면도색검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['종류','대표X5186','대표Y5186','제외 사유'])
                writer.writerows(st.get('paint_audit',[]))
            with (folder/'차로간격검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['구분선ID','인접선ID','최소점X5186','최소점Y5186',
                                 '원본 최소 축간격m','처리 후 최소 축간격m','처리'])
                writer.writerows(st.get('lane_audit',[]))
            with (folder/'보도경계검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['중간점X5186','중간점Y5186','경계길이m','후보판정(건물 등 차감 전)'])
                writer.writerows(st.get('edge_audit',[]))
            with (folder/'지하건물검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['횡단보도 원본ID','지상 충돌에서 뺀 지하 건물ID','횡단보도 최종판정'])
                for row,ids in zip(st.get('crossing_audit',[]),st.get('underground_hits',[])):
                    for fid in ids:
                        writer.writerow([row[0],fid,row[-1]])
            with (folder/'횡단접속검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['횡단보도ID','끝','접속X5186','접속Y5186','첫 막대 중심 이격m','판정'])
                writer.writerows(st.get('approaches',[]))
            if st.get('walk_edge'):
                doc.layers.add('WALK_EDGE_EST',color=154)
                for poly in st['walk_edge']:
                    if len(poly)==4:
                        space.add_line(point(poly[2]),point(poly[3]),dxfattribs={'layer':'WALK_EDGE_EST'})
            review_map(folder,data)
            with (folder/'도로폭원규칙검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['도로명','도로명주소 도로폭m','지적 실측폭m','적용 규칙','구간 길이m','보도 좌m','보도 우m',
                                 '중앙선','편도 차로수','정밀도로 보도로 대체(측점)','사업지 30m 이내'])
                writer.writerows([[("'"+r[0]) if str(r[0]).startswith(('+','-','=','@')) else r[0],*r[1:]]
                                  for r in data['streets']['report']])
        for kind,name in [('차도','DRIVEWAY'),('보도','WALKWAY'),('자전거도로','CYCLEWAY')]:
            doc.layers.add(name,color=8)
            for line in info['lines'].get(kind,[]):
                space.add_polyline3d([point(v) for v in line[:-1]],close=True,dxfattribs={'layer':name})
        doc.layers.add('MEDIAN',color=2)
        for line in info.get('median',[]):
            space.add_polyline3d([point(v) for v in line],dxfattribs={'layer':'MEDIAN'})
        doc.layers.add('SUBWAY_POI',color=5)
        for title,v in info.get('exits',[]):
            space.add_text(title,height=900,dxfattribs={'layer':'SUBWAY_POI'}).set_placement(point(v))
        for code in sorted({code for code, _ in info.get('markings', [])}):
            doc.layers.add('MARK_'+code,color=2 if code=='501' else 7)
        for code,line in info.get('markings',[]):
            space.add_polyline3d([point(v) for v in line],dxfattribs={'layer':'MARK_'+code})
        doc.layers.add('ELEVATED_EST',color=30)
        if want('decks'):
            deck_ids = {}
            for row in info.get('deck_sources', []):
                for index in range(row['start'], row['start'] + row['count']):
                    deck_ids[index] = row['id']
            for index, triangle in enumerate(info['decks']):
                entity = space.add_3dface([point(v) for v in triangle], dxfattribs={'layer': 'ELEVATED_EST'})
                if index in deck_ids:
                    support_attribute(entity, deck_ids[index], 'deck')
    if data.get('underpasses') and want('underpass'):
        for kind,layer in [('floor','UNDERPASS_RAMP'),('walls','UNDERPASS_WALL'),('portal','UNDERPASS_PORTAL'),
                           ('tunnel','UNDERPASS_ROAD'),('lining','UNDERPASS_LINING')]:
            doc.layers.add(layer,color=8)
            for entry in data['underpasses']:
                for tri in entry.get(kind,[]):
                    entity = space.add_3dface([point(v) for v in tri], dxfattribs={'layer': layer})
                    if entry.get('supportId'):
                        support_attribute(entity, entry['supportId'], kind)
    if data.get('radius'):
        doc.layers.add('MODEL_RADIUS',color=4)
        space.add_circle(((x-east)*1000,(y-north)*1000,0),data['radius']*1000,
                         dxfattribs={'layer':'MODEL_RADIUS'})
    grade = data.get('grading',{})
    if grade.get('edges'):
        from .grading import balance, band
        level = balance(data)
        with (folder/'경계높이차검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['구간','시작X5186','시작Y5186','종료X5186','종료Y5186','길이m','인접 구분','인접 ID',
                             '인접 지반EL','계획고EL(균형고)','높이차m(계획-인접)','검토 구분'])
            for i,(ax,ay,bx,by,length,ground,kind,ident) in enumerate(grade['edges'],1):
                dh = level-ground
                writer.writerow([i,round(ax+x,3),round(ay+y,3),round(bx+x,3),round(by+y,3),length,kind,
                                 ("'"+ident) if ident else '',round(ground+z,3),round(level+z,3),round(dh,3),band(dh)])
        doc.layers.add('BOUNDARY_DH',color=1)
        for ax,ay,bx,by,length,ground,kind,ident in grade['edges']:
            if abs(level-ground)>1.0:
                space.add_line(point([ax,ay,ground]),point([bx,by,ground]),dxfattribs={'layer':'BOUNDARY_DH'})
    for name,kind in [('SITE_TIN','inside'),('SURROUND_TIN','outside')]:
        for triangle in data['grading'][kind]:
            entity = space.add_3dface([point(v) for v in triangle], dxfattribs={'layer': name})
            if 'supports' in data:
                support_attribute(entity, 'ground', kind)
    for line in data['site']:
        space.add_polyline3d([point(v) for v in line[:-1]],close=True,dxfattribs={'layer':'SITE_BOUNDARY'})
    for line in data['contours']:
        space.add_polyline3d([point(v) for v in line],dxfattribs={'layer':'CONTOUR'})
    for p in data['spots']:
        space.add_point(point(p),dxfattribs={'layer':'SPOT'})
    with (folder/'건물검토.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['건물 ID','건물명','주소 건물번호','높이(m)','높이 근거','지상층','대지 대상','경계 절단','윤곽 일치도','중심 차이(m)','대조 필요'])
        for b in data['buildings']:
            name = 'TOP_ESTIMATED' if b['estimated'] else 'BUILDING_TOP'
            for loop in b['loops']:
                pts = [point([a,c,b['base']+b['height']]) for a,c in loop]
                space.add_polyline3d(pts,close=True,dxfattribs={'layer':name})
            title = str(b['name'])
            if title.lstrip().startswith(('+','-','=','@')):
                title = "'"+title
            writer.writerow([b['id'],title,("'"+str(b['addr'])) if b['addr'] else '',
                             b['height'],'층수×3.3m' if b['estimated'] else b.get('heightSource','GIS 높이'),
                             b['floors'],b['target'],b['clipped'],b['iou'],
                             b['offset_m'] if b['offset_m']>=0 else '',b['review']])
    doc.saveas(folder/'대지지형_3D.dxf')

"""Rectified, user-provided photo materials. No image search or network access."""
from collections import Counter
import base64
import csv
import hashlib
from io import BytesIO
import math
from pathlib import Path, PureWindowsPath

import numpy as np
from PIL import Image, ImageOps
from shapely import constrained_delaunay_triangles
from shapely.geometry import Polygon


MAX_COUNT = 32
MAX_PIXELS = 24_000_000
MAX_SIDE = 1536
MAX_TOTAL = 24 * 1024**2
MAX_FILE = 32 * 1024**2
LAYER = '35_건물사진'
OFFSET_M = .01  # Rhino decals only. The original extrusion is never moved.


def _registry(data):
    buildings = data.get('buildings', [])
    counts = Counter(str(b['id']) for b in buildings)
    detailed = {str(x['id']) for x in (data.get('glbBuildings') or {}).get('items', [])}
    detailed.update(str(fid) for r in data.get('landmarks',[]) if r.get('kind')=='building'
                    for fid in r['buildingIds'])
    for i, b in enumerate(buildings):
        key = str(b['id'])
        reason = ('중복 식별자' if counts[key] != 1 else
                  '기존 상세 모델' if key in detailed else
                  '사업대지 내 건물' if b.get('target') else
                  '범위에서 잘린 건물' if b.get('clipped') else '')
        yield key, b, i, reason


def _edge(loop, i, ccw):
    a, b = list(loop[i]), list(loop[(i+1) % len(loop)])
    if not ccw:
        a, b = b, a
    return a, b


def index_rows(data):
    """Wall coordinates in camera left-to-right order. Azimuth is outward."""
    x0, y0 = data['origin'][:2]
    for key, b, _, reason in _registry(data):
        loop = b['loops'][0]
        ccw = Polygon(loop).exterior.is_ccw
        for i in range(len(loop)):
            a,bp = _edge(loop,i,ccw)
            dx, dy = bp[0]-a[0], bp[1]-a[1]
            width = math.hypot(dx,dy)
            why = reason or ('면 폭 10 cm 미만' if width < .1 else '')
            yield dict(buildingId=key, name=str(b.get('name') or ''), edge=i,
                       leftX=round(x0+a[0],4), leftY=round(y0+a[1],4),
                       rightX=round(x0+bp[0],4), rightY=round(y0+bp[1],4),
                       width=round(width,3), height=round(b['height'],3),
                       azimuth=round(math.degrees(math.atan2(dy,-dx)) % 360,2) % 360,
                       usable=not why, reason=why)


def _cell(value):
    if not isinstance(value,str):
        return value
    s = ' '.join(value.split())
    return "'"+s if s.startswith(('=','-','+','@')) else s


def write_index(folder, data):
    path = Path(folder)/'외벽사진_면목록.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as fp:
        out = csv.writer(fp)
        out.writerow(['건물ID','건물명','외벽번호(0부터)','왼쪽X(5186)','왼쪽Y(5186)',
                      '오른쪽X(5186)','오른쪽Y(5186)','폭(m)','높이(m)','바깥방위각(북0°)','사용가능','보류사유'])
        for row in index_rows(data):
            out.writerow([_cell(v) for v in row.values()])
    return path


def _frame(buildings, row):
    key = row.get('buildingId')
    if not isinstance(key, str) or key not in buildings:
        raise ValueError('외벽사진 대상 건물 ID를 확인하세요.')
    b, idx, reason = buildings[key]
    if reason:
        raise ValueError('외벽사진 적용 불가 · '+reason)
    loops = b['loops']
    poly = Polygon(loops[0],loops[1:])
    base, height = b['base'], b['height']
    if not poly.is_valid or poly.area < .01 or not math.isfinite(base+height) or height < .1:
        raise ValueError('건물 형상과 높이를 확인하세요.')
    item = dict(buildingId=key,index=idx)
    if row.get('roof') is True and 'edge' not in row:
        west,south,east,north = poly.bounds
        top = base+height
        item.update(roof=True,plane=[[west,south,top],[east,south,top],[west,north,top]])
    elif type(row.get('edge')) is int and 'roof' not in row and 0 <= row['edge'] < len(loops[0]):
        a, z = _edge(loops[0], row['edge'], poly.exterior.is_ccw)
        if math.dist(a,z) < .1:
            raise ValueError('사진을 적용할 외벽 폭이 10 cm 미만입니다.')
        item.update(edge=row['edge'],plane=[[*a,base],[*z,base],[*a,base+height]])
    else:
        raise ValueError('외벽 번호 edge 또는 지붕 지정 roof 중 하나를 확인하세요.')
    return item


def _image_path(root, value):
    if not isinstance(value,str) or not value.strip() or '\x00' in value:
        raise ValueError('외벽사진의 상대경로를 지정하세요.')
    name = PureWindowsPath(value)
    if (name.anchor or '..' in name.parts or ':' in value or name.is_reserved()
            or name.suffix.lower() not in {'.png','.jpg','.jpeg'}):
        raise ValueError('설정 폴더 내부의 PNG 또는 JPEG만 선택하세요.')
    path = root.joinpath(*name.parts).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('설정 폴더 내부에 지정한 사진이 없습니다.')
    return path


def _rectify(img, corners, plane):
    try:
        points = np.asarray(corners, dtype=float)
    except (TypeError,ValueError):
        raise ValueError('사진의 네 꼭짓점을 확인하세요.') from None
    if (points.shape!=(4,2) or not np.isfinite(points).all() or points.min()<0
            or np.any(points>np.asarray(img.size))):
        raise ValueError('사진의 네 꼭짓점은 이미지 범위 안에 있어야 합니다.')
    # Pixel Y increases downwards. TL, TR, BR, BL must describe a convex quad.
    poly = Polygon(points)
    if (not poly.is_valid or poly.area<16 or not poly.exterior.is_ccw or
            len(poly.convex_hull.exterior.coords)!=5):
        raise ValueError('사진 꼭짓점을 좌상·우상·우하·좌하 순서로 지정하세요.')
    width, height = [math.dist(plane[0],p) for p in plane[1:]]
    scale = min(MAX_SIDE/max(width,height),math.sqrt(poly.area/(width*height)))
    w,h = max(2,round(width*scale)),max(2,round(height*scale))
    a = []
    for (u,v),(x,y) in zip([(0,0),(w,0),(w,h),(0,h)],points):
        a.extend(([u,v,1,0,0,0,-x*u,-x*v],[0,0,0,u,v,1,-y*u,-y*v]))
    try:
        coeffs = np.linalg.solve(a,points.ravel())
    except np.linalg.LinAlgError:
        raise ValueError('사진 원근 보정 기준을 확인하세요.') from None
    if not np.isfinite(coeffs).all():
        raise ValueError('사진 원근 보정이 불안정합니다.')
    return img.transform((w,h),Image.Transform.PERSPECTIVE,coeffs,Image.Resampling.BICUBIC)


def _read(path, row, plane):
    try:
        with path.open('rb') as fp:
            raw = fp.read(MAX_FILE+1)
        if len(raw)>MAX_FILE:
            raise ValueError('사진 파일은 32 MiB 이하여야 합니다.')
        with Image.open(BytesIO(raw),formats=['PNG','JPEG']) as source:
            if (min(source.size)<2 or source.width*source.height>MAX_PIXELS or
                    getattr(source,'n_frames',1)!=1):
                raise ValueError('2,400만 화소 이하의 단일 사진을 선택하세요.')
            img = ImageOps.exif_transpose(source).convert('RGB')
            if 'corners' in row:
                img = _rectify(img,row['corners'],plane)
            img.thumbnail((MAX_SIDE,MAX_SIDE),Image.Resampling.LANCZOS)
            buf = BytesIO()
            # Discard EXIF, GPS, ICC, comments and source filenames.
            Image.frombytes('RGB',img.size,img.tobytes()).save(buf,'PNG')
            return buf.getvalue(), list(img.size)
    except (OSError, Image.DecompressionBombError, SyntaxError):
        raise ValueError('사진을 읽을 수 없습니다. PNG 또는 JPEG 원본을 확인하세요.') from None


def clear(data):
    data.pop('facades',None)
    for row in data.get('buildings',[]):
        if row.get('facade_source')=='photo':
            row['facade_source']='none'


def prepare(folder, data, rows, asset_dir):
    """Produce a self-contained bounded asset set, atomically after validation."""
    if not isinstance(rows,list) or len(rows)>MAX_COUNT:
        raise ValueError('사진 대상은 최대 32면까지 지정하세요.')
    if not rows:
        clear(data)
        return {}
    if data.get('scene_mode') != 'projection':
        raise ValueError('건물 사진은 영상 투영에서 사용할 수 있습니다.')
    buildings = {key:(b,i,reason) for key,b,i,reason in _registry(data)}
    images, items, total, used = {}, [], 0, set()
    root = Path(asset_dir).resolve()
    roofs = {str(fid) for r in data.get('landmarks',[]) if r.get('kind')=='roof'
             for fid in r['buildingIds']}
    for row in rows:
        if not isinstance(row,dict) or row.keys()-{'buildingId','edge','roof','credit','image','corners'}:
            raise ValueError('외벽사진 설정의 항목 이름을 확인하세요.')
        item = _frame(buildings,row)
        if item.get('roof') and item['buildingId'] in roofs:
            raise ValueError('상세 지붕과 평지붕 사진을 동시에 적용할 수 없습니다.')
        slot = item['index'],item.get('edge')
        if slot in used:
            raise ValueError('같은 면에 여러 사진을 적용할 수 없습니다.')
        used.add(slot)
        credit = row.get('credit','')
        if (not isinstance(credit,str) or len(credit)>160 or not credit.isprintable()
                or '\\' in credit or ':/' in credit and not credit.startswith('https://')):
            raise ValueError('사진 출처는 개인 경로를 제외한 160자 이내의 한 줄로 입력하세요.')
        raw,size = _read(_image_path(root,row.get('image')),row,item['plane'])
        digest = hashlib.sha256(raw).hexdigest()
        if digest not in images:
            total += len(raw)
            if total>MAX_TOTAL:
                raise ValueError('변환한 사진 합계가 24 MiB를 초과합니다. 사진 수나 해상도를 줄이세요.')
            images[digest] = base64.b64encode(raw).decode('ascii')
        item.update(sha256=digest,size=size,credit=credit,rectified='corners' in row)
        items.append(item)
    result = dict(version=1, items=items, images=images)
    clear(data)
    for item in items:
        data['buildings'][item['index']]['facade_source']='photo'
    data['facades'] = result
    return result


def _payload(data):
    value = data.get('facades')
    if not value or data.get('scene_mode') != 'projection':
        return [],{}
    items, images = value.get('items'), value.get('images')
    if (value.get('version')!=1 or not isinstance(items,list) or not 0<len(items)<=MAX_COUNT
            or not isinstance(images,dict) or len(images)>len(items)):
        raise ValueError('건물 사진 정보 오류')
    buildings = {key:(b,i,reason) for key,b,i,reason in _registry(data)}
    payload, sizes, total, used = {}, {}, 0, set()
    for item in items:
        frame = _frame(buildings,item)
        slot = frame['index'],frame.get('edge')
        if slot in used or any(item.get(k)!=v for k,v in frame.items()):
            raise ValueError('기존 건물과 사진 대응면이 달라졌습니다.')
        used.add(slot)
        key = item['sha256']
        if key not in payload:
            encoded = images.get(key)
            if not isinstance(encoded,str) or len(encoded) > 4*((MAX_TOTAL-total+2)//3):
                raise ValueError('건물 사진 데이터가 없거나 너무 큽니다.')
            raw = base64.b64decode(encoded,validate=True)
            total += len(raw)
            if total>MAX_TOTAL or hashlib.sha256(raw).hexdigest()!=key:
                raise ValueError('외벽사진 지문이 변경되었습니다.')
            with Image.open(BytesIO(raw),formats=['PNG']) as image:
                if image.mode!='RGB' or max(image.size)>MAX_SIDE:
                    raise ValueError('외벽사진 형식 오류')
                sizes[key] = list(image.size)
                image.verify()
            payload[key] = raw
        if item.get('size')!=sizes[key]:
            raise ValueError('외벽사진 크기 불일치')
    if len(payload)!=len(images):
        raise ValueError('사용하지 않는 건물 사진이 있습니다.')
    return items,payload


def _mesh_data(item, b):
    # Rhino extrusions cannot carry a distinct material for each facade.
    # Keep the editable extrusion and display a tagged surface 10 mm in front.
    a, x, y = np.asarray(item['plane'],dtype=float)
    u,v = x-a,y-a
    normal = np.cross(u,v)
    normal /= np.linalg.norm(normal)
    if 'edge' in item:
        return ((np.array([a,x,x+v,y])+normal*OFFSET_M).tolist(),[(0,1,2),(0,2,3)],
                [(0.,0.),(1.,0.),(1.,1.),(0.,1.)])
    poly = Polygon(b['loops'][0],b['loops'][1:])
    vertices, triangles = {}, []
    for tri in constrained_delaunay_triangles(poly).geoms:
        pts = list(tri.exterior.coords)[:3]
        if not tri.exterior.is_ccw:
            pts.reverse()
        triangles.append(tuple(vertices.setdefault(p,len(vertices)) for p in pts))
    return ([(px,py,a[2]+OFFSET_M) for px,py in vertices],triangles,
            [((px-a[0])/u[0],(py-a[1])/v[1]) for px,py in vertices])


def draw(writer, data, output):
    from tempfile import TemporaryDirectory
    from .rhino_geometry import mesh
    items, images = _payload(data)
    if not items:
        return
    with TemporaryDirectory(dir=Path(output).parent) as tmp:
        for digest, raw in images.items():
            (Path(tmp)/(digest+'.png')).write_bytes(raw)
        for i,item in enumerate(items):
            digest = item['sha256']
            xyz, faces, uv = _mesh_data(item,data['buildings'][item['index']])
            label = '지붕' if 'roof' in item else f"외벽 {item['edge']}"
            writer.add(LAYER,mesh(xyz,faces,uv=uv),Path(tmp)/(digest+'.png'),
                       label+' 사진',fid=item['buildingId'],
                       metadata={'photoIndex':i,'photoSHA256':digest,'photoCredit':item['credit']})
    writer.stats['facadeTextures'] = {f'siteplan_{sha[:20]}.png':sha for sha in images}
    writer.stats['facadeFaces'] = len(items)


def verify(output, data):
    """Verify the portable 3DM references, original placement and pixel coordinates."""
    if not data.get('facades') or data.get('scene_mode')!='projection':
        return
    import rhino3dm as rh
    doc = rh.File3dm.Read(str(output))
    items = data['facades']['items']
    refs = {f.Filename:hashlib.sha256(bytes(f.ToByteArray())).hexdigest() for f in doc.EmbeddedFiles}
    seen = set()
    for obj in doc.Objects:
        attr = obj.Attributes
        if doc.Layers[attr.LayerIndex].Name!=LAYER:
            continue
        i = int(attr.GetUserString('siteplan.photoIndex'))
        if i in seen or not 0<=i<len(items):
            raise ValueError('3DM 건물 사진 대상 중복')
        seen.add(i)
        item = items[i]
        tex = doc.Materials[attr.MaterialIndex].GetBitmapTexture()
        if (not tex or not tex.Enabled or refs.get(tex.FileName)!=item['sha256']
                or attr.GetUserString('siteplan.id')!=item['buildingId']
                or attr.GetUserString('siteplan.photoSHA256')!=item['sha256']
                or attr.GetUserString('siteplan.photoCredit')!=item['credit']):
            raise ValueError('3DM 외벽사진 내장 재질 불일치')
        geo = obj.Geometry
        xyz,faces,uv = _mesh_data(item,data['buildings'][item['index']])
        if (len(geo.Faces)!=len(faces) or len(geo.Vertices)!=len(xyz) or
                not np.allclose([(p.X,p.Y,p.Z) for p in geo.Vertices],np.asarray(xyz)*1000,rtol=0,atol=.30)
                or not np.allclose([(p.X,p.Y) for p in geo.TextureCoordinates],uv,rtol=0,atol=1e-6)):
            raise ValueError('3DM 외벽사진 위치 또는 UV 재열기 불일치')
    if len(seen)!=len(items):
        raise ValueError('3DM 건물 사진 누락')

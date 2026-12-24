"""User-supplied, survey-anchored landmark shells and roof structures.

OBJ axes are metres east, north, up. No external material files are followed.
The only persistent geometry is an independent display mesh, never a replacement
for the editable base/height used by the grade and survey reports.
"""
import base64
import hashlib
import math
from pathlib import Path
import re
import zlib

import numpy as np
import shapely as sh
from shapely.geometry import Polygon, MultiPoint, box
from shapely.affinity import rotate, translate

from .bodies import _triangles

LAYERS = {'building':'41_랜드마크', 'roof':'42_옥상 상세', 'infrastructure':'43_토목 특수형상'}
ORIGINAL = '44_랜드마크 원본'
MAX_N = 180_000


def number(x):
    if isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) or abs(x)>1e7:
        raise ValueError('좌표와 치수는 유한한 미터 값으로 입력하세요.')
    return float(x)


def values(row, size):
    if not isinstance(row,list) or len(row)!=size:
        raise ValueError(f'좌표 {size}개가 필요합니다.')
    return [number(x) for x in row]


def local_file(directory,name,exts):
    p = Path(str(name))
    if p.anchor or '..' in p.parts or ':' in str(p) or p.suffix.lower() not in exts:
        raise ValueError('설정 파일 폴더 안에 있는 상대경로를 사용하세요.')
    if not (directory/p).resolve().is_relative_to(directory.resolve()) or not (directory/p).is_file():
        raise ValueError('설정 폴더 안에서 연결할 파일을 찾지 못했습니다.')
    return directory/p


def obj(path):
    if path.stat().st_size>32*1024*1024:
        raise ValueError('OBJ 파일은 32 MiB 이하로 준비하세요.')
    raw = path.read_bytes()
    points, faces, colors = [], [], []
    active = None
    try:
        for line in raw.decode('utf-8-sig').splitlines():
            parts = line.partition('#')[0].split()
            if not parts:
                continue
            cmd, *args = parts
            if cmd=='v':
                if len(args)!=3:
                    raise ValueError()
                points.append(values(list(map(float,args)),3))
            elif cmd=='usemtl':
                token=args[0] if args else ''
                active=token[4:] if re.fullmatch('RGB_[a-fA-F0-9]{6}',token) else None
            elif cmd=='f':
                if len(args) not in (3,4):
                    raise ValueError()
                indices=[int(v.split('/')[0]) for v in args]
                ids=[i-1 if i>0 else len(points)+i for i in indices]
                if not all(0<=i<len(points) for i in ids) or len(set(ids))!=len(ids):
                    raise ValueError()
                if len(ids)==4:
                    a,b,c,d = np.array([points[i] for i in ids])
                    normal = np.cross(b-a,c-a)
                    if abs(np.dot(normal,d-a))>1.e-5*np.linalg.norm(normal):
                        raise ValueError()
                    loop = [a,b,c,d,a,b]
                    if any(np.dot(normal,np.cross(b-a,c-b))<=0 for a,b,c in zip(loop,loop[1:],loop[2:])):
                        raise ValueError()
                    faces.append([ids[0],ids[2],ids[3]])
                faces.append(ids[:3])
                colors.extend([active]*(len(ids)-2))
            if max(len(points),len(faces))>MAX_N:
                raise ValueError()
        if not faces:
            raise ValueError()
    except (ValueError,TypeError,OverflowError):
        raise ValueError('OBJ의 정점과 면을 확인하세요. 삼각형·평면 볼록 사각형만 지원하며 정점·삼각형은 각각 18만 개 이하여야 합니다.') from None
    return points,faces,hashlib.sha256(raw).hexdigest(),colors


def _outline(row):
    loops=row['loops']
    shape=Polygon(loops[0],loops[1:])
    if not shape.is_valid or shape.is_empty:
        raise ValueError('원본 건물 윤곽이 올바르지 않습니다.')
    return shape


def _shell(poly,height,ridge=None):
    """Closed plinth or measured gable roof over a real (possibly holed) ring."""
    center = poly.centroid
    pieces=[poly]
    if ridge is not None:
        angle=number(ridge)
        poly=rotate(poly,-angle,origin=center)
        x,y,X,Y=poly.bounds
        mid=(y+Y)/2
        pieces=[poly.intersection(box(x-1,y-1,X+1,mid)),poly.intersection(box(x-1,mid,X+1,Y+1))]
    vertices, faces, slots = [], [], {}
    def vertex(x,y,top):
        z=0.
        if top:
            z=height if ridge is None else height*max(0.,1-abs(y-mid)/((Y-mid)))
        key=(round(x,6),round(y,6),round(z,6))
        if key not in slots:
            slots[key]=len(vertices)
            vertices.append(key)
        return slots[key]
    perimeter={}
    for piece in pieces:
        for tri in _triangles(piece):
            if not sh.is_ccw(sh.LinearRing(tri)):
                tri.reverse()
            faces.append([vertex(x,y,True) for x,y in tri])
            faces.append([vertex(x,y,False) for x,y in tri[::-1]])
            for a,b in zip(tri,tri[1:]+tri[:1]):
                if (b,a) in perimeter:
                    del perimeter[b,a]
                else:
                    perimeter[a,b]=True
    for a,b in perimeter:
        i,j,k,m=vertex(*a,False),vertex(*b,False),vertex(*b,True),vertex(*a,True)
        for ids in [[i,j,k],[i,k,m]]:
            if len(set(ids))==3:
                faces.append(ids)
    if ridge is not None:
        vertices=_transform(vertices,angle,[0,0,0],(center.x,center.y)).tolist()
    return vertices,faces


def _transform(points,angle,offset,center=(0,0)):
    theta=math.radians(number(angle))
    c,s=math.cos(theta),math.sin(theta)
    xyz=np.asarray(points,dtype=float).copy()
    xyz[:,:2]=(xyz[:,:2]-center) @ np.array([[c,s],[-s,c]])+center
    return xyz+offset


def _packed(xyz,indices):
    if not 0<len(indices)<=MAX_N or not 0<len(xyz)<=MAX_N:
        raise ValueError('상세 모델의 정점·삼각형 수를 확인하세요.')
    f=np.array(indices,dtype='<u4')
    pts,inv=np.unique(xyz.astype('<f4'),axis=0,return_inverse=True)
    f=inv.ravel()[f]
    unique,idx=np.unique(f,return_inverse=True)
    pts=pts[unique]
    f=idx.reshape(f.shape).astype('<u4')
    tri=pts[f].astype(float)
    edge=np.max(np.linalg.norm(tri-np.roll(tri,1,axis=1),axis=2),axis=1)
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    if (not np.isfinite(pts).all() or (area<=.00015*edge).any()
            or len(np.unique(np.sort(f,axis=1),axis=0))!=len(f)):
        raise ValueError('중복되거나 지나치게 작은 면이 있습니다. 원본 메시를 정리하세요.')
    bounds=np.r_[pts.min(axis=0),pts.max(axis=0)].astype(float).tolist()
    binary=pts.tobytes()+f.tobytes()
    return dict(vertices=len(pts),triangles=len(f),bounds=bounds,
                mesh=base64.b64encode(zlib.compress(binary)).decode('ascii'),
                sha256=hashlib.sha256(binary).hexdigest())


def _resolve(row, data, directory, blockers):
    kind=row.get('kind','building')
    if kind not in LAYERS:
        raise ValueError('지원하지 않는 특수 형상 유형입니다.')
    ids=row.get('buildingIds',[row.get('buildingId')] if row.get('buildingId') else [])
    if (not isinstance(ids,list) or len(ids)>100 or not all(isinstance(i,str) and i for i in ids)
            or len(set(ids))!=len(ids) or (kind=='infrastructure')!= (not ids)):
        raise ValueError('건물 연결 ID와 유형을 확인하세요.')
    targets=[]
    for fid in ids:
        matches=[(i,b) for i,b in enumerate(data['buildings']) if b['id']==fid]
        if len(matches)!=1 or matches[0][1].get('clipped') or matches[0][1].get('target'):
            raise ValueError('대지 안, 경계 절단 또는 ID가 없거나 중복된 건물은 연결할 수 없습니다.')
        targets.append(matches[0])
    if kind=='roof' and len(ids)!=1:
        raise ValueError('옥상 상세는 건물 한 동씩 지정하세요.')
    if set(ids)&blockers:
        raise ValueError('같은 건물에 GLB나 다른 상세 자료가 이미 있습니다.')
    origin=np.array(data['origin'][:3],dtype=float)
    shape=sh.union_all([_outline(b) for _,b in targets])
    if targets:
        x,y,X,Y=shape.bounds
        z=min(b['base'] for _,b in targets)
        height=max(b['base']+b['height'] for _,b in targets)-z
        default=np.array([(x+X)/2,(y+Y)/2,z+(height if kind=='roof' else 0)])
    else:
        default=None
    src=str(row.get('source','')).strip()
    if not src or len(src)>120 or re.search(r'[\r\n<>]|[A-Za-z]:[\\/]',src):
        raise ValueError('형상 출처를 경로 없이 120자 이내로 입력하세요.')
    rgb=row.get('color',{'building':'C8D4D9','roof':'AAB8BE','infrastructure':'DBD7C8'}[kind])
    if not isinstance(rgb,str) or not re.fullmatch('[0-9A-Fa-f]{6}',rgb):
        raise ValueError('색상은 6자리 RGB로 지정하세요.')
    file_digest=None
    colors=[]
    if row.get('file'):
        points,faces,file_digest,colors=obj(local_file(directory,row['file'],{'.obj'}))
        if 'origin' in row:
            anchor=np.array(values(row['origin'],3))-origin
        elif default is not None:
            anchor=default
        else:
            raise ValueError('토목 구조물은 EPSG:5186 원점 X, Y와 표고 EL이 필요합니다.')
        xyz=_transform(points,row.get('angle',0),anchor+values(row.get('offset',[0,0,0]),3))
    elif kind=='roof':
        h=number(row.get('height'))
        if not .05<=h<=100:
            raise ValueError('옥상 구조물 높이를 확인하세요.')
        roof_type=row.get('shape')
        if roof_type=='gable':
            points,faces=_shell(shape,h,row.get('angle',0))
        elif roof_type=='box':
            dx,dy=values(row.get('size'),2)
            if min(dx,dy)<=0:
                raise ValueError('옥탑 폭과 길이는 양수여야 합니다.')
            ox,oy=values(row.get('offset',[0,0]),2)
            footprint=translate(rotate(box(-dx/2,-dy/2,dx/2,dy/2),number(row.get('angle',0))),
                                default[0]+ox,default[1]+oy)
            if not shape.covers(footprint):
                raise ValueError('옥탑이 지붕 외곽을 벗어나거나 중정과 겹칩니다.')
            points,faces=_shell(footprint,h)
        elif roof_type=='parapet':
            width=number(row.get('width'))
            inner=shape.buffer(-width,join_style='mitre')
            if not .03<=width<=3 or inner.is_empty:
                raise ValueError('파라펫 폭을 확인하세요.')
            points,faces=_shell(shape.difference(inner),h)
        else:
            raise ValueError('지붕 형식이나 OBJ 파일을 확인하세요.')
        xyz=np.asarray(points)+[0,0,default[2]]
    else:
        raise ValueError('랜드마크는 해당 형상을 담은 OBJ가 필요합니다.')
    item=_packed(xyz,faces)
    if any(colors):
        palette={}
        indices=[]
        for color in colors:
            key=(color or rgb).upper()
            indices.append(palette.setdefault(key,len(palette)))
        if len(palette)>32:
            raise ValueError('OBJ 면 색상은 최대 32개입니다.')
        item.update(palette=[list(bytes.fromhex(k)) for k in palette],
                    faceColors=base64.b64encode(zlib.compress(bytes(indices))).decode('ascii'))
    x,y,z,X,Y,Z=item['bounds']
    if min(X-x,Y-y,Z-z)<.001:
        raise ValueError('특수 형상은 입체 범위가 필요합니다.')
    hull=MultiPoint(xyz[:,:2]).convex_hull
    if not MultiPoint([n[:2] for n in data['nodes']]).convex_hull.buffer(.05).covers(hull):
        raise ValueError('형상이 지형 범위를 벗어납니다. 범위나 기준점을 확인하세요.')
    if kind=='building':
        ref=shape.convex_hull
        iou=ref.intersection(hull).area/ref.union(hull).area
        if iou<.57 or abs(z-default[2])>max(.8,height*.03) or not .55*height<=Z-z<=1.7*height:
            raise ValueError('랜드마크 평면 범위, 기단 또는 높이가 기존 건물과 맞지 않습니다.')
        for b in data['buildings']:
            if b['id'] not in ids and hull.intersects(_outline(b)):
                conflict=hull.difference(ref).intersection(_outline(b)).area
                if conflict>.5:
                    raise ValueError('상세 형상이 주변 건물을 침범합니다.')
        item['hullIoU']=round(iou,4)
    elif kind=='roof':
        if abs(z-default[2])>.15 or Z-z>100 or not shape.buffer(.3).covers(sh.multipoints(xyz[:,:2])):
            raise ValueError('지붕 형상 위치 또는 높이를 확인하세요.')
    else:
        terrain=[node[2] for node in data['nodes']]
        if z>max(terrain)+120 or z<min(terrain)-50 or Z>max(terrain)+1000:
            raise ValueError('토목 구조물의 표고와 좌표 기준을 확인하세요.')
    return dict(item,kind=kind,buildingIds=ids,source=src,fileDigest=file_digest,
                name=str(row.get('name') or (targets[0][1]['name'] if targets else '특수 구조물'))[:80],
                rgb=list(bytes.fromhex(rgb)))


def prepare(data,rows,directory):
    if not isinstance(rows,list) or len(rows)>100:
        raise ValueError('특수 형상은 최대 100건까지 선택하세요.')
    occupied={str(i['id']) for i in (data.get('glbBuildings') or {}).get('items',[])}
    items=[]
    roof_ids=set()
    for n,row in enumerate(rows,1):
        if not isinstance(row,dict):
            raise ValueError('특수 형상 항목을 확인하세요.')
        try:
            item=_resolve(row,data,directory,occupied if row.get('kind')=='roof' else occupied|roof_ids)
        except (TypeError,IndexError,ValueError,OverflowError,KeyError) as exc:
            raise ValueError(f'특수 형상 {n} · {exc}') from None
        if any(o['sha256']==item['sha256'] for o in items):
            raise ValueError('같은 특수 형상을 중복 지정했습니다.')
        items.append(item)
        if sum(o['triangles'] for o in items)>450_000:
            raise ValueError('특수 형상 합계는 45만 면 이내로 준비하세요.')
        (roof_ids if item['kind']=='roof' else occupied).update(item['buildingIds'])
    data['landmarks']=items
    return items

def hidden_ids(data):
    return {fid for item in data.get('landmarks',[]) if item['kind']=='building'
            for fid in item['buildingIds']}


def draw(writer,data):
    from .rhino_geometry import detail_mesh
    for i,item in enumerate(data.get('landmarks',[])):
        mesh=detail_mesh(item)
        if len(mesh.Faces)!=item['triangles']:
            raise ValueError('특수 형상 삼각면 수 오류')
        writer.add(LAYERS[item['kind']],mesh,bytes(item['rgb']).hex().upper(),
                   item['name'],True,'special-'+str(i),
                   {'detailSource':item['source'],'detailHash':item['sha256'],
                    'sourceIds':','.join(item['buildingIds']),'confidence':'derived'})


def verify(output,data):
    if not data.get('landmarks'):
        return
    import rhino3dm as rh
    doc=rh.File3dm.Read(str(output))
    expected={o['sha256']:o for o in data['landmarks']}
    hidden=set()
    for o in doc.Objects:
        a=o.Attributes
        layer=doc.Layers[a.LayerIndex]
        if layer.Name==ORIGINAL:
            if layer.IsVisible or not isinstance(o.Geometry,rh.Extrusion) or not o.Geometry.IsSolid:
                raise ValueError('랜드마크 원본 솔리드 확인 실패')
            hidden.add(a.GetUserString('siteplan.id'))
        if layer.Name not in LAYERS.values():
            continue
        item=expected.pop(a.GetUserString('siteplan.detailHash'),None)
        m=o.Geometry
        if (not item or not layer.IsVisible or layer.Name!=LAYERS[item['kind']] or
                not isinstance(m,rh.Mesh) or len(m.Faces)!=item['triangles'] or
                a.GetUserString('siteplan.detailSource')!=item['source']):
            raise ValueError('3DM 특수 형상 구성 확인 실패')
        if 'faceColors' in item:
            from .rhino_geometry import detail_mesh
            colors=detail_mesh(item).VertexColors
            if (len(colors)!=len(m.VertexColors) or
                    any(a[:3]!=b[:3] for a,b in zip(colors,m.VertexColors))):
                raise ValueError('3DM 특수 형상 색상 불일치')
        pts=np.asarray([[p.X,p.Y,p.Z] for p in m.Vertices])/1000
        values=np.r_[pts.min(axis=0),pts.max(axis=0)]
        if not np.allclose(values,item['bounds'],rtol=0,atol=.001):
            raise ValueError('3DM 특수 형상 위치 확인 실패')
    if expected or hidden!=hidden_ids(data):
        raise ValueError('3DM 특수 형상과 원본 식별자 불일치')

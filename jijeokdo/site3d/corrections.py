"""Project-local crossing edits attached to immutable source geometry."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile

import numpy as np
import shapely as sh
from shapely.affinity import rotate,translate

FILE = '도로보정.json'


def signature(p,g):
    # Invalid outlines still need a stable identifier in the rejection log.
    mode='valid_output' if g.is_valid else 'pointwise'
    shape = sh.normalize(sh.set_precision(sh.force_2d(g),.001,mode=mode))
    return hashlib.sha256(str(p.get('updatedate','')).encode()+shape.wkb).hexdigest()


def checked(entries):
    if not isinstance(entries,dict) or len(entries)>10000:
        raise ValueError('도로 보정 목록 형식 오류')
    for key,item in entries.items():
        if not key or not isinstance(item,dict) or set(item) not in ({'hash','dx','dy','angle','hide'},{'hash','dx','dy','angle','hide','ends','width'}):
            raise ValueError('보정값 항목 오류')
        if not isinstance(item['hash'],str) or len(item['hash'])!=64 or type(item['hide']) is not bool:
            raise ValueError('원본 식별 정보 오류')
        if 'ends' in item:
            ends=item['ends']
            if (type(item['width']) not in (float,int) or not 1.5<=item['width']<=8
                or not isinstance(ends,list) or len(ends)!=4
                or any(type(v) not in (float,int) or not -1e6<v<1e6 for v in ends)
                or not 2<=sh.LineString([ends[:2],ends[2:]]).length<=60):
                raise ValueError('두 끝점은 2~60m, 폭은 1.5~8m로 지정하세요.')
        for field,limit in [('dx',12),('dy',12),('angle',30)]:
            v=item[field]
            if type(v) not in (float,int) or not -limit<=v<=limit:
                raise ValueError('위치 보정은 축별 ±12m, 회전은 ±30도까지입니다.')
    return entries


def read(project):
    path=Path(project)/FILE
    if not path.exists():
        return {}
    return checked(json.loads(path.read_text(encoding='utf-8-sig')))


def lock_fingerprint(project):
    """Keep inactive and mismatched edits protected with the same raw-file digest."""
    path = Path(project)/FILE
    try:
        with path.open('rb') as file:
            return hashlib.file_digest(file,'sha256').hexdigest()
    except FileNotFoundError:
        return None


def install(folder,path):
    """Validate against the current run. Keep edits outside this view."""
    folder=Path(folder)
    project=folder.parent.parent
    source=Path(path)
    if source.stat().st_size>5000000:
        raise ValueError('도로 보정 파일 용량을 확인하세요.')
    payload=json.loads(source.read_text(encoding='utf-8-sig'))
    ref=json.loads((folder/'도로보정기준.json').read_text(encoding='utf8'))
    if not isinstance(payload,dict) or payload.get('run')!=folder.name:
        raise ValueError('최근 검토 지도에서 받은 보정 파일을 선택하세요.')
    updates=checked(payload.get('edits'))
    if any(k not in ref or ref[k]!=v['hash'] for k,v in updates.items()):
        raise ValueError('원본이 다릅니다. 최신 지도로 다시 보정하세요.')
    target=project/FILE
    keep=read(project)
    for key in ref:
        keep.pop(key,None)
    keep.update(updates)
    if target.exists():
        backup=project/'도로보정이력'
        backup.mkdir(exist_ok=True)
        shutil.copyfile(target,backup/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.json'))
    with NamedTemporaryFile('w',dir=project,encoding='utf8',delete=False) as fp:
        json.dump(keep,fp,ensure_ascii=False,allow_nan=False,indent=2)
    os.replace(fp.name,target)
    return len(updates)


def endpoint_frame(edit):
    # The user's walking axis is authoritative even if this leg is wider than long.
    a,b=np.array(edit['ends'],float).reshape(2,2)
    u=(b-a)/np.linalg.norm(b-a)
    return np.array([u,[-u[1],u[0]]]),(a+b)/2


def apply(tracks,edits,origin,warnings):
    result,reference=[],{}
    for p,g in tracks:
        key=str(p.get('id') or '')
        shape=sh.force_2d(g)
        record={'hash':signature(p,g),'center':[shape.centroid.x-origin[0],shape.centroid.y-origin[1]],
                'rings':[(sh.get_coordinates(q.exterior)-origin).round(3).tolist()
                         for q in sh.get_parts(shape) if q.geom_type=='Polygon']}
        item=edits.get(key)
        if item and item['hash']!=record['hash']:
            warnings.append(f'{key} 원본 변경으로 이전 보정 보류')
            item=None
        if item:
            record['edit']=item
            if not item['hide']:
                if 'ends' in item:
                    e=item['ends']
                    axis=sh.LineString([e[:2],e[2:]])
                    if axis.distance(shape.centroid)>12 or axis.centroid.distance(shape.centroid)>24:
                        warnings.append(f'{key} 지정한 끝점이 원본에서 멀어 보정 보류')
                        record.pop('edit')
                        result.append((p,g))
                        reference[key]=record
                        continue
                    g=axis.buffer(item['width']/2,cap_style='flat')
                else:
                    g=translate(rotate(g,item['angle'],origin='centroid'),item['dx'],item['dy'])
        result.append((p,g))
        reference[key]=record
    return result,reference

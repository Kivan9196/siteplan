"""Immutable two-step revisions. Source data, output files and controls are pinned."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from collections import defaultdict
from tempfile import TemporaryDirectory
from datetime import datetime
from shapely import union_all
from shapely.geometry import shape
from . import auto_history as history, corrections, extent, run

MODES={'buildings':'주변 건물','roads':'도로와 보도','expand':'반경 확대'}
ASSETS=('model.json','input.json','ground.png','land.png','광역지형_출처.txt','대지모델.skp','대지모델.3dm')


def read(path):
    return json.loads(path.read_bytes())


def hashes(folder):
    return {k:history.file_hash(folder/k) for k in ASSETS if (folder/k).is_file()}


def project_of(folder):
    return folder.parent.parent if folder.parent.name=='대지모델링' else folder


def groups(rows):
    by=defaultdict(list)
    for b in rows:
        by[str(b['id'])].append(b)
    return by


def merge_buildings(old,new,locks,expand=False):
    before=groups(old['buildings'])
    after=groups(new['buildings'])
    if not after and before:
        raise ValueError('새 건물 응답이 없습니다.')
    changes=defaultdict(list)
    output=[]
    hold=set(map(str,locks))
    unknown=hold-set(before)
    if unknown:
        raise ValueError('보호할 건물 ID를 확인하세요. '+', '.join(sorted(unknown)[:3]))
    for ident,rows in before.items():
        candidates=after.get(ident,[])
        if ident in hold or any(b.get('target') or b.get('heightSource') or b.get('baseSource')
                                or b.get('manual') or b.get('locked') for b in rows):
            status='보호'
        elif not candidates:
            status='응답 누락 유지'
        elif any(b.get('target') for b in candidates):
            status='대지 겹침 유지'
        elif any(b.get('estimated') for b in candidates) and not any(b.get('estimated') for b in rows):
            status='등록 높이 유지'
        elif expand and not any(b.get('clipped') for b in rows):
            status='기존 범위 유지'
        elif rows!=candidates:
            rows=candidates
            status='변경'
        else:
            status='동일'
        output.extend(rows)
        changes[status].append(ident)
    # IDs can change between data vintages. Never double a retained building.
    from .sections import polygon
    from shapely import STRtree
    geometries=[polygon(b['loops']) for b in output]
    tree=STRtree(geometries)
    for ident,rows in after.items():
        if ident in before:
            continue
        polys=[polygon(r['loops']) for r in rows]
        if any(r.get('target') for r in rows) or any(p.intersection(geometries[i]).area>.01 for p in polys for i in tree.query(p)):
            changes['신규 겹침 보류'].append(ident)
        else:
            output.extend(rows)
            changes['추가'].append(ident)
    return output,dict(changes)


def _same_tin(a,b):
    def faces(d):
        nodes=d['nodes']
        return sorted(tuple(sorted(tuple(nodes[i][:3]) for i in t)) for t in d['triangles'])
    return faces(a)==faces(b)


def _fixtures(old,new,expand):
    original=old['streets']
    incoming=new['streets']
    for key in ('trees','lights'):
        # Registered arrays are tied to the original object indices.
        reg='registered_'+key
        if not expand or original.get(reg):
            if reg in original:
                incoming[reg]=original[reg]
            objects=list(original['furniture'][key])
            if expand:
                import math
                objects.extend(v for v in incoming['furniture'][key] if math.hypot(*v[:2])>old['radius']+2)
            incoming['furniture'][key]=objects
            for k,v in original.get('stats',{}).items():
                if k.startswith(key.rstrip('s')):
                    incoming['stats'][k]=len(objects) if k==key else v


def combine(old,new,mode,locks=()):
    if mode not in MODES:
        raise ValueError('갱신 범위를 선택하세요.')
    if old.get('glbBuildings',{}).get('items') and mode!='roads':
        raise ValueError('상세 형상의 원본 인덱스가 바뀔 수 있습니다. GLB 적용 전 결과를 선택하세요.')
    out=copy.deepcopy(old)
    report=dict(mode=mode,building={},warnings=list(new.get('mapWarnings',new.get('warnings',[]))))
    if mode!='buildings':
        if not all(old.get(k)==new.get(k) for k in ('origin','siteArea','flat','regional','source')):
            raise ValueError('표고 원점이나 지형 출처가 달라 기존 대지와 합치지 않았습니다.')
        serious=[s for s in report['warnings'] if '출입구' not in s and '중정 접점 분리' not in s]
        if serious:
            raise ValueError('도로 또는 지형 조회 보류 · '+str(serious[0])[:140])
        if not new.get('roadFootprint') and old.get('roadFootprint'):
            raise ValueError('기존 도로가 모두 사라져 적용하지 않습니다.')
        if mode=='roads':
            if old.get('radius')!=new.get('radius') or old.get('hydro')!=new.get('hydro') or not _same_tin(old,new):
                raise ValueError('도로와 연결된 지형 또는 수계가 달라 부분 갱신을 보류했습니다.')
            for k in ('roadFootprint','streets','underpasses','supports','ramps'):
                out[k]=copy.deepcopy(new[k])
            for k in ('median','grades','sections','markings','profiles','decks','deck_sources','deck_holds','lines'):
                if k in new['detail']:
                    out['detail'][k]=new['detail'][k]
            out['grading']['edges']=new['grading'].get('edges',[])
            out['parcels']=[p for p in old['parcels'] if not p[1]]+[p for p in new['parcels'] if p[1]]
        else:
            if not old.get('radius') or new['radius']<=old['radius']:
                raise ValueError('기존 원형 반경보다 큰 값을 선택하세요.')
            out=copy.deepcopy(new)
            if 'realSources' in old:
                out['realSources']=old['realSources']
            if any('출입구' in x for x in report['warnings']):
                out['detail']['exits']=old['detail'].get('exits',[])
        _fixtures(old,out,mode=='expand')
        report['roadChange']={key:[len(old.get(key,[])),len(out.get(key,[]))] for key in ('roadFootprint','triangles')}
        report['roadChange']['walk']=[sum(len(d['streets'].get(k,[])) for k in ('walk_hd','walk_edge','walk_rule')) for d in (old,out)]
        report['roadChange']['changed']=out['roadFootprint']!=old.get('roadFootprint')
    if mode!='roads':
        out['buildings'],report['building']=merge_buildings(old,new,locks,mode=='expand')
        out['omitted']=new.get('omitted',[])
    report.update(before=len(old['buildings']),after=len(out['buildings']))
    return out,report


def query_key(src,mode,radius,locks):
    from jijeokdo import __version__
    project=project_of(src)
    controls={name:history.file_hash(project/name) for name in ('수계확정.geojson',corrections.FILE) if (project/name).is_file()}
    folder=project/'수치지형도'
    local=sorted((str(p.relative_to(folder)),p.stat().st_size,p.stat().st_mtime_ns)
                 for p in folder.rglob('*') if p.is_file()) if folder.is_dir() else []
    return history.fingerprint([__version__,mode,radius,sorted(locks),hashes(src),controls,local])


def recent(src,key,now):
    for file in sorted((src/'대지검토').glob('*_비교/변경예고.json'),reverse=True):
        try:
            info=read(file)
            if (info.get('queryKey')==key and 0<=now-info['queried']<=3600 and not info['report']['warnings']
                    and hashes(file.parent/'후보')==info['candidate']):
                return file.parent,info
        except (ValueError,KeyError,TypeError,OSError,AttributeError):
            continue
    return None


def preview(src,dest,mode,radius=None,locks=(),reuse=False,*,allow_network=True):
    import time
    project=project_of(src)
    before=hashes(src)
    key=query_key(src,mode,radius,locks)
    started=time.time()
    if reuse:
        cached=recent(src,key,started)
        if cached:
            folder,info=cached
            shutil.copytree(folder/'후보',dest/'후보')
            if hashes(dest/'후보')!=info['candidate']:
                raise ValueError('재사용 자료를 확인하지 못했습니다.')
            info=dict(info,reused=True)
            history.store(dest,'변경예고.json',info)
            return dest,info
    if not allow_network:
        raise ValueError('사용할 수 있는 최근 비교 자료가 없어 중단했습니다. 외부 조회는 하지 않았습니다.')
    spec=read(src/'input.json')
    if mode not in MODES or not spec.get('sites') or 'bounds' not in spec:
        raise ValueError('대지 경계가 포함된 원본 input.json이 필요합니다.')
    old=read(src/'model.json')
    from . import city_detail
    if city_detail.attached(old):
        raise ValueError('갱신 시 상세 자료의 기준이 바뀔 수 있습니다. 도시 상세를 끈 사본에서 갱신 후 다시 연결하세요.')
    if (mode!='buildings' and old.get('scene_mode')=='projection' and
            (old.get('scene') or {}).get('orthoSHA256')):
        raise ValueError('정사영상이 있는 사본입니다. 입체 모델링 사본에서 도로·반경을 갱신한 뒤 원본 정사영상을 다시 선택하세요.')
    if spec['center']!=old['origin'][:2] or spec.get('radius')!=old.get('radius'):
        raise ValueError('입력과 저장 모델의 위치가 다릅니다.')
    if mode=='expand':
        if not old.get('radius') or radius is None or radius<=old['radius']:
            raise ValueError('기존 원형 반경보다 큰 값을 입력하세요.')
        spec['center'],spec['bounds']=extent.extent(union_all([shape(g) for g in spec['sites']]),radius,0)
        spec['radius']=radius
    spec.update(costSettingsFingerprint=None,detailMode='full')
    if mode!='roads':
        spec.pop('buildingGlb',None)
    lock=corrections.lock_fingerprint(project)
    stage=dest/'후보'
    stage.mkdir()
    with TemporaryDirectory(dir=project,prefix='.siteplan_refresh_') as name:
        work=Path(name)/'조회'
        work.mkdir()
        history.store(work,'input.json',spec)
        env=os.environ.copy()
        env.update(run._site_env(work,spec))
        result=subprocess.run([sys.executable,'-m','jijeokdo.site3d.refresh_fetch',str(src),str(work),mode],
                              cwd=run.HERE.parents[1],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1200)
        if result.returncode:
            err=work/'오류.json'
            raise ValueError(read(err)['reason'] if err.exists() else '자료 조회 실패')
        fresh=read(work/'model.json')
        out,report=combine(old,fresh,mode,locks)
        for asset in history.ASSETS:
            p=(src if mode=='buildings' else work)/asset
            if p.is_file() and asset!='input.json':
                shutil.copyfile(p,stage/asset)
    if mode!='buildings' and old.get('scene_mode') in ('projection','geometry'):
        from .scene import prepare
        prepare(stage,out,spec,old['scene_mode'])
    else:
        history.store(stage,'model.json',out)
        history.store(stage,'input.json',spec)
    if city_detail.active(old):
        from types import SimpleNamespace
        out.pop('cityDetail',None)
        city_detail.prepare(stage,out,spec,SimpleNamespace(city_detail=True))
    if hashes(src)!=before or lock!=corrections.lock_fingerprint(project):
        raise ValueError('조회 중 원본이나 도로 보정 자료가 변경되었습니다.')
    if key!=query_key(src,mode,radius,locks):
        raise ValueError('조회 중 원본 또는 보정 자료가 바뀌었습니다.')
    info=dict(report=report,source=before,candidate=hashes(stage),lock=lock,queryKey=key,queried=started,
              options=dict(mode=mode,radius=radius,locks=sorted(locks)),reused=False)
    history.store(dest,'변경예고.json',info)
    return dest,info


def apply_preview(src,dest,info,formats):
    from . import actual
    from .rhino_export import export_model
    stage=dest/'후보'
    def verify():
        if 'options' in info and query_key(src,**info['options'])!=info['queryKey']:
            raise ValueError('원본 또는 보정 자료가 바뀌었습니다. 다시 조회하세요.')
        if info!=read(dest/'변경예고.json') or hashes(src)!=info['source'] or hashes(stage)!=info['candidate'] or corrections.lock_fingerprint(project_of(src))!=info['lock']:
            raise ValueError('원본·후보 또는 도로 보정 기록이 바뀌었습니다. 다시 조회하세요.')
    verify()
    if not formats or set(formats)-{'skp','3dm'}:
        raise ValueError('결과 형식을 선택하세요.')
    target=dest/'갱신본'
    if target.exists():
        raise ValueError('이미 적용한 비교입니다. 다시 조회하세요.')
    with TemporaryDirectory(dir=dest) as name:
        work=Path(name)/'검사'
        work.mkdir()
        for asset in info['candidate']:
            shutil.copyfile(stage/asset,work/asset)
        data=read(work/'model.json')
        spec=read(work/'input.json')
        actual.provenance(work,data)
        if '3dm' in formats:
            export_model(work/'model.json')
        if 'skp' in formats:
            run._render(work,data,spec,*run._application(),verify=True)
            (work/'대지모델.skb').unlink(missing_ok=True)
        verify()
        history.store(work,'갱신기록.json',info)
        work.rename(target)
    return target


def rollback(src,dest):
    info=read(dest/'변경예고.json')
    if hashes(src)!=info['source']:
        raise ValueError('최초 입력이 변경되었습니다. 현재 파일을 덮어쓰지 않습니다.')
    result=dest/('원복_'+datetime.now().strftime('%H%M%S_%f'))
    result.mkdir()
    for name in info['source']:
        shutil.copyfile(src/name,result/name)
    if hashes(result)!=info['source']:
        raise ValueError('원복 사본이 최초 원본과 다릅니다.')
    return result

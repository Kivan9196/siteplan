"""Reduced view models. The site, base terrain and civil bodies remain intact."""
from collections import Counter
from copy import deepcopy
import math
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from . import cost_plan, run, refresh, auto_history as history
from .sections import polygon, site_shape
from jijeokdo import __version__

SIZE=200


def tile(p):
    return (math.floor(p[0]/SIZE),math.floor(p[1]/SIZE))


def district(b):
    center=polygon(b['loops']).centroid
    return tile((center.x,center.y))


def tiles(d):
    result=Counter(district(b) for b in d['buildings'])
    for values in locations(d).values():
        result.update(tile(p) for p in values)
    return result


def locations(d):
    fixtures=d['streets']['furniture']
    return dict(lights=fixtures.get('lights',[]),street_trees=fixtures.get('trees',[]),park_trees=d['detail'].get('trees',[]))


def prepare(source,selection=None):
    d=deepcopy(source)
    site=site_shape(d)
    if site.is_empty or not site.is_valid:
        raise ValueError('대지 경계를 확인하세요.')
    base=cost_plan.plan(d,closed=True)
    if selection is not None:
        selection=set(map(tuple,selection))
        if not selection.issubset(tiles(d)):
            raise ValueError('모델에 없는 구역입니다.')
        if d.get('glbBuildings',{}).get('items'):
            raise ValueError('GLB 상세 모델은 전체 범위 경량화만 지원합니다.')
        keep=set(d.get('cityDetail',{}).get('specialIds',[]))
        for b in d['buildings']:
            if (b.get('target') or b.get('manual') or b.get('locked') or district(b) in selection
                    or site.distance(polygon(b['loops']))<=cost_plan.PROTECTED_DISTANCE):
                keep.add(b['id'])
        d['buildings']=[b for b in d['buildings'] if b['id'] in keep]
        indices={str(b['id']):i for i,b in enumerate(d['buildings'])}
        for item in (d.get('facades') or {}).get('items',[]):
            if item['buildingId'] not in indices:
                raise ValueError('사진을 연결한 건물이 제외됩니다. 전체 범위 경량화를 선택하세요.')
            item['index']=indices[item['buildingId']]
    # Assign whole objects, not cut solids. Never renumber survey arrays independently.
    sets=locations(d)
    street=d['streets']
    furniture=street['furniture']
    remap={}
    for kind,rows in sets.items():
        far=set(base['repetitions'].get(kind,[]))
        indices=[i for i,p in enumerate(rows) if selection is None or i not in far or tile(p) in selection]
        remap[kind]={old:i for i,old in enumerate(indices)}
        rows[:]=[rows[i] for i in indices]
    if 'registered_lights' in street:
        mapping=remap['lights']
        street['registered_lights']=[dict(row,index=mapping[row['index']]) for row in street['registered_lights'] if row['index'] in mapping]
    if 'registered_trees' in street:
        street['registered_trees']=[r for i,r in enumerate(street['registered_trees']) if i in remap['street_trees']]
    for k in ('lights','trees'):
        if k in furniture:
            street.setdefault('stats',{})[k]=len(furniture[k])
    # Preserve the original protection decision even after filtering.
    repetitions={kind:[remap[kind][i] for i in values if i in remap[kind]] for kind,values in base['repetitions'].items()}
    d['viewPlan']=dict(repetitions=repetitions,tileSize=SIZE,
                       selected=None if selection is None else sorted(selection),protectedM=cost_plan.PROTECTED_DISTANCE)
    report=dict(buildings=[len(source['buildings']),len(d['buildings'])],
                placements=[sum(map(len,locations(source).values())),sum(map(len,sets.values()))],
                far=sum(map(len,repetitions.values())),plan=d['viewPlan'])
    return d,report


def _results(path):
    return {p.name:history.file_hash(p) for p in path.iterdir() if p.is_file() and p.name!='경량화.json'}


def generate(src,formats,selection=None,reuse=True):
    from .rhino_export import export_model
    from .actual import provenance
    from datetime import datetime
    if not formats or set(formats)-{'skp','3dm'}:
        raise ValueError('저장할 형식을 선택하세요.')
    index=src/'대지검토'
    index.mkdir(exist_ok=True)
    before=refresh.hashes(src)
    key=history.fingerprint([__version__,before,sorted(formats),None if selection is None else sorted(selection)])
    if reuse:
        for p in sorted(index.glob('*_경량화/경량화.json'),reverse=True):
            try:
                record=refresh.read(p)
                if (record.get('key')==key and record.get('files')==_results(p.parent)
                        and all(('대지모델.'+suffix) in record['files'] for suffix in formats)):
                    return p.parent,record,True
            except (OSError,ValueError,AttributeError,KeyError):
                continue
    d,record=prepare(refresh.read(src/'model.json'),selection)
    spec=refresh.read(src/'input.json')
    spec.update(detailMode='balanced',costSettingsFingerprint=None,viewCopy=True)
    with TemporaryDirectory(dir=index) as name:
        work=Path(name)/'검사'
        work.mkdir()
        for asset in history.ASSETS:
            if asset!='input.json' and (src/asset).is_file():
                shutil.copyfile(src/asset,work/asset)
        history.store(work,'model.json',d)
        history.store(work,'input.json',spec)
        from . import city_detail
        city_detail.write_inventory(work,d)
        provenance(work,d)
        if '3dm' in formats:
            export_model(work/'model.json')
        if 'skp' in formats:
            history.store(work,'cost_plan.json',dict(repetitions=d['viewPlan']['repetitions'],merges=[]))
            from .export_cad import export
            export(work,d,verify_paint=True)
            run._render(work,d,spec,*run._application(),verify=True,skp_only=True)
            (work/'cost_plan.json').unlink(missing_ok=True)
            (work/'대지모델.skb').unlink(missing_ok=True)
        if refresh.hashes(src)!=before:
            raise ValueError('출력 도중 원본이 바뀌었습니다.')
        record.update(key=key,files=_results(work),sizes={})
        for suffix in formats:
            filename='대지모델.'+suffix
            record['sizes'][suffix]=[(src/filename).stat().st_size if (src/filename).exists() else None,
                                     (work/filename).stat().st_size]
        history.store(work,'경량화.json',record)
        result=index/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_경량화')
        work.rename(result)
    return result,record,False

"""One opt-in, local-only detail configuration for fresh and saved scenes."""
import json
import re
from pathlib import Path

from . import auto_history as history, civil21, facade, landmarks

FIELDS={'version','landmarks','bridges','facades'}


def parse(path):
    path=Path(path)
    if not path.is_file() or path.suffix.lower()!='.json' or path.stat().st_size>2_000_000:
        raise ValueError('2 MB 이내의 도시 상세 JSON을 선택하세요.')
    try:
        cfg=json.loads(path.read_text('utf-8-sig'))
    except (UnicodeError,ValueError,RecursionError):
        raise ValueError('도시 상세 설정은 UTF-8 JSON 형식으로 저장하세요.') from None
    if (not isinstance(cfg,dict) or set(cfg)-FIELDS or cfg.get('version',1)!=1 or
            any(not isinstance(cfg.get(k,[]),list) for k in FIELDS-{'version'})):
        raise ValueError('도시 상세 1 형식과 landmarks, bridges, facades 목록을 확인하세요.')
    return cfg


def active(data):
    return bool((data.get('cityDetail') or {}).get('enabled'))


def attached(data):
    return bool(data.get('landmarks') or data.get('facades') or (data.get('civil21') or {}).get('sections'))


def identify(data):
    """Candidates for manual review only. Never guess architecture from a name."""
    from shapely.geometry import Polygon
    custom=landmarks.hidden_ids(data)
    glb={str(i['id']) for i in (data.get('glbBuildings') or {}).get('items',[])}
    for row in data['buildings']:
        reasons=[]
        name=str(row.get('name') or '')
        if re.search(r'월드컵|경기장|스타디움|야구장|종합운동장|체육관|아레나|돔구장|stadium|arena',name,re.I):
            reasons.append('경기·공연 시설명')
        if re.search(r'전망대|타워|tower',name,re.I):
            reasons.append('탑·타워 명칭')
        if row['height']>=150 or (row.get('floors') or 0)>=40:
            reasons.append('높이 또는 층수')
        if Polygon(row['loops'][0], row['loops'][1:]).area>=5000:
            reasons.append('넓은 평면')
        if not reasons:
            continue
        fid=row['id']
        status=('원본 유지' if row.get('target') or row.get('clipped') else
                'OBJ' if fid in custom else 'GLB' if fid in glb else '기본 외곽')
        yield dict(id=fid,name=name,reason=reasons,status=status)


def prepare(folder,data,spec,args):
    path=getattr(args,'city_assets',None)
    enabled=getattr(args,'city_detail',None)
    if enabled is False and path:
        raise ValueError('도시 상세 자료를 선택한 상태에서 상세를 끌 수 없습니다.')
    if not path and enabled is not True and not active(data):
        return
    if enabled is False:
        facade.clear(data)
        for k in ('landmarks','civil21','cityDetail'):
            data.pop(k,None)
        spec.pop('cityDetail',None)
    else:
        if data.get('scene_mode') not in ('projection','geometry'):
            raise ValueError('도시 상세는 입체 모델링 또는 영상 투영에서 사용하세요.')
        saved=active(data) and not path
        data['cityDetail']={'enabled':True,'version':1}
        if not saved:
            cfg=parse(path) if path else {}
            directory=Path(path).resolve().parent if path else folder
            facade.clear(data)
            landmarks.prepare(data,cfg.get('landmarks',[]),directory)
            facade.prepare(folder,data,cfg.get('facades',[]),directory)
            civil21.prepare(data,cfg.get('bridges',[]))
        elif data['scene_mode']=='geometry':
            # Do not carry embedded photos in an explicitly image-free copy.
            facade.clear(data)
        specials={fid for item in data.get('landmarks',[]) for fid in item['buildingIds']}
        specials.update(r['buildingId'] for r in (data.get('facades') or {}).get('items',[]))
        data['cityDetail']['specialIds']=sorted(specials)
        spec['cityDetail']=True
        write_inventory(folder,data)
    spec['costSettingsFingerprint']=None if path else spec.get('costSettingsFingerprint')
    history.store(folder,'input.json',spec)
    history.store(folder,'model.json',data)


def write_inventory(folder,data):
    if not active(data):
        return
    summary=dict(candidates=list(identify(data)),
                 landmarks=[{k:v for k,v in row.items() if k not in ('mesh','faceColors')} for row in data.get('landmarks',[])],
                 facades=(data.get('facades') or {}).get('items',[]),
                 bridges={k:v for k,v in data.get('civil21',{}).items() if k!='sections'})
    from . import forest
    summary['lod']=forest.plan(data)['counts']
    history.store(folder,'도시상세_확인.json',summary)
    facade.write_index(folder,data)
    lines=[describe(data),'건물 명칭 또는 높이 150m·40층·평면 5,000㎡ 기준의 검토 후보입니다. 법정 분류나 원본 형상의 존재 여부를 판정하지 않습니다.']
    lines.extend(f"{r['name']} · {r['id']} · {', '.join(r['reason'])} · {r['status']}" for r in summary['candidates'])
    for row in summary['bridges'].get('decks',[]):
        gap=row.get('minTerrainGapM')
        msg='지형 이격 미확인' if gap is None else f'모델 지형 최소 이격 {gap}m'
        if (row.get('roadBelowM2') or 0)>0 and (gap is None or gap<2.5):
            msg+=' · 하부 도로 겹침 검토 필요'
        lines.append(f"상판 {row['id']} · 두께 {row.get('thickness','')}m · "+msg)
    for row in summary['bridges'].get('underpasses',[]):
        lines.append(f"지하차도 {row.get('id','')} · {row.get('status','')} · {row.get('reason','')}")
    lines.append('모델의 지형 이격은 실제 통과 높이가 아닙니다. 도로 중첩부 2.5m 미만은 우선 검토용 표시이며 설계 기준을 뜻하지 않습니다.')
    lines.extend(f"교량 단면 보류 · {r['reason']}" for r in summary['bridges'].get('issues',[]))
    (folder/'도시상세_확인.txt').write_text('\n'.join(lines),encoding='utf-8-sig')
    print(lines[0],flush=True)
    for r in summary['bridges'].get('issues',[]):
        print('교량 단면 보류 · '+r['reason'],flush=True)


def describe(data):
    if not active(data):
        return ''
    civil=data.get('civil21') or {}
    return (f"도시 상세 · 특수 형상 {len(data.get('landmarks',[]))}개 · 사진 {len((data.get('facades') or {}).get('items',[]))}면"
            f" · 교량 단면 {civil.get('applied',0)}건 적용, {civil.get('held',0)}건 보류 · 지지면·표고는 기획 검토용")

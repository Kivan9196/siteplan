"""Optional civic registers and field data. Resolve before any renderer runs."""
import csv
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from . import auto_history as history

LABELS = {'heights': '건축물대장 높이', 'trees': '가로수 위치·수종', 'survey': '가로등·실측',
          'sizes': '가로수 수고·수관폭', 'measured': '건물·등주 실측', 'water': '하천 수위 (새 모델)'}
DEFAULTS = {'trees': 'OA-23040.xlsx', 'heights': 'OA-22424.csv', 'survey': 'OA-22205.csv',
            'sizes': '가로수_측정.csv', 'measured': '건물등주_측정.csv', 'water': '관측수위.csv'}
CITY = {'trees','heights','survey'}
REPORT = '실제자료_적용.json'


def default_dir():
    from ..preferences import location
    return location('actual')


def options(command):
    for key, title in LABELS.items():
        command.add_argument('--actual-'+key, metavar='FILE', help=title+' 자료')
    command.add_argument('--tree-priority', action='store_true',
                         help='등록 가로수 3m 이내의 추정 가로등 제외')
    command.add_argument('--registered-trees-only', action='store_true',
                         help='가로수 채택 시 남는 규칙 배치 제외')


def inputs(args):
    return {k: Path(value) for k in LABELS if (value := getattr(args, 'actual_'+k, None))}


def digest(path):
    if not path.is_dir():
        return history.file_hash(path)
    hashes = sorted(history.file_hash(p) for p in path.iterdir()
                    if p.is_file() and p.suffix.lower() == '.csv')
    if not hashes:
        raise ValueError('표제부 CSV가 없습니다.')
    return hashlib.sha256('|'.join(hashes).encode()).hexdigest()


def signature(args):
    files = {key: digest(path) for key, path in inputs(args).items()}
    if files:
        files['registeredOnly'] = bool(getattr(args, 'registered_trees_only', False))
        if getattr(args, 'tree_priority', False) and 'trees' in files:
            files['treePriority'] = True
    return files


def _candidate(model):
    # These adapters only replace building fields and furniture lists. The TIN and
    # imagery can be large and are strictly read-only, even on a failed import.
    street = model.get('streets') or {}
    items = street.get('furniture', {})
    furniture = {**items, 'lights': list(items.get('lights', [])),
                 'trees': list(items.get('trees', []))}
    return dict(model, buildings=[dict(b) for b in model['buildings']],
                streets=dict(street, stats=dict(street.get('stats', {})), furniture=furniture))


def _outside(model):
    # Generous window around Seoul, including the maximum modelling radius.
    x, y = model['origin'][:2]
    return not (160000 < x < 240000 and 510000 < y < 590000)


def apply(model, args, *, footprints=None, addresses=None, new_terrain=False):
    from . import registered_heights, registered_trees, survey_points, tree_sizes, measured
    sources = inputs(args)
    if not sources:
        return {}
    reports = dict(model.get('realSources') or {})
    latest = {}
    for key, path in sources.items():
        prior = reports.get(key, {})
        if key == 'water':
            if not new_terrain:
                print('관측 수위는 지형 계산이 필요한 새 모델에서만 적용됩니다.', flush=True)
                if not prior:
                    reports[key] = latest[key] = dict(status='held', applied=0, reason='새 모델에서 선택 필요')
            else:
                reports[key] = latest[key] = model.get('detail', {}).get('observedWater') or dict(
                    status='held', applied=0, reason='관측 가능한 하천 지형 없음')
            continue
        expand = (key == 'trees' and prior.get('applied') and prior.get('registeredOnly')
                  and getattr(args,'tree_priority',False) and getattr(args,'registered_trees_only',False)
                  and not prior.get('treePriority') and not reports.get('sizes',{}).get('applied'))
        if prior.get('applied') and not expand and key != 'heights':
            print(LABELS[key]+' · 이미 적용됨. 다른 자료로 교체하려면 최초 모델을 선택하세요.', flush=True)
            continue
        print(LABELS[key]+' 자료 대조 중…', flush=True)
        draft = _candidate(model)
        try:
            if key in CITY and _outside(model) and path == default_dir()/DEFAULTS[key]:
                report = dict(status='held', applied=0, reason='서울시 자료 범위 밖')
            else:
                stamp = digest(path)
                if key == 'heights':
                    report = registered_heights.apply(draft, path, footprints=footprints, addresses=addresses,
                                                      resolve_overlaps=new_terrain and not prior)
                    if prior.get('applied') and report.get('applied'):
                        used = {r['ledgerId'] for r in prior['changes']}
                        if any(r['ledgerId'] in used for r in report['changes']):
                            raise ValueError('동일 표제부 재사용')
                        history_rows = [dict(r, sha256=r.get('sha256',prior.get('sha256'))) for r in prior['changes']]
                        report.update(changes=history_rows + report['changes'],
                                      applied=report['applied'] + len(history_rows),
                                      candidates=report['candidates'] + len(history_rows))
                elif key == 'measured':
                    report = measured.apply(draft, path)
                elif key == 'sizes':
                    report = tree_sizes.apply(draft, path)
                elif key == 'trees':
                    if expand:
                        street = draft['streets']
                        original = street.pop('registered_trees')
                        if (stamp != prior.get('sha256') or street.get('registered_lights')
                                or len(original) != prior['applied']
                                or any('sizeSource' in row for row in original)
                                or street['furniture']['trees'] != [row['xyz'] for row in original]):
                            raise ValueError('기존 가로수 보존')
                        street['furniture']['trees'] = []
                    if getattr(args, 'tree_priority', False):
                        report = registered_trees.apply(draft, path, priority=True)
                        report['treePriority'] = True
                    else:
                        report = registered_trees.apply(draft, path)
                    if expand:
                        fresh = {(r['sheet'],r['row']):r for r in street.get('registered_trees',[])}
                        if len(fresh) <= len(original) or any(
                                fresh.get((r['sheet'],r['row'])) != r for r in original):
                            raise ValueError('기존 가로수 보존')
                        report.update(previous=prior['previous'], expandedFrom=len(original))
                    if report['applied'] and getattr(args, 'registered_trees_only', False):
                        street = draft['streets']
                        n = report['applied']
                        street['furniture']['trees'] = street['furniture']['trees'][:n]
                        street['stats']['trees'] = n
                        report.update(removed=report['previous'], retained=0, registeredOnly=True)
                else:
                    report = survey_points.apply(draft, path)
                if digest(path) != stamp:
                    raise ValueError('source changed')
                report['sha256'] = stamp
                json.dumps(report, allow_nan=False)
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, csv.Error, RuntimeError) as error:
            # Do not expose local paths or accept a partially parsed file.
            report = dict(status='held', applied=0, reason='파일·열·좌표 또는 읽는 중 변경 확인 필요',
                          error=type(error).__name__)
        if report.get('applied'):
            model.update(buildings=draft['buildings'], streets=draft['streets'])
            if key=='heights' and 'omitted' in draft:
                model['omitted']=draft['omitted']
        elif prior.get('applied'):
            print(LABELS[key]+' · 신규 일치 없음. 기존 자료 유지', flush=True)
            continue
        reports[key] = latest[key] = report
    model['realSources'] = reports
    return latest


def describe(data):
    reports = data.get('realSources', {})
    lines = []
    for key, title in LABELS.items():
        row = reports.get(key)
        if not row:
            continue
        n = row['applied']
        line = f'{title} · {n:,}건 적용'
        if key == 'heights':
            duplicates=sum(bool(c.get('previousOutline')) for c in row.get('changes',[]))
            if duplicates:
                line += f" · 대장과 주소가 일치하는 중복 윤곽 {duplicates}동 정리"
            line += f" · 층수 추정 잔여 {sum(bool(b.get('estimated')) for b in data['buildings']):,}동"
        if key == 'trees':
            line += f" · 규칙 배치 잔여 {len(data['streets']['furniture'].get('trees', []))-n:,}그루"
            if row.get('displacedLights'):
                line += f" · 겹친 추정 가로등 {len(row['displacedLights'])}개 제외"
        if key == 'measured':
            line += f" · 건물 {row.get('buildings',0)}동 · 등주 {row.get('lights',0)}개"
        if key == 'survey':
            line += f" · 가로등 {row.get('lights_applied',0)}개 · 기단 {row.get('bases_applied',0)}동"
            if row.get('lights_applied'):
                line += f" · 가로등 신규 {row.get('lights_added',0)}개 / 대체 {row.get('lights_replaced',0)}개"
        lines.append(line)
        if key == 'water':
            for observation in row.get('records', []):
                lines.append(f"  {observation['stationId']} · {observation['observedAt']} · EL {observation['heightEl']:.3f} m")
        if key == 'trees' and row.get('species'):
            lines.append('  수종 · '+', '.join(f'{k} {v}그루' for k,v in row['species'].items()))
        if key == 'heights':
            for change in row.get('changes', []):
                lines.append(f"  {change['id']} · {change['floors']}층 · {change['beforeM']:.2f} m → {change['afterM']:.2f} m · {change.get('matchReason','기존 대장 대조')}")
        if row.get('reason'):
            lines.append('  '+row['reason'])
        if row.get('held'):
            lines.append('  보류 · '+', '.join(f'{k} {v}' for k,v in row['held'].items()))
    evidence=data.get('detail',{}).get('laneElevation')
    if evidence:
        lines.append(f"정밀도로지도 양쪽 차로 표고로 보간한 점 {evidence['applied']}개 · 측량점 유지 · 도로차로표고.json")
    if lines:
        lines.append('등록 위치·수종과 대장 높이는 행정자료입니다. 수목 형태와 보도 단차, 측정값이 없는 수목 치수·등주 높이·방향은 추정입니다.')
    return lines


def _safe(text):
    return "'"+text if text.lstrip().startswith(('=', '+', '-', '@')) else text


def provenance(folder, data):
    """Readable even without municipal input files or any optional ortho imagery."""
    detail=data.get('detail',{})
    street=data.get('streets',{})
    furniture=street.get('furniture',{})
    buildings=data.get('buildings',[])
    lines=['지적도 및 대지 생성 · 기본 모델의 자료 구분',
           '지표 지도는 지적·지목과 주변 공간정보로 그렸습니다. 항공사진은 별도 선택 사항입니다.',
           '지형 자료 · '+str(data.get('source','출처 기록 없음')),
           f"건물 {len(buildings):,}동 중 층수로 높이를 계산한 건물 {sum(bool(b.get('estimated')) for b in buildings):,}동",
           f"가로수 위치 · 등록 {len(street.get('registered_trees',[])):,} / 전체 {len(furniture.get('trees',[])):,}그루",
           f"가로등 위치 · 등록 {len(street.get('registered_lights',[])):,} / 전체 {len(furniture.get('lights',[])):,}개",
           f"공원 수목 규칙 배치 {len(detail.get('trees',[])):,}그루",
           '보도 단차와 시설물의 두께는 모델 표현값입니다. 물높이는 관측 기록이 없는 경우 추정입니다.']
    evidence=detail.get('laneElevation')
    if evidence:
        history.store(folder,'도로차로표고.json',dict(origin=data['origin'],**evidence))
        lines.append('도로의 보간점은 인접 차로의 표고를 이용한 계산값입니다. 개별 지점의 측량값과 다를 수 있습니다.')
    from .confidence import describe as provenance_notes
    lines.extend(provenance_notes(data))
    from .confidence import spot_check
    checked=spot_check(data)
    if checked:
        history.store(folder,'표고점대조.json',dict(origin=data['origin'],rows=checked))
        flags=[x['status'] for x in checked]
        lines.append(f"원자료 표고점과 최종 지형 대조 · 5cm 이내 {flags.count('일치')} / 확인 필요 {flags.count('확인 필요')} / 수면 제외 {flags.count('수면 제외')} / 지형 밖 {flags.count('지형 밖')} · 현장 측량 검증과 별개")
    lines.extend(describe(data))
    (Path(folder)/'기본모델_자료구분.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8-sig')


def record(folder, data, spec):
    provenance(folder,data)
    reports = data['realSources']
    spec['actualSources'] = {k: {f:v for f,v in r.items() if f in
                                 ('sha256','dataset','status','applied','registeredOnly','treePriority')}
                             for k,r in reports.items()}
    history.store(folder, REPORT, dict(version=1, sources=reports))
    lines = describe(data)
    for key, row in reports.items():
        if key in CITY and row.get('sha256') and (key != 'survey' or 'OA-22205' in row.get('source','')):
            code = Path(DEFAULTS[key]).stem
            lines.append(f'서울 열린데이터광장 · {LABELS[key]} · https://data.seoul.go.kr/dataList/{code}/S/1/datasetView.do')
    for line in lines:
        print(line, flush=True)
    (folder/'실제자료_적용.txt').write_text('\n'.join(lines)+'\n', encoding='utf-8-sig')
    x, y = data['origin'][:2]
    with (folder/'가로수_대조.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        out = csv.writer(stream)
        out.writerow(('번호','구분','수종','X_5186_m','Y_5186_m','모델상대Z_m','원본시트','원본행',
                      '수고_m','수관폭_m','측정일','측정ID','치수출처'))
        street = data['streets']
        trees = street.get('registered_trees', [])
        for i, (a,b,c) in enumerate(street.get('furniture', {}).get('trees', [])):
            tree = trees[i] if i < len(trees) else {}
            species = tree.get('species', '')
            if species.lstrip().startswith(('=', '+', '-', '@')):
                species = "'"+species
            out.writerow([i+1, '등록' if tree else '추정', species, round(a+x,4), round(b+y,4), c,
                          tree.get('sheet',''), tree.get('row',''), tree.get('heightM',''),tree.get('crownM',''),
                          tree.get('sizeDate',''), *[_safe(tree.get(k,'')) for k in ('sizeId','sizeSource')]])
    _templates(folder, data)
    history.store(folder, 'model.json', data)
    history.store(folder, 'input.json', spec)


def _templates(folder, data):
    """Blank measurements with reference identifiers, never re-used as readings."""
    from . import tree_sizes, measured, observed_water
    from shapely.geometry import Polygon
    x,y = data['origin'][:2]
    street = data['streets']
    dest = folder/'실측양식'
    dest.mkdir(exist_ok=True)
    def write(name, header, rows):
        path = dest/name
        if path.exists():
            return
        with path.open('x', encoding='utf-8-sig', newline='') as stream:
            output = csv.writer(stream)
            output.writerow(header)
            output.writerows(rows)
    def ref(a,b):
        return round(x+a,5), round(y+b,5), 'EPSG:5186'
    write(DEFAULTS['sizes'],tree_sizes.COLUMNS,[
        [f"T{t['sheet']}-{t['row']}",*ref(*t['xyz'][:2]),_safe(t['species']),'','','','']
        for t in street.get('registered_trees',[]) if not t.get('heightM')])
    targets = []
    for b in data['buildings']:
        if b.get('loops') and measured.eligible(b):
            p = Polygon(b['loops'][0], b['loops'][1:]).representative_point()
            if not p.is_empty:
                targets.append(['building',_safe(str(b['id'])),*ref(p.x,p.y),'','','',''])
    for lamp in street.get('registered_lights',[]):
        if not lamp.get('measureSource'):
            xy = street['furniture']['lights'][lamp['index']][:2]
            targets.append(['light',_safe(lamp['id']),*ref(*xy),'','','',''])
    write(DEFAULTS['measured'],measured.COLUMNS,targets)
    write(DEFAULTS['water'],observed_water.COLUMNS,[
        [_safe(s['id'])] + ['']*(len(observed_water.COLUMNS)-1)
        for s in data.get('hydro',{}).get('surfaces',[]) if s.get('kind')=='river'
        and s.get('status')=='accepted'])


def _outlines(args, spec, stage):
    if not getattr(args, 'actual_heights', None):
        return None, None
    if getattr(args, 'outlines', None):
        d = Path(args.outlines)
        return d/'LT_C_BLDGINFO.json', d/'LT_C_SPBD.json'
    if not getattr(args, 'query_outlines', False):
        return None, None
    from . import run
    os.environ.update(run._site_env(stage,spec))
    sys.path.insert(0,str(run.HERE))
    try:
        from site_data import configure, query
        from .extent import footprint
        configure()
        area = footprint(tuple(spec['center']),spec['bounds'],spec.get('radius') or 0)
        return list(query('LT_C_BLDGINFO',area=area)), list(query('LT_C_SPBD',area=area))
    except (ValueError, RuntimeError, OSError, KeyError):
        print('2D 건물·주소 윤곽 조회 실패 · 대장 높이는 기존 값 유지', flush=True)
        return None, None
    finally:
        sys.path.pop(0)


def replay(args):
    """Render a fresh sibling from saved model data; never edit the user's files."""
    from . import run, rhino_export
    from .glb_replay import _load, _verify_source, MAX_BYTES
    if set(inputs(args)) == {'water'}:
        raise ValueError('관측 수위는 지형을 다시 계산하는 새 모델에서만 적용됩니다.')
    old = Path(args.folder).resolve()
    data, model_hash = _load(old, 'model.json', MAX_BYTES)
    spec, input_hash = _load(old, 'input.json', 4*1024**2)
    if (not isinstance(data.get('buildings'), list) or not isinstance(data.get('streets'),dict)
            or not (old/'ground.png').is_file() or len(spec.get('center',[]))!=2 or len(spec.get('bounds',[]))!=4
            or list(spec['center']) != list(data.get('origin',[])[:2])):
        raise ValueError('입력 범위, 모델, 지형 지도를 같은 결과 폴더에서 선택하세요.')
    hashes = {'model.json':model_hash, 'input.json':input_hash}
    only = bool(getattr(args, 'rhino_only', False))
    with TemporaryDirectory(prefix='.actual_',dir=old.parent) as tmp:
        stage = Path(tmp)
        for name in history.ASSETS:
            if name != 'input.json' and (old/name).is_file():
                shutil.copyfile(old/name, stage/name)
                hashes[name] = history.file_hash(stage/name)
        _verify_source(old,hashes)
        footprints, addresses = _outlines(args, spec, stage)
        from . import city_detail
        protected=set(data.get('cityDetail',{}).get('specialIds',[]))
        def locked_shape():
            return [(i,b['id'],b['base'],b['height'],repr(b['loops']))
                    for i,b in enumerate(data['buildings']) if b['id'] in protected]
        original=locked_shape()
        changes = apply(data, args, footprints=footprints, addresses=addresses)
        if original!=locked_shape():
            raise ValueError('상세 자료가 연결된 건물의 위치나 높이가 바뀝니다. 도시 상세를 끈 사본에서 갱신 후 다시 지정하세요.')
        city_detail.write_inventory(stage,data)
        if not any(row.get('applied') for row in changes.values()):
            raise ValueError('일치하는 자료가 없어 사본을 만들지 않았습니다.\n'+'\n'.join(describe(data)))
        spec.pop('costSettingsFingerprint',None)
        spec.update(detailMode='full', actualReplay={'sourceHashes':hashes})
        if only:
            from .. import rhino_versions
            spec.update(output=f'rhino{rhino_versions.target()}',fastView=False)
        else:
            spec.pop('output',None)
        record(stage,data,spec)
        message = '저장 자료의 실제자료 적용 사본 · 기존 문서의 수동 편집은 포함되지 않습니다.\n'+'\n'.join(describe(data))
        if not only:
            exe, template = run._application()
            run._render(stage, data, spec, exe, template)
            (stage/'완료.txt').write_text(message, encoding='utf-8-sig')
        if only or getattr(args,'rhino',False):
            rhino_export.export_model(stage/'model.json')
            (stage/'Rhino완료.txt').write_text(message, encoding='utf-8-sig')
        _verify_source(old,hashes)
        new = old.parent / datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        stage.rename(new)
    print('실제자료 적용 사본 저장 위치',new,flush=True)
    if not only:
        run._write_city_diagnostic(new)
    if not args.no_view:
        if only:
            rhino_export.open_result(new/'대지모델.3dm')
        else:
            run._open_live(exe,new,new/'대지모델.skp',spec,run._fast_view(spec,args.no_fast_view))
    return new

"""Isolated SketchUp sessions, one immutable source workbook per execution."""
from collections import Counter
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from shapely.ops import unary_union
from .extent import extent
from .elements import LABELS, MARK_KEYS, parse
from . import auto_history

HERE = Path(__file__).resolve().parent
_FAST_VIEW_MIN_FACES = 80_000
_FAST_VIEW_REPORT_LIMIT = 8 * 1024 * 1024
_GLB_VERIFY_FAILURE = '주변 건물 상세 검증 실패'


class _BuildingGLBVerificationError(ValueError):
    pass


def _write_city_diagnostic(folder):
    try:
        from .diagnostics import generate
        report = generate(folder)
    except Exception as exc:
        print(f'경고 · 도시 진단 생성 실패 ({type(exc).__name__}) · {exc}', flush=True)
        return
    print('도시 진단 저장 위치', report, flush=True)


def _application():
    from ..sketchup_versions import require
    selected = require()
    print(f"SKP · {selected['label']} · {selected['note']}",flush=True)
    return Path(selected['path']),Path(selected['template'])


def _launch(exe, folder, script, path, verify=False, *, extra_env=None):
    from ..preferences import public_env
    env = dict(public_env(),SITEPLAN_SITE_RUN=str(folder))
    env['SITEPLAN_AUTO_VERIFY'] = '1' if verify else '0'
    env['SITEPLAN_COST_VERIFY'] = '1' if script=='sketchup.rb' else '0'
    if extra_env is not None:
        env.update(extra_env)
    return subprocess.Popen([str(exe),'-RubyStartup',str(HERE/script),str(path)],env=env,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def _site_env(folder, spec):
    return dict(SITEPLAN_SITE_RUN=str(folder), SITEPLAN_SITE_PYTHON=sys.executable,
                SITEPLAN_CENTER=json.dumps(spec['center']), SITEPLAN_BOUNDS=json.dumps(spec['bounds']),
                SITEPLAN_RADIUS=str(spec.get('radius') or 0))


def _open_live(exe, folder, path, spec, fast_view, *, plain=True, view_only=False):
    enabled = fast_view and _fast_view_model_size(folder)
    settings = dict(SITEPLAN_FAST_VIEW='1' if enabled else '0', SITEPLAN_VIEW_MODEL=str(path),
                    SITEPLAN_VIEW_ONLY='1' if view_only else '0', SITEPLAN_PLAIN='1' if plain else '0',
                    **_site_env(folder,spec))
    return _launch(exe,folder,'live.rb',path,extra_env=settings)


def _fast_view_model_size(folder):
    """Keep the requested setting when an older result has no usable face count."""
    try:
        with (folder/'reopened.json').open('rb') as stream:
            payload = stream.read(_FAST_VIEW_REPORT_LIMIT + 1)
        if len(payload) > _FAST_VIEW_REPORT_LIMIT:
            return True
        report = json.loads(payload)
    except (OSError, ValueError, RecursionError):
        return True

    geometry = report.get('costGeometry') if isinstance(report,dict) else None
    faces = geometry.get('expandedFaces') if isinstance(geometry,dict) else None
    return type(faces) is not int or faces < 0 or faces >= _FAST_VIEW_MIN_FACES


def _fast_view(spec, no_fast_view):
    return spec.get('fastView',True) is not False if no_fast_view is None else not no_fast_view


def _verify_building_glb(data, built, reopened):
    glb = data.get('glbBuildings') or {}
    items = glb.get('items') or []
    snapshots = [report.get('glbBuildings') for report in (built,reopened)]
    if not items:
        if any(isinstance(value,dict) and value.get('applied') for value in snapshots):
            raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 적용 후보가 없는 건물에 상세가 표시됩니다.')
        return None
    report = snapshots[0]
    if not isinstance(report,dict) or report != snapshots[1]:
        raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 저장과 재열기의 출력 증거가 다릅니다.')
    entries = report.get('entries')
    expected = {item['index']:item['source'] for item in items}
    if (report.get('version') != 1 or len(expected) != len(items) or
            not isinstance(entries,list) or len(entries) != len(expected) or
            report.get('requested') != len(items)):
        raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 건별 출력 기록이 누락되었습니다.')
    found = {}
    applied = faces = 0
    for entry in entries:
        if (not isinstance(entry,dict) or type(entry.get('index')) is not int or
                type(entry.get('source')) is not int or type(entry.get('applied')) is not bool or
                type(entry.get('faces')) is not int or entry['faces'] < 0 or
                entry.get('sourceSolid') is not True or entry.get('sourceHidden') is not entry['applied'] or
                bool(entry['faces']) is not entry['applied']):
            raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 상세 면과 보존 원본 상태가 맞지 않습니다.')
        found[entry['index']] = entry['source']
        applied += entry['applied']
        faces += entry['faces']
    if (found != expected or report.get('applied') != applied or
            report.get('fallback') != len(items)-applied or report.get('faces') != faces):
        raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 원본 대응 또는 적용 수량이 다릅니다.')
    return report


def _render(folder, data, spec, exe, template, verify=False, *, skp_only=False):
    from .export_cad import export
    from . import auto_verify

    if skp_only:
        pass
    elif verify:
        export(folder,data,verify_paint=True)
    else:
        export(folder,data)
    if not skp_only:
        print('3D DXF · 건물검토 CSV 저장 완료',flush=True)
    dxf = auto_verify.dxf(folder,data) if verify else None
    if verify:
        auto_verify.final_dxf(folder,data,dxf)

    def check(path,stage):
        proc = _launch(exe,folder,'sketchup.rb',path,verify)
        try:
            for _ in range(1800 if spec.get('radius') else 360):
                if (folder/'error.log').is_file():
                    error = (folder/'error.log').read_text(encoding='utf8')
                    if error.startswith(_GLB_VERIFY_FAILURE):
                        raise _BuildingGLBVerificationError(error.splitlines()[0])
                    raise RuntimeError(error)
                if (folder/(stage+'.pass')).is_file():
                    report = json.loads((folder/(stage+'.json')).read_bytes())
                    if (verify or skp_only or report.get('costGeometry')) and proc is not None:
                        if proc.wait(timeout=15)!=0:
                            raise RuntimeError('검사용 SketchUp 프로세스가 비정상 종료되었습니다.')
                    from ..sketchup_versions import verify_runtime
                    verify_runtime(exe,report.get('version'))
                    return report
                if proc is not None and proc.poll() is not None:
                    break
                time.sleep(1)
            raise RuntimeError('SketchUp 생성 창 또는 라이선스를 확인하세요.')
        except BaseException:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)
            raise

    source = folder/'source.skp'
    shutil.copyfile(template,source)
    print('SketchUp 생성 중 · 검사 창이 자동으로 열리고 닫힙니다.',flush=True)
    started = time.monotonic()
    from .bodies import write_plan
    body_path = folder/'civil_bodies.jsonl'
    try:
        write_plan(data,body_path)
        if (data.get('cityDetail') or {}).get('enabled'):
            from . import forest
            forest.write_plan(data,folder)
        built = check(source,'built')
    finally:
        body_path.unlink(missing_ok=True)
    build_seconds = time.monotonic()-started
    pack = None
    if skp_only:
        from .cost_pack import compact
        pack = compact(folder/'대지모델.skp')
        if pack.get('status') not in ('compacted','no_saving'):
            raise ValueError(f"SKP 압축 검증 보류 ({pack.get('status')})")
    checked = folder/'verify.skp'
    shutil.copyfile(folder/'대지모델.skp',checked)
    started = time.monotonic()
    reopened = check(checked,'reopened')
    if built.get('civil') != reopened.get('civil'):
        raise ValueError('저장 후 도로·블록 또는 시설 입체 검사 불일치')
    for key in ('landmarks','cityLod'):
        if built.get(key)!=reopened.get(key):
            raise ValueError('도시 상세 저장·재열기 불일치 · '+key)
    if (built.get('facades') or {}).get('pixelHashes')!=(reopened.get('facades') or {}).get('pixelHashes'):
        raise ValueError('건물 사진 저장·재열기 불일치')
    glb_output = _verify_building_glb(data,built,reopened)
    reopened['costTimes'] = dict(buildSeconds=round(build_seconds,3),reopenSeconds=round(time.monotonic()-started,3),pack=pack)
    if skp_only or reopened.get('costGeometry'):
        auto_verify.cost_reopen(built,reopened)
    proof = None
    if verify:
        proof = dict(dxf=dxf,skp=auto_verify.native(built,reopened,data))
        if glb_output is not None:
            proof['skp']['glbBuildingsSha256'] = auto_history.fingerprint(glb_output)
    if reopened.get('costGeometry') or verify or skp_only:
        source.unlink(missing_ok=True)
        checked.unlink(missing_ok=True)
    return reopened,proof


def _copy_assets(source, destination):
    for name in auto_history.ASSETS:
        path = source/name
        if path.is_file():
            shutil.copyfile(path,destination/name)


def _check(history, name, ok, detail):
    history['checks'].append(dict(name=name,ok=ok,detail=detail))


def _cost_metrics(folder, report):
    details = report.get('costGeometry') or {}
    known = ('definitionFaces','definitionEdges','expandedFaces','expandedEdges')
    return dict(**{key:details.get(key) for key in known},
                bytes=(folder/'대지모델.skp').stat().st_size if (folder/'대지모델.skp').is_file() else None,
                placed={key:value['count'] for key,value in (details.get('placed') or {}).items()},
                **report.get('costTimes',{}))


def _trim_cost_evidence(folder):
    for name in ('built.json','reopened.json'):
        file = folder/name
        if not file.is_file():
            continue
        report = json.loads(file.read_bytes())
        for family in report.get('costGeometry',{}).get('placed',{}).values():
            if 'rows' in family:
                rows = family.pop('rows')
                family['placementsSha256'] = auto_history.fingerprint(rows)
                family['reduced'] = sum(row[1] for row in rows)
        auto_history.store(folder,name,report)


def _write_cost_evidence(folder, result):
    warnings = list(result['warnings'])
    if result['mode']=='balanced':
        full = result['metrics']['full']
        saved = result['metrics']['result']
        for key,label,target in (('expandedFaces','배치 전개 면',.15),('bytes','SKP 저장 용량',.10)):
            before,after = full.get(key),saved.get(key)
            if before and after is not None:
                reduction = (before-after)/before
                if reduction < target:
                    warnings.append(f'{label} 감소 {reduction:.1%} · 기획 {target:.0%} 목표 미달')
    auto_history.store(folder,'비용검증.json',{**result,'warnings':warnings})


def _cost_mode(folder, data, spec, exe, template, report):
    """Try the SKP-only cost plan against a freshly verified full model."""
    from . import auto_verify, cost_plan

    mode = spec.get('detailMode','balanced')
    original = _cost_metrics(folder,report)
    planning = dict(tileSize=cost_plan.TILE,
                    checks=dict(siteProtectionMeters=cost_plan.PROTECTED_DISTANCE,coplanarMeters=cost_plan.COPLANAR_M,
                                wholeTileOnly=True,originalEditingBatch=True,supportedBucketsPreserved=True),
                    warnings=['현장 타일별 예상량은 균형 후보의 계획에서 산정합니다.'])
    result = dict(version=1,mode=mode,usedMode='full',status='full',checks=[],warnings=[],
                  metrics=dict(full=original,result=original),planning=planning)
    if mode=='full' or not report.get('costGeometry'):
        if mode!='full':
            result['warnings'].append('상세 SKP 실측 자료가 없어 균형 후보를 만들지 않았습니다.')
        _write_cost_evidence(folder,result)
        if report.get('costGeometry'):
            _trim_cost_evidence(folder)
        return report
    with TemporaryDirectory(dir=folder.parent,prefix='.비용검사_') as temporary:
        stage = Path(temporary)/'candidate'
        stage.mkdir()
        backup = folder.parent/('.비용검사_원본_'+folder.name)
        try:
            plan = cost_plan.plan(data,mode='balanced',closed=bool(report.get('civil')))
            result['planning'] = {key:plan[key] for key in ('summary','tiles','tileSize','distanceBands','checks','warnings') if key in plan}
            source_hash = auto_history.file_hash(folder/'model.json')
            dxf_hash = auto_history.file_hash(folder/'대지지형_3D.dxf')
            _copy_assets(folder,stage)
            shutil.copyfile(folder/'model.json',stage/'model.json')
            auto_history.store(stage,'cost_plan.json',plan)
            proposed,_ = _render(stage,data,spec,exe,template,skp_only=True)
            proposed_cost = _cost_metrics(stage,proposed)
            result['metrics']['candidate'] = proposed_cost
            if report.get('glbBuildings') != proposed.get('glbBuildings'):
                raise _BuildingGLBVerificationError(f'{_GLB_VERIFY_FAILURE} · 상세·균형 모델의 건별 출력 증거가 다릅니다.')
            merged_faces = auto_verify.cost(report,proposed,plan)
            planned_merges = len(plan.get('merges') or ())
            result['surfaceMerge'] = dict(planned=planned_merges,actual=merged_faces)
            _check(result,'SKP 상세·균형 재열기 비교',True,
                   f'보호 좌표·배치·외곽 및 면적 유지 · 보도·도색 병합 계획 {planned_merges}면, 실측 감소 {merged_faces}면')
            if (proposed_cost['expandedFaces'] > original['expandedFaces'] or
                proposed_cost['expandedEdges'] > original['expandedEdges'] or proposed_cost['bytes'] > original['bytes']):
                raise ValueError('균형 후보가 상세 원본의 저장 또는 전개 비용을 초과했습니다.')
            _check(result,'비용 한도',True,'상세 대비 저장 크기와 배치 전개 면·선 증가 없음')
            for path in folder.iterdir():
                if path.is_file() and path.name not in ('source.skp','verify.skp','error.log') and not (stage/path.name).exists():
                    shutil.copyfile(path,stage/path.name)
            if (auto_history.file_hash(stage/'model.json')!=source_hash or
                auto_history.file_hash(stage/'대지지형_3D.dxf')!=dxf_hash):
                raise ValueError('균형 후보가 원본 모델 입력 또는 3D DXF를 변경했습니다.')
            _check(result,'모델 입력·DXF 보존',True,'SHA-256 일치')
            result.update(status='verified',usedMode='balanced')
            result['metrics']['result'] = proposed_cost
            (stage/'cost_plan.json').unlink()
            _trim_cost_evidence(stage)
            _write_cost_evidence(stage,result)
            if backup.exists():
                raise ValueError('비용 검증 원본 보존 위치가 이미 사용 중입니다.')
            folder.replace(backup)
            try:
                stage.replace(folder)
            except OSError:
                backup.replace(folder)
                raise
            try:
                backup.replace(Path(temporary)/'verified_full')
            except OSError:
                print('상세 검증본 정리 보류 · 별도 보존 위치',backup,flush=True)
            return proposed
        except Exception as exc:
            if not folder.is_dir():
                raise RuntimeError(f'균형 결과 출판 실패 · 상세 원본 보존 위치 {backup}') from exc
            result.update(status='fell_back',usedMode='full')
            result['metrics']['result'] = original
            _check(result,'균형 후보 보류',False,str(exc))
            print('균형 후보 보류 · 검증한 상세 SKP 유지',flush=True)
            _write_cost_evidence(folder,result)
            _trim_cost_evidence(folder)
            return report


def _construction(folder, data, spec, exe, template, rules, project, locks, lock_hash):
    from . import auto_rules, auto_verify, corrections

    source_hash = auto_history.fingerprint(data)
    history_warnings = []
    demoted = auto_history.demoted_rules(project,warnings=history_warnings)
    enabled = [rule for rule in rules if rule not in demoted]
    plan = auto_rules.plan(data,locks=locks,enabled_rules=enabled)
    if auto_history.fingerprint(data)!=source_hash:
        raise ValueError('보정 계획 작성 도중 원본 모델 입력이 변경되었습니다.')
    history = dict(version=1,mode='apply' if rules else 'observe',status='observed',requested=rules,applied=[],demoted=demoted,
                   proposals=plan['proposals'],checks=[],sourceHash=source_hash,modelHash=source_hash,sourceRun=folder.name,
                   rollbackAvailable=False,changes=[],warnings=[*history_warnings,*plan.get('warnings',[])],counts=plan.get('counts',{}),
                   manualLockHash=lock_hash,lockCount=len(locks),validation=plan.get('validation',{}))
    if demoted:
        _check(history,'프로젝트 적용 보류',True,'이전 검증에서 거부된 규칙은 제안 전용 유지')
    for warning in history_warnings:
        print('자동 보정 확인 ·',warning,flush=True)
    changes = plan['changes'] if enabled else []
    if not changes:
        report,_ = _render(folder,data,spec,exe,template)
        return data,report,history

    # The unaltered model reaches normal saved/reopened state before a candidate can be installed.
    try:
        report,baseline = _render(folder,data,spec,exe,template,verify=True)
    except Exception as exc:
        history.update(status='failed')
        _check(history,'원본 저장·재열기',False,str(exc))
        auto_history.store(folder,auto_history.HISTORY,history)
        raise
    _check(history,'원본 저장·재열기',True,'SKP 및 DXF에서 원점·단위·태그·수량·형상 대조')
    history['baseline'] = baseline
    with TemporaryDirectory(dir=folder.parent,prefix='.자동검사_') as path:
        stage = Path(path)/'candidate'
        backup = folder.parent/('.자동보정_원본_'+folder.name)
        stage.mkdir()
        try:
            if any(change.get('rule') not in enabled for change in changes):
                raise ValueError('사용자가 허용하지 않은 보정 규칙입니다.')
            candidate = auto_history.apply(data,changes)
            if auto_rules.plan(candidate,locks=locks,enabled_rules=enabled)['changes']:
                raise ValueError('보정 뒤 같은 규칙에 추가 변경이 남아 있어 수렴하지 않았습니다.')
            _check(history,'원본·이웃 보존',True,'고유 도색 집합 유지 · 역패치와 원본 입력 지문 일치')
            _copy_assets(folder,stage)
            auto_history.store(stage,'model.json',candidate)
            result,proof = _render(stage,candidate,spec,exe,template,verify=True)
            auto_verify.compare(baseline,proof,len(changes))
            _check(history,'후보 저장·재열기',True,'고유 도색·재질·지지면과 DXF 원자료 형상 보존')
            if corrections.lock_fingerprint(project)!=lock_hash:
                raise ValueError('후보 검사 중 원본 수동 보정 목록이 변경되었습니다.')
            _check(history,'수동 보정 잠금',True,'미적용 잠금까지 포함한 원본 파일 지문 유지')
            shutil.copyfile(folder/'reopened.png',stage/'자동보정_이전.png')
            reverse_patch = [{key:change[key] for key in ('rule','op','path','before')} for change in changes]
            shown = [{key:value for key,value in change.items() if key!='before'} for change in changes]
            history.update(status='applied',applied=enabled,rollbackAvailable=True,reversePatch=reverse_patch,changes=shown,
                           modelHash=auto_history.fingerprint(candidate),beforeImage='자동보정_이전.png',afterImage='reopened.png')
            history['fileHashes'] = auto_history.evidence(stage)
            auto_history.store(stage,auto_history.HISTORY,history)
            if backup.exists():
                raise FileExistsError('원본 보존 위치가 이미 사용 중입니다.')
            folder.replace(backup)
            try:
                stage.replace(folder)
            except OSError as exc:
                try:
                    backup.replace(folder)
                except OSError:
                    _check(history,'출판 실패',False,'검증된 원본은 별도 보존 폴더에 있습니다.')
                    history.update(status='failed',rollbackAvailable=False,applied=[])
                    auto_history.store(backup,auto_history.HISTORY,history)
                    raise RuntimeError(f'후보 출판 실패 · 검증된 원본 보존 위치 {backup}') from exc
                raise
            try:
                backup.replace(Path(path)/'verified_baseline')
            except OSError:
                print('임시 원본 정리 보류 · 별도 보존 위치',backup,flush=True)
            return candidate,result,history
        except Exception as exc:
            if not folder.is_dir():
                raise
            # Never replace the verified baseline when the optional candidate fails.
            history.update(status='fell_back',applied=[],demoted=sorted(set(demoted+enabled)),rollbackAvailable=False,
                           modelHash=source_hash,changes=[])
            for field in ('reversePatch','fileHashes','beforeImage','afterImage'):
                history.pop(field,None)
            if (stage/'reopened.png').is_file():
                shutil.copyfile(stage/'reopened.png',folder/'자동보정_거부.png')
                history['rejectedImage'] = '자동보정_거부.png'
                history['beforeImage'] = 'reopened.png'
            history['proposals'] = [*history['proposals'],
                                    *[{**{key:value for key,value in change.items() if key not in ('before','path','op')},
                                       'status':'demoted','failure':str(exc)} for change in changes]]
            _check(history,'후보 보정 거부',False,str(exc))
            print('자동 보정 후보 보류 · 검증된 이전 입력으로 생성 결과 유지',flush=True)
            return data,report,history


def _vworld_env():
    # Do not forward unrelated credentials or persist configuration in the run.
    from .. import preferences
    return {'VWORLD_API_KEY': preferences.current()['key'].strip(),
            'VWORLD_DOMAIN': os.environ.get('VWORLD_DOMAIN','').strip() or 'http://localhost'}


def _vworld_detail(data):
    env = _vworld_env()
    held = dict(version=1,status='held',sourceType='vworld',credit='© 브이월드',sha256=None,items=[])
    if not env['VWORLD_API_KEY']:
        return dict(held,reason='브이월드 인증키 설정을 확인하세요.')
    print('주변 건물 상세 · 브이월드 3D 직접 조회 및 위치 대조 중',flush=True)
    try:
        from .vworld_buildings import prepare
        result = prepare(data,env)
        if (result.get('status') not in ('held','applied')
                or not isinstance(result.get('items'),list)
                or bool(result['items']) != (result['status']=='applied')
                or (result['items'] and not result.get('sha256'))
                or env['VWORLD_API_KEY'] in json.dumps(result,ensure_ascii=False,allow_nan=False)):
            return dict(held,reason='브이월드 3D 건물 조회 결과를 검증하지 못했습니다.')
        return dict(result,sourceType='vworld')
    except Exception:
        # Network and viewer exceptions may include a credential-bearing URL.
        return dict(held,reason='브이월드 3D 조회 실패 · 연결, 인증 설정과 3D 환경을 확인하세요.')


def _prepare_building_glb(folder, data, spec, path, cost_fingerprint):
    from .cost_display import bind_building_glb
    from .glb_buildings import prepare

    print('주변 건물 상세(GLB) · 건물 위치와 형상 대조 중',flush=True)
    try:
        glb = prepare(data,Path(path))
    except (OSError,RuntimeError,ValueError):
        glb = dict(version=1,status='held',reason='GLB를 읽거나 원본 건물과 대조할 수 없습니다.',
                   sha256=None,credit=None,items=[])
    data['glbBuildings'] = glb
    spec['buildingGlb'] = dict(sha256=glb.get('sha256'))
    spec['costSettingsFingerprint'] = bind_building_glb(cost_fingerprint,glb.get('sha256'),path)
    auto_history.store(folder,'model.json',data)
    auto_history.store(folder,'input.json',spec)


def _building_glb_result(data, report):
    glb = data.get('glbBuildings')
    if not glb:
        return []
    actual = report.get('glbBuildings') or {}
    count = actual.get('applied',0)
    source = '브이월드 3D 직접 조회 · © 브이월드' if glb.get('sourceType')=='vworld' else 'GLB'
    lines = [f'주변 건물 상세({source}) · 저장·재열기 확인 {count:,}동']
    if glb.get('sourceType') == 'vworld' and glb.get('visibleTiles'):
        lines.append(f"브이월드 화면의 건물 타일 {glb['visibleTiles']:,}개 중 "
                     f"{glb.get('tilesRead',0):,}개 해석 · 지붕과 외벽은 경사에 따른 표시색")
        lines.extend(glb.get('warnings', []))
    if glb.get('status') == 'held':
        lines.append(f'주변 건물 상세 보류 · {glb.get("reason") or "적용 근거 미확인"} · 기존 건물 유지')
    else:
        reasons = Counter(entry.get('reason') or '표현 검증 보류' for entry in actual.get('entries',[]) if not entry['applied'])
        if reasons:
            state = '일부 보류' if count else '보류'
            lines.append(f'주변 건물 상세 {state} · 기존 건물 유지 · '
                         + ' · '.join(f'{reason} {number:,}동' for reason,number in reasons.items()))
        if glb.get('reason'):
            lines.append(f'주변 건물 상세 대조 · {glb["reason"]}')
    held = glb.get('heldCounts') or {}
    labels = {'protected':'보호 대상','addressOverlap':'주소 윤곽 불일치','overlap':'외곽 겹침 부족',
              'ambiguous':'건물 대응 모호','edge':'경계 절단','collision':'이웃과 겹침',
              'height':'높이 차이','mesh':'메시 형상 부족'}
    held_parts = [f'{label} {held[key]:,}동' for key,label in labels.items() if held.get(key)]
    if held_parts:
        lines.append('주변 건물 상세 대조 보류 · '+' · '.join(held_parts))
    return lines


def execute(args, project, boundaries=None, meta=None, parcel_rows=None):
    from . import scene
    scene_mode = scene.mode_for(args)
    base = Path(project).resolve()/'대지모델링'
    rhino_only = getattr(args,'rhino_only',False)
    if not rhino_only:
        exe,template = _application()
    rules = auto_history.requested(getattr(args,'auto_rules',''))
    no_fast_view = getattr(args,'no_fast_view',None)
    glb_path = getattr(args,'building_glb',None)
    direct = getattr(args,'vworld_buildings',False)
    if direct and (glb_path is not None or args.reopen):
        raise ValueError('브이월드 3D 직접 조회는 GLB 선택이나 최근 SKP 열기와 함께 실행할 수 없습니다.')
    if args.reopen:
        if rhino_only:
            runs = sorted(p.parent for p in base.glob('*/Rhino완료.txt') if (p.parent/'대지모델.3dm').is_file())
        else:
            runs = sorted(p.parent for p in base.glob('*/완료.txt') if (p.parent/'대지모델.skp').exists())
        if not runs:
            raise ValueError('이 작업본에서 선택한 형식으로 완료된 4단계 결과가 없습니다.')
        folder = runs[-1]
        spec = json.loads((folder/'input.json').read_bytes())
    else:
        site = unary_union(boundaries)
        if site.is_empty or not site.is_valid or site.area < .01:
            raise ValueError('대지 경계를 확인하세요.')
        center,bounds = extent(site,args.radius,args.margin)
        folder = base/datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        folder.mkdir(parents=True)
        spec = dict(center=center,radius=args.radius,bounds=bounds,org=meta['org'],
                    name=args.pick,flat=args.flat,allowRegional=getattr(args,'regional',False),
                    detailMode=getattr(args,'detail_mode','balanced'),
                    fastView=_fast_view({},no_fast_view),
                    costSettingsFingerprint=None if glb_path else getattr(args,'cost_settings_fingerprint',None),
                    ramps=not getattr(args,'no_ramps',False),
                    selectedPNU=getattr(args,'pnus',None),sites=[g.__geo_interface__ for g in boundaries],
                    off=parse(getattr(args,'off','')))
        if rhino_only:
            from .. import rhino_versions
            spec.update(output=f'rhino{rhino_versions.target()}',detailMode='full',fastView=False,costSettingsFingerprint=None)
        if scene_mode in scene.MODES:
            spec['scene_mode'] = scene_mode
        from ..disclosure import credits
        credits(folder,model=True)
        (folder/'input.json').write_text(json.dumps(spec,ensure_ascii=False),encoding='utf8')
    print('모델 폴더',folder,flush=True)
    fast_view = _fast_view(spec,no_fast_view)
    os.environ.update(_site_env(folder,spec))
    region = f"원형 반경 {spec['radius']}m" if spec.get('radius') else f'주변 여유 {args.margin}m'
    print(region,'중심',spec['center'],flush=True)
    if spec.get('off'):
        print('넣지 않을 대지요소 ·',', '.join(LABELS[k] for k in spec['off']),flush=True)
    if rhino_only and args.reopen:
        from .rhino_export import direct_result
        return direct_result(folder,spec,args)
    result = folder/'대지모델.skp'
    def open_skp(script,path):
        return _launch(exe,folder,script,path)
    if not args.reopen:
        from . import corrections
        lock_hash = corrections.lock_fingerprint(project)
        locks = corrections.read(Path(project))
        sys.path.insert(0,str(HERE))
        from build import build
        from . import actual
        options = {'actual_args':args} if actual.inputs(args) else {}
        data = build(spec,site,parcel_rows,**options)
        if scene_mode in scene.MODES:
            scene.prepare(folder,data,spec,scene_mode,getattr(args,'ortho',None))
        if direct:
            glb = data['glbBuildings'] = _vworld_detail(data)
            spec['buildingGlb'] = dict(sourceType='vworld',sha256=glb.get('sha256'))
            auto_history.store(folder,'model.json',data)
            auto_history.store(folder,'input.json',spec)
        elif glb_path:
            _prepare_building_glb(folder,data,spec,glb_path,getattr(args,'cost_settings_fingerprint',None))
        from . import city_detail
        city_detail.prepare(folder,data,spec,args)
        if rhino_only:
            from .rhino_export import direct_result
            print(f'Rhino {rhino_versions.target()} 전용 · 대지 데이터에서 직접 생성합니다.',flush=True)
            detail = data.get('glbBuildings') or {}
            if detail.get('status')=='held':
                print('상세 건물 보류 · 기본 솔리드 유지 · '+(detail.get('reason') or '정합 근거 부족'),flush=True)
            return direct_result(folder,spec,args,rules=rules)
        try:
            data,report,history = _construction(folder,data,spec,exe,template,rules,project,locks,lock_hash)
        except _BuildingGLBVerificationError:
            glb = data.get('glbBuildings')
            if not glb or not glb.get('items'):
                raise
            glb.update(status='held',reason='SketchUp 상세 저장·재열기 증거가 일치하지 않아 기존 건물로 생성합니다.',items=[])
            auto_history.store(folder,'model.json',data)
            for name in ('built.pass','reopened.pass','error.log','source.skp','verify.skp','대지모델.skp'):
                (folder/name).unlink(missing_ok=True)
            print('주변 건물 상세 보류 · 기존 건물로 저장·재열기 재검증',flush=True)
            data,report,history = _construction(folder,data,spec,exe,template,rules,project,locks,lock_hash)
        report = _cost_mode(folder,data,spec,exe,template,report)
        if direct and not (report.get('glbBuildings') or {}).get('applied'):
            # A fallback to the basic solids cannot predict the cost of a successful query.
            spec['costSettingsFingerprint'] = None
            auto_history.store(folder,'input.json',spec)
        if history.get('status')=='applied':
            history['fileHashes'] = auto_history.evidence(folder)
        lines = [args.pick, data['source'], 'EPSG:5186 모델 원점(m) '+str(data['origin']),
                 'CAD 원점(m) '+str(spec['org']),
                 f"경계 {len(boundaries)}개 · 합집합 {site.area:,.2f}㎡ · {region}",
                 f"지형 {report['triangles']}면 · 원본 표고점 {len(data['spots'])}개 · 등고선 {len(data['contours'])}개",
                 f"건물 {report['solid']}동 솔리드 · 층수 환산 {sum(b['estimated'] for b in data['buildings'])}동 · 경계 절단 {sum(b['clipped'] for b in data['buildings'])}동",
                 f"주소 도형과 대조 필요 {sum(b['review'] for b in data['buildings'])}동 · 제외 {len(data['omitted'])}건",
                 '지적·건물 기준 브이월드. 표고 보간 및 건물 높이는 기획 검토용. 지붕과 입면 실측 자료 없음.',
                 '조감 전용 · 계획고와 절성토 미지원' if args.flat or data['regional'] else '④ 최근 SKP 열기에서 계획고와 개략 절성토 지원',
                 'SketchUp '+report['version']+' 재열기 검증 완료']
        if city_detail.active(data):
            city_detail.write_inventory(folder,data)
            lines.append(city_detail.describe(data))
        if scene.describe(data):
            lines.append(scene.describe(data))
        for line in _building_glb_result(data,report):
            print(line,flush=True)
            lines.append(line)
        if spec.get('selectedPNU'):
            lines.append('선택 필지 · '+spec['selectedPNU'])
        if data['regional']:
            from .regional import NOTICE
            lines.append(NOTICE)
        lines.append('하천망·공원녹지·계획도로 면적(㎡, 중첩 포함) '+str(data.get('mapAreas',{})))
        info=data['detail']
        lines.append(f"브이월드 WFS 정밀도로 {len(info['profiles'])}개 · 지하철 출입구 {len(info['exits'])}개 · 공원 수목 배치안 {len(info['trees'])}개")
        hydro = data.get('hydro')
        if hydro:
            surfaces = hydro['surfaces']
            lines.append(f"별도 수면 {sum(row['surfaceOutput'] for row in surfaces):,}개 · 물가 {sum(row['shoreOutput'] for row in surfaces):,}개 · "
                         f"위성 물 후보 {len(hydro['candidates']):,}개 · 수계 검토 {len(hydro['review']):,}건")
            if 'supports' in data:
                counts = data['supports']['counts']
                lines.append(f"지지면 배정 검토 {counts.get('held',0):,}건 보류 · 도시 진단의 수계와 입체층에서 출처·모델 높이·사유 확인")
        lines.append('수면과 고가 상판, 건물 하부, 수목, 층 구분선은 기획 검토용이며 실측·조위를 확인하지 않았습니다.')
        if not args.flat and not data['regional']:
            qa=json.loads((folder/'grade.json').read_bytes())
            lines.append(f"수직 경계 균형고 EL {qa['level']:.3f}m · 개략 절성토")
            for kind in ('수직옹벽','사면'):
                if kind in qa:
                    cut,fill,area=qa[kind]
                    lines.append(f'계획_{kind}.skp · 절토 {cut:.2f}㎥ · 성토 {fill:.2f}㎥ · 수평면적 {area:.2f}㎡')
            if '옹벽' in qa:
                lines.append(f"옹벽 두께 0.30m 검토용 · 솔리드 {'예' if qa['옹벽']['solid'] else '아니오'} · 경계 최대 높이 {qa['옹벽']['height_max_m']}m")
            edge = qa.get('수직옹벽_경계')
            if edge:
                lines.append('균형고 기준 경계 높이차 길이(m) '+' · '.join(f'{a} {b}' for a,b in edge['bands'])
                             +(f" · 도로 접속 최대 {edge['road_max']}m (접도 {edge['road_length']}m)" if edge.get('road_max') is not None else '')
                             +' · 상세 경계높이차검토.csv')
        grades=info.get('grades',[])
        if grades:
            steep=[g for g in grades if g[1]=='일반' and g[7]<.3]
            lines.append(f"차도 종단경사 {len(grades)}구간 · 평면 잔차 0.3m 미만 일반 차도 최대 {max((g[3] for g in steep),default=0):.2f}% · 도로종단검토.csv")
        st=data.get('streets')
        if st:
            n=st['stats']
            chosen = [LABELS[k] for k in MARK_KEYS if k in data['elements']]
            lines.append('노면표시 선택 · ' + (', '.join(chosen) or '모두 끔'))
            if n.get('underpass_links') or n.get('underpass_entries'):
                lines.append(f"지하차도 경로 {n['underpass_links']}개 · 추정 진입부 {n['underpass_entries']}개 · 지하 연결 {sum('tunnel' in h for h in data.get('underpasses',[]))}개 · 지상 도색 제외 {n['lower_marks']}건. 양쪽을 연결할 근거가 부족한 입구는 단면으로 마감합니다.")
            if chosen:
                lines.append(f"도색 제외 {n['rejected_paint']}건 (짧은 점선 {n['short_dashes']}건 포함) · 노면도색검토.csv")
                lines.append(f"차로 간격 검토 · 중앙선 정렬 {n['lane_fits']}구간 · 차선 단축·생략 {n['lane_trims']}건 · 폭원 추정 차로 수 조정 {n['rule_reduced']}구간 · 차로간격검토.csv")
                lines.append('도색 전 축간격 2.70m는 모델 표현 기준입니다. 보정은 선택한 표시만 출력하며 원본을 변경하지 않습니다.')
            lines.append(f"도로 폭원 규칙 측점 {n['measured']}/{n['stations']}개 · 규칙 보도 {n['rule_walk_m']:,.0f}m · 경계 변경 도로 편입 {n['strips']}곳 · 도로폭원규칙검토.csv")
            lines.append(f"정밀도로지도 노면선 {n['hd_lines']}개 · 횡단보도 원본 도형 {n['crossing_sources']}개 중 {n['hd_marks']}개 생성 · 횡단보도검토.csv · 막대 {n['crosswalk_bars']} · 과속방지턱 {n['bumps']} · 방호시설 {n['guards']} (화살표·문자 표시는 넣지 않음, 횡단보도·시설은 중심 700m 안)")
            counts = f"가로등 {n['lights']}개 · 가로수 {n['trees']}그루"
            lines.append(counts + (' (등록 자료 적용 내역 별도)' if data.get('realSources') else ' (규칙 배치, 중심 700m 안)'))
            lines.append('도로 폭원 규칙으로 만든 보도·차선은 추정입니다. 횡단보도는 원본 외곽에서 재구성하며 자료가 없으면 만들지 않습니다.')
            print(lines[-3],flush=True)
            if 'walk' in data['elements']:
                lines.append(f"보도 면적 · 정밀 원본 {n['walk_survey_area']:,.1f}㎡ · 경계 추정 {n['walk_edge_area']:,.1f}㎡ · 폭원 추정 {n['walk_rule_area']:,.1f}㎡")
                lines.append(f"도로 경계 {n['aligned_edges']}개 구간 · 교통섬 후보 {n['island_candidates']}개 · 보도경계검토.csv · 경계로 추정한 폭과 보행 가능 여부는 현장 확인 필요")
            if st.get('crossing_audit'):
                lines.append(f"지하 전용 건물과 겹친 원본 {sum(bool(ids) for ids in st['underground_hits'])}개 · 지하건물검토.csv")
                lines.append(f"추정 턱낮춤 {n['ramp_ends']}개 끝점 · 횡단접속검토.csv · 차선 정리 대상 정지선 {n.get('stop_approaches',0)}개")
                lines.append(f"보정 기록 {sum('edit' in r for r in st['references'].values())}개 · 횡단보도검토.html에서 확인")
                if any(getattr(args,k,None) for k in ('ortho','photo','ngii_ortho')):
                    from .photo_check import compare
                    try:
                        photo_status=compare(folder,data)
                    except Exception as exc:
                        photo_status='정사영상 대조 보류 · '+type(exc).__name__
                    lines.append(photo_status)
                    print(photo_status,flush=True)
            for warning in data['mapWarnings']:
                print('확인 ·',warning,flush=True)
        if spec.get('off'):
            lines.append('넣지 않은 대지요소 · '+', '.join(LABELS[k] for k in spec['off']))
        lines.extend(actual.describe(data))
        lines.extend(data.get('mapWarnings',[]))
        if data['omitted']:
            lines.extend('제외 '+str(row) for row in data['omitted'])
        lines.append(f"자동 보정 · {history['status']} · 적용 {len(history['changes'])}면 · 자동보정이력.json")
        auto_history.store(folder,auto_history.HISTORY,history)
        (folder/'완료.txt').write_text('\n'.join(lines),encoding='utf-8-sig')
        print('\n'.join(lines[:10]),flush=True)
        _write_city_diagnostic(folder)
    print('SKP 저장 위치',result,flush=True)
    from .rhino_export import alongside
    if not args.reopen:
        if getattr(args, 'rhino', False) and (report.get('civil') or any(v.get('applied') for v in data.get('realSources',{}).values())):
            from .rhino_export import export_model
            export_model(folder/'model.json')
            (folder/'Rhino완료.txt').write_text('3DM · 도로·블록 분리 입체 모델\n'+'\n'.join(actual.describe(data)), encoding='utf-8-sig')
        else:
            alongside(args, result)
    if spec.get('scene_mode') in scene.MODES:
        if args.reopen and any(getattr(args,k,None) for k in ('ortho','photo','ngii_ortho','live_photo')):
            raise ValueError('기존 모델의 표현을 유지합니다. 다른 영상은 표현 방식 사본으로 만드세요.')
        if not args.no_view:
            _open_live(exe,folder,result,spec,fast_view,plain=True)
        return
    if getattr(args,'photo',False) or getattr(args,'ngii_ortho',False):
        from .ortho import receive
        args.ortho = receive(folder,spec,getattr(args,'ngii_ortho',False))
        if not args.ortho:
            args.plain = True
    if getattr(args,'ortho',None):
        from .portable import export_copy
        output = export_copy(folder,args.ortho,open_skp)
        print('영상 내장 완료',output,flush=True)
        if getattr(args,'rhino',False) and not args.reopen and report.get('civil'):
            from .rhino_export import export_model
            export_model(folder/'model.json',output.with_suffix('.3dm'),ortho=args.ortho)
        else:
            alongside(args, output)
        if not args.no_view:
            _open_live(exe,folder,output,spec,fast_view,plain=True,view_only=True)
        return
    if not args.no_view:
        _open_live(exe,folder,result,spec,fast_view,plain=not getattr(args,'live_photo',False) or bool(getattr(args,'plain',False)))


def rollback_auto(folder: Path, *, no_view=False, fast_view=None) -> Path:
    from . import auto_verify, corrections

    old, history, data, spec = auto_history.restore_from(folder)
    project = old.parent.parent
    lock_hash = corrections.lock_fingerprint(project)
    if lock_hash!=history['manualLockHash']:
        raise ValueError('자동 보정 적용 뒤 작업본의 수동 보정 파일이 변경되어 원복을 보류했습니다.')
    exe,template = _application()
    new = old.parent/datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    new.mkdir()
    record = dict(version=1,mode='rollback',status='failed',requested=[],applied=[],demoted=[],changes=[],proposals=[],
                  checks=[],sourceRun=old.name,sourceHash=history['sourceHash'],modelHash=history['sourceHash'],
                  rollbackAvailable=False,manualLockHash=lock_hash)
    try:
        _copy_assets(old,new)
        auto_history.store(new,'model.json',data)
        from . import city_detail
        city_detail.write_inventory(new,data)
        report,proof = _render(new,data,spec,exe,template,verify=True)
        auto_verify.compare(history['baseline'],proof,0)
        report = _cost_mode(new,data,{**spec,'detailMode':spec.get('detailMode','full')},exe,template,report)
        if auto_history.evidence(old)!=history['fileHashes'] or corrections.lock_fingerprint(project)!=lock_hash:
            raise ValueError('원복 검사 중 선택한 결과 또는 수동 보정 원본이 변경되었습니다.')
        _check(record,'원복 저장·재열기',True,'변경 전 입력 지문 및 SKP·DXF 검증과 일치')
        shutil.copyfile(old/'reopened.png',new/'자동보정_이전.png')
        record.update(status='rolled_back',baseline=history['baseline'],fileHashes=auto_history.evidence(new),
                      beforeImage='자동보정_이전.png',afterImage='reopened.png')
        auto_history.store(new,auto_history.HISTORY,record)
        lines = [str(data.get('address') or spec['name']),f'자동 보정 원복 · 기준 결과 {old.name}',
                 f"SketchUp {report['version']} 재열기 및 3D DXF 검증 완료",'자동보정이력.json']
        lines.extend(_building_glb_result(data,report))
        (new/'완료.txt').write_text('\n'.join(lines),encoding='utf-8-sig')
    except Exception as exc:
        record.update(status='failed')
        _check(record,'원복 실패',False,str(exc))
        auto_history.store(new,auto_history.HISTORY,record)
        raise
    _write_city_diagnostic(new)
    if not no_view:
        enabled = _fast_view(spec,None) if fast_view is None else fast_view
        _open_live(exe,new,new/'대지모델.skp',spec,enabled)
    return new

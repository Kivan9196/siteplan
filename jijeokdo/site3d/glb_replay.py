"""Use a completed model for a map preview or a separate detailed building copy."""
import datetime
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import auto_history, run
from .glb_buildings import MAX_BYTES, prepare


_REQUIRED = ('model.json', 'input.json', 'ground.png', '대지모델.skp', 'reopened.pass')


def _load(folder, name, limit):
    try:
        with (folder / name).open('rb') as stream:
            payload = stream.read(limit + 1)
        if len(payload) > limit:
            raise ValueError
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise ValueError(f'선택한 결과의 {name} 형식이나 크기를 확인하세요.') from None
    return data, hashlib.sha256(payload).hexdigest()


def _verify_source(old, expected):
    if any(auto_history.file_hash(old / name) != digest for name, digest in expected.items()):
        raise ValueError('재생성 중 기존 결과의 모델 또는 저장 입력이 변경되었습니다.')


def preview_vworld(folder: Path):
    from .vworld_buildings import preview

    data, _ = _load(Path(folder), 'model.json', MAX_BYTES)
    env = run._vworld_env()
    if not env['VWORLD_API_KEY']:
        raise ValueError('브이월드 인증키 설정을 확인하세요.')
    print('© 브이월드 · 3D 지도 미리보기',flush=True)
    try:
        preview(data,env)
    except ValueError:
        raise
    except Exception:
        raise ValueError('브이월드 지도 연결 및 브라우저 설정을 확인하세요.') from None


def replay(folder: Path, building_glb: Path | None, *, no_view=False, fast_view=None,
           vworld_buildings=False, rhino_only=False) -> Path:
    """Create a sibling. Only the explicit direct mode may query building geometry."""
    if vworld_buildings != (building_glb is None):
        raise ValueError('브이월드 3D 직접 조회와 GLB 중 하나만 선택하세요.')
    old = Path(folder).resolve()
    if rhino_only and not all((old / name).is_file() for name in ('model.json','input.json','ground.png')):
        raise ValueError('모델과 저장 입력, 지형 지도가 있는 결과를 선택하세요.')
    if not rhino_only and not all((old / name).is_file() for name in _REQUIRED):
        raise ValueError('모델, 저장 입력과 이미지, SketchUp 재열기 기록이 있는 완료 결과를 선택하세요.')
    data, model_hash = _load(old, 'model.json', MAX_BYTES)
    spec, input_hash = _load(old, 'input.json', 4 * 1024**2)
    if (not isinstance(data.get('buildings'), list) or not isinstance(spec.get('center'), list)
            or len(spec['center']) != 2 or not isinstance(spec.get('bounds'), list) or len(spec['bounds']) != 4):
        raise ValueError('기존 결과에서 건물 목록 또는 저장된 사업 범위를 확인할 수 없습니다.')

    label = '브이월드 3D' if vworld_buildings else 'GLB'
    glb = run._vworld_detail(data) if vworld_buildings else prepare(data,Path(building_glb))
    if glb.get('status') != 'applied' or not glb.get('items'):
        raise ValueError(glb.get('reason') or f'{label} 대조를 통과한 주변 건물이 없습니다.')
    protected=set(data.get('cityDetail',{}).get('specialIds',[]))
    if protected and protected.intersection(str(o['id']) for o in glb['items']):
        raise ValueError('새 GLB가 기존 옥상·사진·랜드마크와 겹칩니다. 도시 상세를 끈 사본에 GLB를 먼저 적용하세요.')
    data['glbBuildings'] = glb
    spec.update(detailMode='full', buildingGlb=dict(sha256=glb['sha256']))
    if vworld_buildings:
        spec['buildingGlb']['sourceType'] = 'vworld'
    spec.pop('costSettingsFingerprint', None)
    if rhino_only:
        from .. import rhino_versions
        spec.update(output=f'rhino{rhino_versions.target()}',fastView=False)
    else:
        spec.pop('output',None)
        exe, template = run._application()
    source_hashes = {'model.json': model_hash, 'input.json': input_hash}

    with TemporaryDirectory(prefix='.glb_replay_', dir=old.parent) as temporary:
        stage = Path(temporary)
        for name in auto_history.ASSETS:
            if name != 'input.json' and (old / name).is_file():
                shutil.copyfile(old / name, stage / name)
                source_hashes[name] = auto_history.file_hash(stage / name)
        if 'ground.png' not in source_hashes:
            raise ValueError('재생성 중 기존 결과의 저장 이미지가 누락되었습니다.')
        _verify_source(old, source_hashes)
        from . import city_detail
        city_detail.write_inventory(stage,data)
        auto_history.store(stage, 'model.json', data)
        auto_history.store(stage, 'input.json', spec)
        if rhino_only:
            from .rhino_export import export_model, open_result
            result = export_model(stage/'model.json',require_detail=True)
            _verify_source(old,source_hashes)
            (stage/'Rhino완료.txt').write_text(f'3DM · {label} 상세 재생성 · 기준 {old.name}',encoding='utf-8-sig')
            new = old.parent / datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            stage.rename(new)
            print('3DM 최종 저장 위치',new/result.name,flush=True)
            if not no_view:
                open_result(new/result.name)
            return new
        try:
            report, _ = run._render(stage, data, spec, exe, template, verify=False)
        except run._BuildingGLBVerificationError:
            raise ValueError(f'{label} 건물의 SketchUp 저장 및 재열기 증거가 일치하지 않습니다.') from None
        actual = (report.get('glbBuildings') or {}).get('applied', 0)
        lines = run._building_glb_result(data, report)
        if not actual:
            raise ValueError('\n'.join(lines) or f'SketchUp에서 {label} 건물 형상을 검증하지 못했습니다.')
        _verify_source(old, source_hashes)
        record = '브이월드재생성.json' if vworld_buildings else 'GLB재생성.json'
        auto_history.store(stage, record, dict(version=1, sourceRun=old.name,
                           sourceType='vworld' if vworld_buildings else 'glb',
                           sourceHashes=source_hashes, buildingGlbSha256=glb['sha256'],
                           prepared=len(glb['items']), reopened=actual, detailMode='full'))
        summary = [f'저장 결과를 사용한 {label} 상세 재생성 · 기준 결과 {old.name}',
                   f"SketchUp {report['version']} 저장·재열기 및 3D DXF 작성", *lines]
        for line in lines:
            print(line,flush=True)
        (stage / '완료.txt').write_text('\n'.join(summary), encoding='utf-8-sig')
        new = old.parent / datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        stage.rename(new)

    run._write_city_diagnostic(new)
    if not no_view:
        enabled = run._fast_view(spec, None) if fast_view is None else fast_view
        run._open_live(exe, new, new / '대지모델.skp', spec, enabled)
    return new

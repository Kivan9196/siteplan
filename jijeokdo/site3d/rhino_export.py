"""Publish only verified Rhino files. Keep native SKP and any earlier 3DM."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from .. import rhino_versions


def _digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').digest()


def _worker(source, target, options=None):
    version = rhino_versions.target()
    print(f'Rhino {version} · 대지 형상, 레이어, 재질 변환 및 재열기 검사 중…', flush=True)
    from ..preferences import public_env
    env = dict(public_env(), PYTHONIOENCODING='utf-8', SITEPLAN_3DM=str(version))
    module = 'rhino_direct' if source.suffix.lower()=='.json' else 'rhino_writer'
    extra = [json.dumps(options,allow_nan=False)] if options else []
    result = subprocess.run([sys.executable, '-m', 'jijeokdo.site3d.'+module, str(source), str(target), *extra],
                            cwd=Path(__file__).resolve().parents[2], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        if "No module named 'rhino3dm'" in result.stderr:
            raise ValueError('python -m pip install rhino3dm==9.2.0 설치가 필요합니다.')
        lines = result.stderr.strip().splitlines()
        raise ValueError(lines[-1][:240] if lines else f'변환 프로세스 종료 코드 {result.returncode}')
    stats = json.loads(result.stdout)
    if stats.get('format') != version or rhino_versions.archive(target) != version:
        raise ValueError(f'Rhino {version} 저장 형식을 확인하지 못했습니다.')
    return stats


def export(source, output=None):
    source = Path(source).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != '.skp':
        raise ValueError('지적도 및 대지 생성에서 저장한 SKP 파일을 선택하세요.')
    return _publish(source, source.with_suffix('.3dm'), output)


def export_model(source, output=None, *, ortho=None, require_detail=False, level=None, mode='wall'):
    source = Path(source).resolve(strict=True)
    if not source.is_file() or source.name.lower()!='model.json':
        raise ValueError('대지모델링 폴더의 model.json을 선택하세요.')
    if not source.with_name('ground.png').is_file():
        raise ValueError('model.json과 같은 폴더에 지형 지도 ground.png가 필요합니다.')
    if ortho and json.loads(source.read_bytes()).get('scene_mode','legacy') != 'legacy':
        raise ValueError('기존 결과의 대지 표현은 유지됩니다. 다른 영상을 쓰려면 영상 투영으로 다시 생성하세요.')
    name = '대지모델_영상내장.3dm' if ortho else '대지모델.3dm'
    options = None
    if level is not None:
        options = dict(level=level,mode=mode)
        name = '대지모델_계획.3dm'
    return _publish(source,source.with_name(name),output,ortho,require_detail,options)


def _publish(source, default, output, ortho=None, require_detail=False,options=None):
    dest = Path(output).absolute() if output else default
    if not output and dest.exists():
        dest = dest.with_name(dest.stem + datetime.now().strftime('_%Y%m%d_%H%M%S_%f.3dm'))
    if dest.suffix.lower() != '.3dm' or dest.exists():
        raise ValueError('기존 파일을 덮어쓰지 않습니다. 새 .3dm 파일명을 지정하세요.')
    inputs = [source]
    if source.suffix.lower()=='.json':
        inputs.append(source.with_name('ground.png'))
    if ortho:
        inputs.append(source.with_name('input.json'))
    before = [_digest(p) for p in inputs]
    with TemporaryDirectory(prefix='.siteplan_rhino_', dir=dest.parent) as temp:
        staged = Path(temp) / 'site.3dm'
        if ortho:
            from .portable import prepare
            prepare(source.parent,ortho,staged.parent)
        stats = _worker(source, staged, options) if options else _worker(source, staged)
        if options:
            grade = stats['grade']
            print(f"계획고 EL {grade['level']:.3f}m · 절토 {grade['cut']:,.2f}㎥ · 성토 {grade['fill']:,.2f}㎥",flush=True)
        if not stats.get('objects') or not staged.stat().st_size or before != [_digest(p) for p in inputs]:
            raise ValueError('원본이 변경되었거나 변환된 개체가 없습니다.')
        if require_detail and not stats.get('detailObjects'):
            raise ValueError('Rhino 상세 건물 적용을 확인하지 못했습니다.')
        if stats.get('detailObjects'):
            print(f"주변 건물 상세 {stats['detailObjects']}동 · 원본 돌출체는 별도 레이어에 유지",flush=True)
        if stats.get('heldDetails'):
            print(f"상세 메시 보류 · 기본 솔리드 유지 {stats['heldDetails']}동", flush=True)
        # Windows rename fails atomically if a competing export created dest.
        if os.name == 'nt':
            staged.rename(dest)
        else:
            os.link(staged, dest)
    print(f"Rhino {stats.get('format','')} · mm · 돌출체 {stats.get('Extrusion',0):,}개 · 메시 {stats.get('Mesh',0):,}개 · "
          f"블록 배치 {stats.get('instances',0):,}개 · 레이어 {stats['layers']}개", flush=True)
    if not require_detail and not dest.parent.name.startswith(('.rhino_auto_', '.rhino_restore_')):
        print('3DM 저장 위치', dest, flush=True)
    return dest


def open_result(path):
    from ..preferences import public_env
    selected = rhino_versions.resolve()
    if not selected:
        print('3DM 저장 완료 · 지원하는 Rhino 설치본을 찾지 못해 자동 열기를 건너뜁니다.',flush=True)
        return
    version = rhino_versions.archive(path)
    if version > selected['version']:
        print(f"3DM 저장 완료 · Rhino {version} 파일이라 {selected['label']}에서 열 수 없습니다.",flush=True)
        return
    exe = selected['path']
    args, env = [exe,str(path)], public_env()
    if path.name=='대지모델.3dm' and path.with_name('model.json').exists():
        from .rhino_session import launch_settings
        args, env = launch_settings(exe,path)
    try:
        subprocess.Popen(args,env=env,stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except OSError:
        print(f"3DM 저장 완료 · {selected['label']}에서 파일을 열어 주세요.",flush=True)


def direct_result(folder, spec, args, *, rules=()):
    """Always preserve a verified base file before optional imagery work."""
    path = folder/'대지모델.3dm'
    if not args.reopen:
        from .rhino_auto import generate
        path = generate(folder,folder.parent.parent,rules)
    # A new scene resolves imagery before 3DM generation. Reopening a scene
    # must not fetch another image or overwrite the baked ground material.
    legacy = spec.get('scene_mode','legacy') == 'legacy'
    ortho = getattr(args,'ortho',None) if legacy else None
    if legacy and (getattr(args,'photo',False) or getattr(args,'ngii_ortho',False)):
        from .ortho import receive
        ortho = receive(folder,spec,getattr(args,'ngii_ortho',False),output='3DM')
    if ortho:
        path = export_model(folder/'model.json',ortho=ortho)
    if not getattr(args,'no_view',False):
        if args.reopen and not ortho:
            from .rhino_session import _matches
            if not _matches(path):
                from .rhino_session import open_panel
                return open_panel(folder/'model.json')
        open_result(path)
    return path


def alongside(args, source):
    if getattr(args, 'rhino', False):
        try:
            return export(source)
        except (ValueError, OSError, RuntimeError) as exc:
            raise ValueError(f'SKP는 저장되었습니다. Rhino 변환 실패 · {exc}') from None

"""Find prior measurements only for a comparable set of generation inputs."""

import hashlib
import json
from pathlib import Path

from .elements import parse


DETAIL_MODES = {'balanced': '균형', 'full': '전체 상세'}
MEASUREMENTS = '비용검증.json'


def _hash(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def bind_building_glb(fingerprint, sha256, path):
    if not fingerprint or not sha256:
        return None
    name = Path(path).name
    return hashlib.sha256(f'{fingerprint}:glb:{sha256}:{name}'.encode()).hexdigest()


def settings_fingerprint(args, source, project, *, include_glb=True):
    """Bind a preview to the saved work file, local corrections, and generation choices."""
    if source is None:
        return None
    project = Path(project)
    try:
        fingerprints = {'work': _hash(source)}
        for name in ('도로보정.json', '수계확정.geojson'):
            try:
                fingerprints[name] = _hash(project / name)
            except FileNotFoundError:
                fingerprints[name] = None
    except OSError:
        return None
    radius = getattr(args, 'radius', None)
    from .. import sketchup_versions
    try:
        program = sketchup_versions.resolve()
    except ValueError:
        return None
    signature = {
        'sketchup': (program or {}).get('release'),
        'files': fingerprints,
        'extent': ['radius', radius] if radius else ['margin', getattr(args, 'margin', 80)],
        'mode': getattr(args, 'detail_mode', 'balanced'),
        'off': parse(getattr(args, 'off', '')),
        'rules': sorted({value.strip() for value in (getattr(args, 'auto_rules', '') or '').split(',') if value.strip()}),
        'toggles': {key: bool(getattr(args, key, False)) for key in ('flat', 'regional', 'no_ramps', 'photo', 'ngii_ortho')},
    }
    if getattr(args,'city_assets',None):
        # An OBJ, wall photograph or measured bridge file can change in place.
        return None
    if getattr(args,'city_detail',False):
        signature['cityDetail']=True
    scene_mode = getattr(args, 'scene_mode', 'legacy')
    if scene_mode in ('geometry','projection'):
        signature['scene'] = scene_mode
        if getattr(args, 'ortho', None):
            from .scene import local_files
            try:
                signature['ortho'] = [_hash(path) for path in local_files(args.ortho)]
            except (OSError, ValueError):
                return None
    from . import actual
    if actual.inputs(args):
        try:
            signature['actual'] = actual.signature(args)
        except (OSError, ValueError):
            return None
    if getattr(args,'vworld_buildings',False):
        signature['buildingSource'] = 'vworld'
    fingerprint = hashlib.sha256(json.dumps(signature, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    glb = getattr(args,'building_glb',None)
    if include_glb and glb:
        from .glb_buildings import source_fingerprint

        try:
            return bind_building_glb(fingerprint,source_fingerprint(glb),glb)
        except (OSError,ValueError):
            return None
    return fingerprint


def recent_cost(project, fingerprint, mode):
    if not fingerprint:
        return None
    parent = (Path(project) / '대지모델링').resolve()
    for marker in sorted(parent.glob('*/완료.txt'), reverse=True):
        folder = marker.parent
        if folder.resolve().parent != parent:
            continue
        try:
            history_path = folder / '자동보정이력.json'
            if history_path.is_file():
                history = json.loads(history_path.read_bytes())
                if (not isinstance(history, dict) or history.get('mode') == 'rollback' or
                        history.get('status') in ('rolled_back', 'failed')):
                    continue
            spec = json.loads((folder / 'input.json').read_bytes())
            if not isinstance(spec, dict) or spec.get('costSettingsFingerprint') != fingerprint:
                continue
            evidence = json.loads((folder / MEASUREMENTS).read_bytes())
            if not isinstance(evidence, dict) or evidence.get('mode') != mode:
                continue
            if evidence.get('status') not in ('verified', 'fell_back', 'full'):
                continue
            measured = evidence.get('metrics', {}).get('result', {})
            if not isinstance(measured, dict) or type(measured.get('bytes')) is not int or measured['bytes'] <= 0:
                continue
            model = folder / '대지모델.skp'
            if model.stat().st_size != measured['bytes']:
                continue
            if measured.get('sha256') and _hash(model) != measured['sha256']:
                continue
        except (OSError, ValueError, AttributeError):
            continue
        return folder.name, evidence
    return None


def preview(project, fingerprint, mode):
    previous = recent_cost(project, fingerprint, mode)
    label = DETAIL_MODES[mode]
    if not previous:
        return f'생성 전 부담 · {label} · 같은 저장 작업본·설정으로 검증한 직전 자료가 없어 예상 수치를 표시할 수 없습니다.'
    run, evidence = previous
    result = evidence['metrics']['result']
    values = [f'SKP {result["bytes"]:,} B']
    for key, title in (('expandedFaces', '전개 면'), ('expandedEdges', '전개 선')):
        if type(result.get(key)) is int and result[key] >= 0:
            values.append(f'{title} {result[key]:,}개')
    used = DETAIL_MODES.get(evidence.get('usedMode'))
    alternate = f' · 실제 저장 {used}' if used and used != label else ''
    return f'생성 전 부담 · {label}{alternate} · 완료 {run}의 같은 설정 실측 참고 · ' + ' · '.join(values)

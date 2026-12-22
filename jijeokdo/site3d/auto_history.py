"""Rule-local edits and reverse patches for one disposable generation result."""
from collections import defaultdict
import copy
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

HISTORY = '자동보정이력.json'
RULE = 'duplicate_derived_paint'
ASSETS = ('input.json','ground.png','land.png','광역지형_출처.txt')
OUTPUTS = ('model.json','대지모델.skp','대지지형_3D.dxf','built.json','reopened.json','reopened.png')
PAINT = ('mark_rule','mark_hd')
COLORS = ('yellow','white','blue')


def fingerprint(value):
    text = json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def file_hash(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file,'sha256').hexdigest()


def store(folder, name, value):
    with NamedTemporaryFile(mode='w',dir=folder,encoding='utf-8',delete=False) as file:
        temporary = Path(file.name)
        json.dump(value,file,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    try:
        temporary.replace(folder/name)
    finally:
        temporary.unlink(missing_ok=True)


def requested(raw):
    values = [value.strip() for value in (raw or '').split(',') if value.strip()]
    if any(value!=RULE for value in values):
        raise ValueError('지원하지 않는 자동 보정 규칙입니다.')
    return list(dict.fromkeys(values))


def demoted_rules(project, *, warnings=None):
    demoted = set()
    for path in (Path(project)/'대지모델링').glob('*/'+HISTORY):
        try:
            row = json.loads(path.read_bytes())
            if not isinstance(row,dict) or not isinstance(row.get('demoted',[]),list):
                raise ValueError('이력 형식 불일치')
            if row.get('version')==1 and row.get('status')=='fell_back':
                demoted.update(rule for rule in row.get('demoted',[]) if rule==RULE)
        except (OSError,ValueError):
            demoted.add(RULE)
            if warnings is not None:
                warnings.append(f'{path.parent.name} 자동보정이력을 읽을 수 없어 프로젝트 규칙을 제안 전용으로 유지합니다.')
    return sorted(demoted)


def _location(change):
    path = change.get('path',[])
    if (change.get('rule')!=RULE or change.get('op')!='remove' or len(path)!=4 or path[0]!='streets'
        or path[1] not in PAINT or path[2] not in COLORS or type(path[3]) is not int or path[3]<0):
        raise ValueError('허용하지 않은 자동 보정 대상입니다.')
    return tuple(path[1:])


def _group(changes):
    buckets = defaultdict(dict)
    for change in changes:
        role,color,index = _location(change)
        contents = buckets[role,color]
        if index in contents:
            raise ValueError('중복된 역패치 항목입니다.')
        value = change['before']
        if change.get('sourceFingerprint') not in (None,fingerprint(value)):
            raise ValueError('보정 기록의 입력 면 지문이 다릅니다.')
        contents[index] = value
    return buckets


def _triangle(face):
    if not isinstance(face,list) or len(face)!=3 or any(not isinstance(p,list) or len(p)!=3 for p in face):
        raise ValueError('삼각 도색 면만 보정할 수 있습니다.')
    turns = [tuple(map(tuple,face[i:]+face[:i])) for i in range(3)]
    return min(turns)


def _mesh(data, role, color):
    street = data['streets']
    if role=='mark_hd' and any(row['role']==role and row.get('color')==color for row in street.get('supported_outputs',[])):
        raise ValueError('입체 지지면이 섞인 노면표시는 보정할 수 없습니다.')
    result = street[role][color]
    if not isinstance(result,list) or len(result)>20_000:
        raise ValueError('단일 SketchUp 도색 묶음만 보정할 수 있습니다.')
    return result


def apply(data, changes):
    if not changes:
        return data
    result = copy.deepcopy(data)
    for (role,color), items in _group(changes).items():
        original = _mesh(data,role,color)
        patched = _mesh(result,role,color)
        for index,value in sorted(items.items(),reverse=True):
            if index>=len(original) or original[index]!=value:
                raise ValueError('보정 대상의 원본 지문이 달라졌습니다.')
            patched.pop(index)
        retained = {_triangle(face) for face in patched}
        if any(_triangle(face) not in retained for face in items.values()):
            raise ValueError('중복과 함께 고유 도색 면이 없어졌습니다.')
    if fingerprint(reverse(result,changes))!=fingerprint(data):
        raise ValueError('역패치 결과와 원본 입력이 일치하지 않습니다.')
    return result


def reverse(data, changes):
    restored = copy.deepcopy(data)
    for (role,color), items in _group(changes).items():
        mesh = _mesh(restored,role,color)
        for index,face in sorted(items.items()):
            if index>len(mesh):
                raise ValueError('역패치의 면 위치가 입력 범위를 벗어났습니다.')
            mesh.insert(index,face)
        if len(mesh)>20_000:
            raise ValueError('원본의 묶음 범위를 초과하는 역패치입니다.')
    return restored


def evidence(folder):
    return {name:file_hash(folder/name) for name in (*ASSETS,*OUTPUTS) if (folder/name).is_file()}


def restore_from(folder):
    folder = Path(folder).resolve(strict=True)
    if folder.parent.name!='대지모델링' or not (folder/'완료.txt').is_file():
        raise ValueError('완료된 ④ 대지모델링 결과를 선택하세요.')
    history = json.loads((folder/HISTORY).read_bytes())
    if (history.get('version')!=1 or history.get('status')!='applied' or not history.get('rollbackAvailable')
            or not history.get('reversePatch')):
        raise ValueError('적용과 검증을 끝낸 자동 보정 기록이 없습니다.')
    if 'manualLockHash' not in history:
        raise ValueError('자동 보정 적용 당시의 수동 보정 잠금 지문이 없어 원복할 수 없습니다.')
    expected = history['fileHashes']
    if any(name not in expected for name in (*OUTPUTS,'input.json','ground.png')) or evidence(folder)!=expected:
        raise ValueError('완료 후 결과 또는 원복에 필요한 파일이 변경되었습니다.')
    current = json.loads((folder/'model.json').read_bytes())
    if fingerprint(current)!=history['modelHash']:
        raise ValueError('보정 후 입력 지문이 달라졌습니다.')
    if any(change.get('rule') not in history['applied'] for change in history['reversePatch']):
        raise ValueError('승인 기록과 일치하지 않는 역패치입니다.')
    source = reverse(current,history['reversePatch'])
    if fingerprint(source)!=history['sourceHash'] or fingerprint(apply(source,history['reversePatch']))!=history['modelHash']:
        raise ValueError('역패치로 만든 원본 입력의 지문이 일치하지 않습니다.')
    spec = json.loads((folder/'input.json').read_bytes())
    return folder,history,source,spec

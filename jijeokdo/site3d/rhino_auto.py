"""One-run corrections on generated Rhino files, with independent read-back and reversal."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .. import rhino_versions
from . import auto_history as ah, auto_rules, corrections, rhino_export

HISTORY = 'Rhino자동보정.json'
MARKER = 'Rhino완료.txt'
MODEL = '대지모델.3dm'
_REQUIRED = ('input.json', 'ground.png', 'model.json')
_PAINT = {'yellow': 'E3B23C', 'blue': '3C6FB4', 'white': 'F1F1EC'}


def demoted_rules(project):
    """A failed verification locks the rule to observation in this project."""
    if ah.RULE in ah.demoted_rules(project):
        return [ah.RULE]
    for path in (Path(project)/'대지모델링').glob('*/'+HISTORY):
        try:
            row = json.loads(path.read_bytes())
            if (not isinstance(row,dict) or row.get('version') != 1
                    or row.get('status') == 'fell_back' or not isinstance(row.get('demoted'),list)):
                return [ah.RULE]
        except (ValueError,OSError):
            return [ah.RULE]
    return []


def _triangle(a,b,c):
    return min((a,b,c),(b,c,a),(c,a,b))


def _expected_paint(data):
    """Project each m polygon into Rhino's upward-facing mm triangle fan."""
    from .bodies import surface_batches
    expected = Counter()
    street = data.get('streets',{})
    for role in ah.PAINT:
        for color in street.get(role,{}):
            rgb = _PAINT[color]
            polys = (p for _,batch in surface_batches(data,role,color) for p in batch)
            for poly in polys:
                for b,c in zip(poly[1:],poly[2:]):
                    a = poly[0]
                    if (b[0]-a[0])*(c[1]-a[1]) < (b[1]-a[1])*(c[0]-a[0]):
                        b,c = c,b
                    tri = _triangle(*(tuple(v*1000. for v in p[:3]) for p in (a,b,c)))
                    if len(set(tri))==3:
                        expected[role,rgb,tri] += 1
    return expected


def _proof(path,data,source=None):
    """Check native objects, paint locations, per-role colours and repeated instances.

    Generated Rhino UUIDs are not stable across independent writes. Bind instances
    to definition names and component slots instead, retaining placement matrices.
    """
    import rhino3dm as rh

    doc = rh.File3dm.Read(str(path))
    rhino_versions.check(doc, rhino_versions.target())
    if source is not None:
        for key,name in [('modelSHA256','model.json'),('groundSHA256','ground.png')]:
            if doc.Strings.GetValue('siteplan',key)!=ah.file_hash(source/name):
                raise ValueError('Rhino 문서와 대지 데이터 지문이 다릅니다.')
    origin = json.loads(doc.Strings.GetValue('siteplan','origin5186_m'))
    if origin!=data['origin']:
        raise ValueError('Rhino 대지 원점이 변경되었습니다.')
    layers = [(layer.Name,layer.IsVisible,layer.Color) for layer in doc.Layers]
    materials = [(mat.Name,mat.DiffuseColor) for mat in doc.Materials]
    components = {ident:(block.Name,i) for block in doc.InstanceDefinitions
                  for i,ident in enumerate(block.GetObjectIds())}
    protected = hashlib.sha256()
    paint = Counter()
    for obj in doc.Objects:
        a,g = obj.Attributes,obj.Geometry
        layer = layers[a.LayerIndex][0]
        if not g.IsValid or not 0<=a.MaterialIndex<len(materials):
            raise ValueError('Rhino 개체 또는 재질 확인 실패')
        meta = (layer,a.Name,a.GetUserString('siteplan.id'),a.ObjectColor,a.MaterialIndex,
                components.get(a.ObjectId),type(g).__name__)
        if layer!='23_노면표시':
            protected.update(ah.fingerprint(meta).encode())
        if layer=='23_노면표시':
            if not isinstance(g,rh.Mesh):
                raise ValueError('Rhino 노면표시 메시 확인 실패')
            color = bytes(materials[a.MaterialIndex][1][:3]).hex().upper()
            vertices = [tuple(v) for v in g.Vertices.ToPoint3dArray()]
            # Only the upper surface corresponds to the source colour triangles.
            # A duplicate correction can also change the number of closed pieces.
            solid = a.GetUserString('siteplan.body')
            role = a.GetUserString('siteplan.role') if solid else a.Name
            upper = int(a.GetUserString('siteplan.upperFaces')) if solid else len(g.Faces)
            if solid and (not g.IsSolid or upper<=0 or len(g.Faces)<=upper*2):
                raise ValueError('Rhino 노면표시 입체 확인 실패')
            for i in range(upper):
                face = g.Faces[i]
                if face.C!=face.D:
                    raise ValueError('Rhino 노면표시 삼각면 확인 실패')
                tri = _triangle(vertices[face.A],vertices[face.B],vertices[face.C])
                paint[role,color,tri] += 1
        elif isinstance(g,rh.InstanceReferenceGeometry):
            block = doc.InstanceDefinitions.FindId(g.ParentIdefId)
            if not block:
                raise ValueError('Rhino 시설물 블록 정의가 없습니다.')
            protected.update(ah.fingerprint([block.Name,g.Xform.ToDoubleArray(True)]).encode())
        else:
            protected.update(g.Encode()['data'].encode())
    if _expected_paint(data)!=paint:
        raise ValueError('저장한 Rhino 노면표시와 입력의 좌표·방향·색상 또는 수량이 다릅니다.')
    if data.get('scene_mode') == 'projection':
        # Ground marks are baked exactly once. Their source duplicates can
        # still be removed and restored without changing a single pixel.
        # Check the remaining solid marks above, then count source changes.
        if doc.Strings.GetValue('siteplan','sceneMode') != 'projection':
            raise ValueError('Rhino 투영 지형 표현 방식이 변경되었습니다.')
        paint = _expected_paint({**data,'scene_mode':'legacy'})
    return dict(objects=protected.hexdigest(),layers=ah.fingerprint(layers),
                materials=ah.fingerprint(materials),origin=origin,
                grade=doc.Strings.GetValue('siteplan','grade'),
                textures={f.Filename:hashlib.sha256(bytes(f.ToByteArray())).hexdigest() for f in doc.EmbeddedFiles},
                paint=ah.fingerprint(sorted(paint)),paintFaces=sum(paint.values()))


def _compare(before,after,count):
    if before['paintFaces']-after['paintFaces']!=count:
        raise ValueError('Rhino 노면표시 면 감소 수가 허용된 보정 수와 다릅니다.')
    if {**before,'paintFaces':after['paintFaces']}!=after:
        raise ValueError('Rhino 고유 도색·재질·레이어·계획고 또는 보호 객체가 달라졌습니다.')


def _inputs(folder):
    paths = {name:folder/name for name in (*ah.ASSETS,'model.json')}
    if not all(paths[name].is_file() for name in _REQUIRED):
        raise ValueError('대지 모델, 저장 입력 및 지형 지도를 확인하세요.')
    return {name:ah.file_hash(path) for name,path in paths.items() if path.is_file()}


def _assets(folder,target):
    for name in ah.ASSETS:
        if (folder/name).is_file():
            shutil.copyfile(folder/name,target/name)


def _staged_output(stage):
    """Update only the independently staged copy, never the previous run."""
    settings = json.loads((stage/'input.json').read_bytes())
    expected = f'rhino{rhino_versions.target()}'
    if settings.get('output') != expected:
        settings['output'] = expected
        ah.store(stage, 'input.json', settings)


def _finish(folder,history):
    from . import city_detail
    city_detail.write_inventory(folder,json.loads((folder/'model.json').read_bytes()))
    history['rhinoVersion'] = version = rhino_versions.archive(folder/MODEL)
    history['fileHashes'] = {**_inputs(folder), MODEL:ah.file_hash(folder/MODEL)}
    ah.store(folder,HISTORY,history)
    counts = history['counts']
    line = (f"Rhino 자동 보정 · 제안 {counts['proposed']}면 · 보류 {counts['held']}면 · "
            f"적용 {counts['applied']}면")
    if history['status']=='rolled_back':
        line = 'Rhino 자동 보정 원복 · '+history['sourceRun']
    (folder/MARKER).write_text(f'Rhino {version} · mm · 직접 생성 및 재열기 검사 완료\n{MODEL}\n'
                               f'{line}\n{HISTORY} {ah.file_hash(folder/HISTORY)}\n',encoding='utf-8-sig')
    print(line,flush=True)


def _check(history,title,ok,detail):
    history['checks'].append(dict(name=title,ok=ok,detail=detail))


def _candidate(stage,folder,data,history,locks,enabled,changes):
    if any(change['rule'] not in enabled for change in changes):
        raise ValueError('선택하지 않은 자동 보정 규칙입니다.')
    candidate = ah.apply(data,changes)
    if auto_rules.plan(candidate,locks=locks,enabled_rules=enabled)['changes']:
        raise ValueError('중복 도색 보정 후 동일 규칙이 다시 적용됩니다.')
    _assets(folder,stage)
    ah.store(stage,'model.json',candidate)
    path = rhino_export.export_model(stage/'model.json',output=stage/MODEL,**history['grade'])
    proof = _proof(path,candidate,stage)
    _compare(history['baseline'],proof,len(changes))
    return candidate,proof


def generate(folder,project,rules,*,level=None,mode='wall'):
    """Write only into a fresh run. Apply exactly the rules explicitly allowed this time."""
    folder,project = Path(folder).resolve(),Path(project).resolve()
    if any((folder/name).exists() for name in (MODEL,HISTORY,MARKER,'완료.txt')):
        raise ValueError('완료된 대지 결과는 변경하지 않습니다. 새 폴더에서 생성하세요.')
    rules = ah.requested(rules if isinstance(rules,str) else ','.join(rules or []))
    inputs = _inputs(folder)
    data = json.loads((folder/'model.json').read_bytes())
    lock_hash = corrections.lock_fingerprint(project)
    locks = corrections.read(project)
    source_hash = ah.fingerprint(data)
    demoted = demoted_rules(project)
    enabled = [rule for rule in rules if rule not in demoted]
    plan = auto_rules.plan(data,locks=locks,enabled_rules=enabled)
    if ah.fingerprint(data)!=source_hash:
        raise ValueError('자동 보정 계획 작성 중 원본 입력이 변경되었습니다.')
    changes = plan['changes'] if enabled else []
    counts = dict(plan['counts'],applied=0,proposed=plan['counts']['eligible'])
    history = dict(version=1,mode='apply' if rules else 'observe',status='observed',
                   requested=rules,applied=[],demoted=demoted,proposals=plan['proposals'],changes=[],
                   rollbackAvailable=False,sourceRun=folder.name,sourceHash=source_hash,modelHash=source_hash,
                   manualLockHash=lock_hash,lockCount=len(locks),warnings=plan['warnings'],checks=[],
                   validation=plan['validation'],counts=counts,grade=dict(level=level,mode=mode))
    if demoted:
        history['warnings'].append('이전 검사 결과에 따라 이 작업본의 중복 도색은 제안만 합니다.')
    for warning in history['warnings']:
        print('Rhino 자동 보정 · '+warning,flush=True)

    with TemporaryDirectory(prefix='.rhino_auto_',dir=folder.parent) as tmp:
        stage = Path(tmp)
        baseline = rhino_export.export_model(folder/'model.json',output=stage/'원본.3dm',**history['grade'])
        _check(history,'원본 저장·재열기',True,'Rhino 문서 검증 완료')
        if changes:
            try:
                history['baseline'] = _proof(baseline,data,folder)
                candidate,proof = _candidate(stage,folder,data,history,locks,enabled,changes)
                if corrections.lock_fingerprint(project)!=lock_hash:
                    raise ValueError('후보 검사 중 수동 보정 잠금이 변경되었습니다.')
                history.update(status='applied',applied=enabled,rollbackAvailable=True,
                               modelHash=ah.fingerprint(candidate),result=proof,
                               reversePatch=[{k:c[k] for k in ('rule','op','path','before')} for c in changes],
                               changes=[{k:v for k,v in c.items() if k!='before'} for c in changes])
                counts.update(applied=len(changes),proposed=0)
                _check(history,'후보 저장·재열기',True,'고유 도색 XYZ·색상·수량과 계획고·보호 형상, 잠금 일치')
            except Exception as exc:
                history.update(status='fell_back',demoted=sorted(set(demoted+enabled)))
                history['proposals'].extend({**{k:v for k,v in c.items() if k!='before'},
                                             'status':'demoted','failure':str(exc)} for c in changes)
                _check(history,'보정 후보 보류',False,str(exc))
                print(f'Rhino 자동 보정 보류 · {exc} · 검증한 기본 결과를 유지합니다.',flush=True)

        if _inputs(folder)!=inputs or any((folder/name).exists() for name in (MODEL,HISTORY,MARKER)):
            raise ValueError('생성 중 원본 또는 결과 파일이 변경되었습니다.')
        if history['status']=='applied':
            if corrections.lock_fingerprint(project)!=lock_hash:
                raise ValueError('결과 저장 직전에 수동 보정 잠금이 변경되었습니다.')
            (stage/MODEL).rename(folder/MODEL)
            (stage/'model.json').replace(folder/'model.json')
        else:
            baseline.rename(folder/MODEL)
        _finish(folder,history)
    print('3DM 저장 위치',folder/MODEL,flush=True)
    return folder/MODEL


def _restore(folder):
    if folder.parent.name!='대지모델링' or not (folder/MARKER).is_file() or not (folder/HISTORY).is_file():
        raise ValueError('완료된 Rhino 대지 모델에 원복 가능한 이력이 없습니다.')
    digest = ah.file_hash(folder/HISTORY)
    if f'{HISTORY} {digest}' not in (folder/MARKER).read_text('utf-8-sig').splitlines():
        raise ValueError('생성 후 Rhino 자동 보정 이력이 변경되었습니다.')
    history = json.loads((folder/HISTORY).read_bytes())
    if (history.get('version')!=1 or history.get('status')!='applied' or not history.get('rollbackAvailable')
            or history.get('applied')!=[ah.RULE] or history.get('requested')!=[ah.RULE]
            or not history.get('reversePatch') or 'manualLockHash' not in history):
        raise ValueError('검증한 Rhino 자동 보정 이력이 없습니다.')
    if (not (folder/MODEL).is_file()
            or {**_inputs(folder),MODEL:ah.file_hash(folder/MODEL)}!=history['fileHashes']):
        raise ValueError('자동 보정 후 Rhino 모델 또는 입력 파일이 변경되었습니다.')
    if corrections.lock_fingerprint(folder.parent.parent)!=history['manualLockHash']:
        raise ValueError('자동 보정 후 수동 보정 파일이 변경되었습니다.')
    return history


def rollback(folder):
    """Rebuild pre-correction input in a sibling, retaining the requested grade."""
    folder = Path(folder).resolve()
    history = _restore(folder)
    current = json.loads((folder/'model.json').read_bytes())
    patch = history['reversePatch']
    if ah.fingerprint(current)!=history['modelHash']:
        raise ValueError('보정 후 모델 지문이 일치하지 않습니다.')
    restored = ah.reverse(current,patch)
    if (ah.fingerprint(restored)!=history['sourceHash']
            or ah.fingerprint(ah.apply(restored,patch))!=history['modelHash']):
        raise ValueError('Rhino 역패치 원본 지문이 일치하지 않습니다.')
    with TemporaryDirectory(prefix='.rhino_restore_',dir=folder.parent) as tmp:
        stage = Path(tmp)
        _assets(folder,stage)
        _staged_output(stage)
        ah.store(stage,'model.json',restored)
        grade = history['grade']
        result = rhino_export.export_model(stage/'model.json',output=stage/MODEL,
                                           level=grade['level'],mode=grade['mode'])
        proof = _proof(result,restored,stage)
        _compare(history['baseline'],proof,0)
        if _restore(folder)!=history:
            raise ValueError('원복 검증 도중 출발 결과가 변경되었습니다.')
        new = folder.parent/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        record = dict(version=1,mode='rollback',status='rolled_back',sourceRun=folder.name,
                      requested=[],applied=[],demoted=[],proposals=[],changes=[],warnings=[],checks=[],
                      sourceHash=history['sourceHash'],modelHash=history['sourceHash'],
                      baseline=proof,grade=grade,rollbackAvailable=False,
                      manualLockHash=history['manualLockHash'],lockCount=history['lockCount'],
                      counts=dict(eligible=0,proposed=0,held=0,applied=0,restored=len(patch)))
        _check(record,'원복 저장·재열기',True,'원본 입력과 Rhino 고유 도색·수량 및 보호 형상 일치')
        _finish(stage,record)
        stage.rename(new)
    print('3DM 원복 저장 위치',new/MODEL,flush=True)
    return new

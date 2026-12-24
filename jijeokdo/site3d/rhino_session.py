"""Local commands for the modeless Rhino planning window."""
from contextlib import redirect_stdout
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from . import auto_history as history
from . import rhino_export
from .. import rhino_versions

MODEL = '대지모델.3dm'
LOG = 'Rhino자동보정.json'


def launch_settings(exe,path):
    script = Path(__file__).with_name('rhino_panel.py').resolve()
    from ..preferences import public_env
    env = dict(public_env(), SITEPLAN_R8_ROOT=str(script.parents[2]), SITEPLAN_R8_FILE=str(path.resolve()),
               SITEPLAN_R8_PY=sys.executable, PYTHONIOENCODING='utf-8')
    # Rhino parses the raw Windows command line. Only the macro after '='
    # may be quoted. Passing the entire switch through list2cmdline drops it.
    return f'"{exe}" /runscript="_-RunPythonScript ({script})" "{path.resolve()}"', env


def _hashes(folder):
    return {name:history.file_hash(folder/name) for name in ('model.json','ground.png')}


def _matching_doc(path):
    import rhino3dm as rh
    doc = rh.File3dm.Read(str(path)) if path.is_file() else None
    if not doc or doc.Settings.ModelUnitSystem!=rh.UnitSystem.Millimeters:
        return None
    hashes = _hashes(path.parent)
    if (doc.Strings.GetValue('siteplan','modelSHA256')==hashes['model.json'] and
            doc.Strings.GetValue('siteplan','groundSHA256')==hashes['ground.png']):
        return doc
    return None


def _matches(path):
    doc = _matching_doc(path)
    return doc is not None and doc.ArchiveVersion == rhino_versions.target()*10


def _project(folder):
    return folder.parent.parent if folder.parent.name=='대지모델링' else folder


def _copy(folder, level=None, mode='wall', correct=False):
    from . import rhino_auto
    project = _project(folder)
    base = project/'대지모델링'
    base.mkdir(exist_ok=True)
    assets = [folder/name for name in ('model.json',*history.ASSETS) if (folder/name).is_file()]
    before = [history.file_hash(p) for p in assets]
    with TemporaryDirectory(prefix='.rhino_plan_',dir=base) as tmp:
        # Keep unpublished runs away from the latest-result lookup.
        stage = Path(tmp)/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        stage.mkdir()
        for source in assets:
            shutil.copyfile(source,stage/source.name)
        if not (stage/'input.json').is_file():
            if correct:
                raise ValueError('자동 보정에는 기존 input.json이 필요합니다.')
            data = json.loads((stage/'model.json').read_bytes())
            history.store(stage,'input.json',dict(center=data['origin'][:2],radius=data.get('radius'),
                                                  scene_mode=data.get('scene_mode','legacy'),
                                                  bounds=None,output=f'rhino{rhino_versions.target()}',recovered=True))
        if [history.file_hash(stage/p.name) for p in assets]!=before:
            raise ValueError('대지 입력을 복사하는 중 자료가 변경되었습니다.')
        rhino_auto._staged_output(stage)
        rhino_auto.generate(stage,project,[history.RULE] if correct else [],level=level,mode=mode)
        if [history.file_hash(p) for p in assets]!=before:
            raise ValueError('계획안 저장 중 입력 자료가 변경되었습니다.')
        dest = base/stage.name
        stage.rename(dest)
    return dest/MODEL


def open_panel(source):
    source = Path(source).resolve(strict=True)
    if source.name.lower()!='model.json' or not source.with_name('ground.png').is_file():
        raise ValueError('대지 결과 폴더 안의 model.json과 ground.png가 필요합니다.')
    path = source.with_name(MODEL)
    doc = _matching_doc(path)
    version = rhino_versions.target()
    if doc is None or doc.ArchiveVersion != version*10:
        grade = json.loads(doc.Strings.GetValue('siteplan','grade') or '{}') if doc is not None else {}
        path = _copy(source.parent, grade.get('level'), grade.get('mode','wall'))
        print(f'기존 자료로 작성한 Rhino {version} 대지 사본 · 수동 편집은 원본에 유지',path,flush=True)
    rhino_export.open_result(path)
    return path


def _record(folder):
    path = folder/LOG
    if not path.exists():
        return dict(status='unknown',counts={},rollbackAvailable=False)
    entry = json.loads(path.read_bytes())
    return {k:entry.get(k) for k in ('status','counts','rollbackAvailable','demoted')}


def _grade(data,level,mode):
    from .rhino_grade import plan
    result = plan(data,None if level=='balance' else level,mode)
    return result,{k:v for k,v in result.items() if k!='geometry'}


def process(folder,request,work):
    folder = folder.resolve()
    hashes = _hashes(folder)
    if request.get('model')!=hashes['model.json'] or request.get('ground')!=hashes['ground.png']:
        raise ValueError('현재 Rhino 문서와 저장된 대지 입력이 다릅니다. 기존 결과에서 다시 여세요.')
    action = request['action']
    mode, level = request.get('mode','wall'),request.get('level')
    if action=='restore':
        from .rhino_auto import rollback
        target = rollback(folder)/MODEL
        return dict(path=str(target),history=_record(target.parent))
    data = json.loads((folder/'model.json').read_bytes())
    if action=='info':
        info = dict(history=_record(folder),address=data.get('address',''))
        try:
            _,info['grade'] = _grade(data,None,'wall')
        except ValueError as exc:
            info['reason'] = str(exc)
        if info['history']['status']=='unknown':
            from . import auto_rules, corrections
            info['history']['counts'] = auto_rules.plan(data,locks=corrections.read(_project(folder)))['counts']
        return info
    if action=='preview':
        from .rhino_direct import Site
        from .rhino_grade import draw
        result,summary = _grade(data,level,mode)
        writer = Site()
        previous = Path.cwd()
        try:
            os.chdir(work)
            draw(writer,data,result,folder/'ground.png',outside=bool(request.get('outside',True)))
            writer.finish(work/'plan.3dm','mm | EPSG:5186 local axes')
        finally:
            os.chdir(previous)
        if hashes!=_hashes(folder):
            raise ValueError('계획안 계산 중 대지 입력이 변경되었습니다.')
        return dict(grade=summary)
    if action in ('save','correct'):
        if action=='save' and level is None:
            raise ValueError('먼저 계획고를 적용하세요.')
        if level is not None:
            _grade(data,level,mode)
        target = _copy(folder,level,mode,action=='correct')
        return dict(path=str(target),history=_record(target.parent))
    raise ValueError('지원되지 않는 대지 계획 명령입니다.')


def main():
    from .. import preferences
    preferences.start()
    work = Path(os.environ['SITEPLAN_R8_JOB']).resolve(strict=True)
    folder = Path(os.environ['SITEPLAN_R8_FILE']).resolve(strict=True).parent
    try:
        # Keep an open panel bound to its original file and host even if
        # settings in the main application change between two preview jobs.
        os.environ['SITEPLAN_3DM'] = str(rhino_versions.archive(folder/MODEL))
        if os.environ.get('SITEPLAN_R8_HOST'):
            os.environ['SITEPLAN_RHINO'] = os.environ['SITEPLAN_R8_HOST']
        request = json.loads((work/'request.json').read_bytes())
        with open(os.devnull,'w') as stream,redirect_stdout(stream):
            response = process(folder,request,work)
    except Exception as exc:
        response = dict(error=str(exc)[:350] or type(exc).__name__)
    (work/'response.json').write_text(json.dumps(response,allow_nan=False),encoding='ascii')


if __name__=='__main__':
    main()

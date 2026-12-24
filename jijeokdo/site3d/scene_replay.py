"""Build a verified sibling from an existing design snapshot, without provider queries."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from . import auto_history as history, run, scene

INPUTS = ('model.json','input.json','land.png','ground.png','광역지형_출처.txt')


def _hashes(folder):
    return {p:history.file_hash(folder/p) for p in INPUTS if (folder/p).is_file()}


def replay(args):
    mode = scene.mode_for(args)
    if mode not in scene.MODES:
        raise ValueError('표현 방식을 선택하세요.')
    old = Path(args.folder).resolve(strict=True)
    if old.is_file() and old.name == 'model.json':
        old = old.parent
    if not all((old/p).is_file() for p in INPUTS[:2]):
        raise ValueError('model.json과 input.json이 있는 모델 결과 폴더를 선택하세요.')
    hashes = _hashes(old)
    try:
        data = json.loads((old/'model.json').read_bytes())
        spec = json.loads((old/'input.json').read_bytes())
        if (not isinstance(data,dict) or not isinstance(spec,dict) or
                any(k not in data for k in ('origin','nodes','triangles','site','buildings','grading')) or
                len(spec.get('bounds',())) != 4 or spec.get('center') != data['origin'][:2] or
                data.get('radius') != spec.get('radius')):
            raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise ValueError('저장된 모델 형식과 대지 범위를 확인하세요.') from None

    skp = not getattr(args,'rhino_only',False)
    rhino = not skp or getattr(args,'rhino',False)
    spec.pop('costSettingsFingerprint',None)
    spec.update(detailMode=getattr(args,'detail_mode','balanced') if skp else 'full',
                fastView=skp and run._fast_view(spec,getattr(args,'no_fast_view',None)))
    if skp:
        spec.pop('output',None)
        exe, template = run._application()
    else:
        from .. import rhino_versions
        spec['output'] = f'rhino{rhino_versions.target()}'

    with TemporaryDirectory(dir=old.parent,prefix='.scene_') as tmp:
        stage = Path(tmp)/'검사'
        stage.mkdir()
        for key in ('land.png','광역지형_출처.txt'):
            if key in hashes:
                shutil.copyfile(old/key, stage/key)
                if history.file_hash(stage/key)!=hashes[key]:
                    raise ValueError('저장 자료 복사 중 원본이 변경되었습니다.')
        info = scene.prepare(stage,data,spec,mode,getattr(args,'ortho',None))
        from . import city_detail
        city_detail.prepare(stage,data,spec,args)
        from ..disclosure import credits
        from .actual import provenance
        credits(stage,model=True)
        provenance(stage,data)
        lines = ['저장된 모델 자료로 재생성 · 원본 파일의 수동 편집은 포함하지 않음',scene.describe(data)]
        if city_detail.active(data):
            lines.append(city_detail.describe(data))
        outputs = {}
        if skp:
            report,_ = run._render(stage,data,spec,exe,template)
            report = run._cost_mode(stage,data,spec,exe,template,report)
            if report.get('scene_mode') != mode or report.get('solid')!=len(data['buildings']):
                raise ValueError('SketchUp 재열기 결과에서 건물 수나 표현 방식이 일치하지 않습니다.')
            (stage/'대지모델.skb').unlink(missing_ok=True)
            outputs['skp'] = (stage/'대지모델.skp').stat().st_size
            lines.append(f"SketchUp 저장·재열기 확인 · 건물 {report['solid']:,}동")
        if rhino:
            from .rhino_export import export_model
            path = export_model(stage/'model.json')
            outputs['3dm'] = path.stat().st_size
            lines.append('3DM 저장·재열기 확인')
        lines.extend(f'{key.upper()} {value/1e6:.2f} MB' for key,value in outputs.items())
        for flag,filename in ((skp,'완료.txt'),(rhino,'Rhino완료.txt')):
            if flag:
                (stage/filename).write_text('\n'.join(lines),encoding='utf-8-sig')
        history.store(stage,'표현사본.json',{'version':1, 'sourceHashes':hashes,
                          'scene':info, 'bytes':outputs, 'buildings':len(data['buildings']),
                          'terrainTriangles':len(data['triangles'])})
        if _hashes(old)!=hashes:
            raise ValueError('실행 중 원본 결과가 변경되어 사본을 저장하지 않았습니다.')
        target = old.parent/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        stage.rename(target)

    print('\n'.join(lines[2:]),flush=True)
    if skp:
        run._write_city_diagnostic(target)
    if not getattr(args,'no_view',False):
        if skp:
            run._open_live(exe,target,target/'대지모델.skp',spec,spec['fastView'],plain=True)
        else:
            from .rhino_export import open_result
            open_result(target/'대지모델.3dm')
    return target

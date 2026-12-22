"""Direct Rhino re-open checks for fixed field samples, without SketchUp."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import time

from .auto_history import file_hash, store
from .field_sketchup import _assets, _json, _local, _locked, _sample, SAMPLE, STAMP
from .rhino_export import export_model
from .. import rhino_versions

RESULT='Rhino검사.json'


def inspect_file(path, model, hashes):
    import rhino3dm as rh
    doc=rh.File3dm.Read(str(path))
    rhino_versions.check(doc, rhino_versions.target())
    if (doc.Strings.GetValue('siteplan','modelSHA256')!=hashes['model.json'] or
            doc.Strings.GetValue('siteplan','groundSHA256')!=hashes['ground.png']):
        raise ValueError('모델 입력 지문 불일치')
    if json.loads(doc.Strings.GetValue('siteplan','origin5186_m'))!=model['origin']:
        raise ValueError('대지 원점 불일치')
    expected=[(str(b['id']),b['base']*1000,b['height']*1000) for b in model['buildings']]
    measured=[]
    meshes=0
    for obj in doc.Objects:
        g=obj.Geometry
        if not g.IsValid:
            raise ValueError('무효 형상')
        if isinstance(g,rh.Extrusion):
            if not g.IsSolid:
                raise ValueError('닫히지 않은 건물')
            if doc.Layers[obj.Attributes.LayerIndex].Name in ('05_주변건물','05_대지내 기존건물','30_건물원본_솔리드'):
                box=g.GetBoundingBox(True)
                measured.append((obj.Attributes.GetUserString('siteplan.id'),box.Min.Z,box.Max.Z-box.Min.Z))
        if isinstance(g,rh.Mesh):
            if not g.IsSolid:
                raise ValueError('닫히지 않은 메시')
            meshes+=1
    if len(expected)!=len(measured) or not meshes or any(a!=b or abs(x-y)>.001 or abs(m-n)>.001
            for (a,x,m),(b,y,n) in zip(sorted(expected),sorted(measured))):
        raise ValueError('건물 수 또는 지형 메시 불일치')
    return dict(solid=len(measured), meshes=meshes, fileBytes=path.stat().st_size, fileSha256=file_hash(path))


def verify_sample(root, ident):
    root=Path(root).resolve(strict=True)
    if not SAMPLE.fullmatch(ident):
        raise ValueError('전국표본 ID를 확인하세요.')
    with _locked(root,'Rhino'):
        path=_local(root/RESULT)
        ledger=_json(path) if path.is_file() else dict(version=1,results={})
        if ledger.get('version')!=1 or not isinstance(ledger.get('results'),dict):
            raise ValueError('기존 Rhino 검사 기록 확인 필요')
        folder,row=_sample(root,ident)
        hashes=_assets(folder,row)
        model=_json(folder/'model.json')
        old=ledger['results'].get(ident,{})
        group=_local(root/'3DM검사'/ident)
        version=rhino_versions.target()
        if (old.get('status')=='verified' and old.get('rhinoVersion',8)==version
                and old.get('inputHashes')==hashes and STAMP.fullmatch(old.get('stamp',''))):
            existing=_local(group/old['stamp']/'대지모델.3dm')
            if existing.is_file() and file_hash(existing)==old.get('fileSha256'):
                metrics=inspect_file(existing,model,hashes)
                if all(old.get(k)==v for k,v in metrics.items()):
                    return old,True
        stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        dest=group/stamp/'대지모델.3dm'
        dest.parent.mkdir(parents=True)
        record=dict(stamp=stamp,inputHashes=hashes,modelSha256=hashes['model.json'],rhinoVersion=version)
        started=time.monotonic()
        try:
            export_model(folder/'model.json',dest)
            metrics=inspect_file(dest,model,hashes)
            if _sample(root,ident)!=(folder,row) or _assets(folder,row)!=hashes:
                raise ValueError('표본 입력 변경')
            record.update(metrics,status='verified',path=dest.relative_to(root).as_posix(),
                          reason='rhino3dm 재열기 · 원점·mm·건물 수·입체 폐합 일치')
        except Exception as exc:
            record.update(status='failed',reason='3DM 저장 또는 재열기 실패 · '+type(exc).__name__)
            raise
        finally:
            record['seconds']=round(time.monotonic()-started,3)
            ledger['results'][ident]=record
            store(root,RESULT,ledger)
        return record,False


if __name__=='__main__':
    p=argparse.ArgumentParser(description='전국 표본의 3DM 직접 생성과 재열기 검사')
    p.add_argument('--input',required=True,type=Path)
    p.add_argument('--sample',required=True)
    a=p.parse_args()
    r,saved=verify_sample(a.input,a.sample)
    print(a.sample,'기존 검사 재확인' if saved else '새 검사 완료',r['solid'],r['meshes'])

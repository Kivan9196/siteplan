"""Carry explicitly protected design geometry into a separate native review copy."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from . import auto_history as history, run


def _rhino(old,new,target):
    import rhino3dm as rh
    from .. import rhino_versions
    a,b=(rh.File3dm.Read(str(f)) for f in (old,new))
    if not a or not b or a.Settings.ModelUnitSystem!=b.Settings.ModelUnitSystem:
        raise ValueError('Rhino 단위나 원본을 확인하세요.')
    origin=lambda d:json.loads(d.Strings.GetValue('siteplan','origin5186_m') or 'null')
    if not origin(a) or origin(a)!=origin(b):
        raise ValueError('두 3DM의 모델 원점이 일치하지 않습니다.')
    layers={layer.Index:layer.Name for layer in a.Layers}
    ids=set()
    accepted=[]
    for obj in a.Objects:
        attr=obj.Attributes
        name=layers.get(attr.LayerIndex,'')
        if not (name.startswith('보호_') or (attr.Name or '').startswith('보호_') or attr.GetUserString('siteplan.protect')=='1'):
            continue
        if not isinstance(obj.Geometry,(rh.Extrusion,rh.Mesh,rh.Brep,rh.Curve,rh.Point,rh.Surface,rh.SubD)):
            raise ValueError('보호 레이어에 블록·주석 등 미지원 객체가 있습니다. 별도 사본에서 일반 형상으로 변환하세요.')
        fid=attr.GetUserString('siteplan.id')
        if fid:
            ids.add(fid)
        accepted.append((obj,name))
    if not accepted:
        raise ValueError('보호_ 로 시작하는 레이어나 객체를 찾지 못했습니다.')
    for obj in b.Objects:
        if obj.Attributes.GetUserString('siteplan.id') in ids:
            obj.Attributes.Visible=False
    created={}
    signatures=[]
    for obj,name in accepted:
        if name not in created:
            layer=rh.Layer()
            layer.Name=name if name.startswith('보호_') else '보호_'+name
            layer.IsVisible=True
            layer.Color=a.Layers.FindIndex(obj.Attributes.LayerIndex).Color
            created[name]=len(b.Layers)
            b.Layers.Add(layer)
        attrs=obj.Attributes.Duplicate()
        attrs.LayerIndex=created[name]
        attrs.RemoveFromAllGroups()
        attrs.MaterialIndex=-1
        attrs.MaterialSource=rh.ObjectMaterialSource.MaterialFromLayer
        attrs.LinetypeIndex=-1
        attrs.SetUserString('siteplan.protect','1')
        attrs.Visible=True
        if not b.Objects.Add(obj.Geometry,attrs).int:
            raise ValueError('보호 객체 추가 실패')
        signatures.append(obj.Geometry.Encode()['data'])
    version=rhino_versions.target()
    if not b.Write(str(target),version):
        raise ValueError('보호본 저장 실패')
    check=rh.File3dm.Read(str(target))
    rhino_versions.check(check,version)
    saved=[obj.Geometry.Encode()['data'] for obj in check.Objects if obj.Attributes.GetUserString('siteplan.protect')=='1']
    if sorted(saved)!=sorted(signatures):
        raise ValueError('보호 형상 재열기 대조 실패')
    return len(saved)


def _skp(old,new,target):
    work=target.parent
    shutil.copyfile(old,work/'기존.skp')
    shutil.copyfile(new,work/'교체.skp')
    for mode,file in [('기존','추출.json'),('교체','보호.json')]:
        proc=run._launch(run._application()[0],work,'protect.rb',work/(mode+'.skp'),extra_env={'SITEPLAN_DESIGN':mode})
        try:
            for i in range(240):
                if (work/file).exists() or proc.poll() is not None:
                    break
                time.sleep(1)
            report=json.loads((work/file).read_bytes()) if (work/file).exists() else {}
            if not report.get('count'):
                raise ValueError(report.get('error','SketchUp 보호본 검사를 완료하지 못했습니다.'))
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)
    if not target.is_file():
        raise ValueError('보호본 저장 실패')
    return report['count']


def carry(path,folder):
    path=Path(path)
    ext=path.suffix.lower()
    if ext not in ('.3dm','.skp'):
        raise ValueError('3DM 또는 SKP 설계 사본을 선택하세요.')
    source=folder/('대지모델'+ext)
    final=folder/('설계보호본'+ext)
    if final.exists():
        raise ValueError('이미 설계보호본이 있습니다.')
    before=[history.file_hash(f) for f in (path,source)]
    with TemporaryDirectory(dir=folder) as tmp:
        out=Path(tmp)/final.name
        n=(_rhino if ext=='.3dm' else _skp)(path,source,out)
        if before!=[history.file_hash(f) for f in (path,source)]:
            raise ValueError('병합 중 원본이 변경되었습니다.')
        out.rename(final)
    history.store(folder,'설계보호_'+ext[1:]+'.json',dict(count=n,source=before,saved=history.file_hash(final)))
    return final

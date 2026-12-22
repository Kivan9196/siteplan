"""Fresh queries run in their own interpreter because site_data binds one extent."""
import json
import sys
from pathlib import Path
from shapely import segmentize, union_all
from shapely.geometry import shape
from .auto_history import store
from .terrain_index import Tin


def buildings(data,site):
    import build
    from site_data import query, configure, CENTER
    configure()
    x,y=CENTER
    rows=list(query('LT_C_BLDGINFO'))
    addresses=list(query('LT_C_SPBD'))
    if not rows:
        raise ValueError('건물 응답 없음 · 기존 건물을 유지합니다.')
    def local(u,v):
        xy=[u-x,v-y]
        z=tin.sample(xy)
        if z is None:
            # The local numeric rim is rounded to 0.01 mm. Only snap to this rim.
            i=tin.tree.nearest(build.Point(xy))
            poly=tin.tree.geometries[i]
            if poly.distance(build.Point(xy))>.0001:
                raise ValueError('지형 공백')
            z=tin.height(xy,i)
        return [*xy,round(z,4)]
    tin=Tin(data)
    result=dict(buildings=[],omitted=[],warnings=[])
    step=2 if build.RADIUS<400 else 12
    def ring(line):
        return [local(u,v) for u,v in segmentize(line,step).coords]
    build.append_buildings(result,rows,addresses,site,ring,result['warnings'],skip_void=True)
    if not result['buildings']:
        raise ValueError('사용할 수 있는 건물 없음')
    return result


def main(src,stage,mode):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    spec=json.loads((stage/'input.json').read_bytes())
    site=union_all([shape(g) for g in spec['sites']])
    if mode=='buildings':
        old=json.loads((src/'model.json').read_bytes())
        result=buildings(old,site)
        store(stage,'model.json',result)
    else:
        import build
        build.build(spec,site)


if __name__=='__main__':
    try:
        from .. import preferences
        preferences.start()
        main(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3])
    except Exception as exc:
        # Never pass provider URLs or keys into a UI/log.
        error=preferences.safe_message(exc)
        if len(error)>190 or any(c in error for c in (':','?','/','\\','=')):
            error='자료 조회 또는 형상 검사 실패'
        store(Path(sys.argv[2]),'오류.json',dict(reason=type(exc).__name__+' · '+error))
        sys.exit(1)

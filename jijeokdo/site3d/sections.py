"""Exact station ranges from saved TIN faces, road masks and building solids."""
import math
import shapely as sh
from .terrain_index import Tin
from . import rhino_grade as grade
from .auto_history import store


def axes(data):
    x,y,r,t=sh.MultiPoint([p[:2] for p in data['nodes']]).bounds
    return [('A',[(x,0),(r,0)]),('B',[(0,y),(0,t)])]


def _parts(obj):
    if obj.geom_type=='LineString':
        if obj.length>1e-6:
            yield obj
    elif hasattr(obj,'geoms'):
        for sub in obj.geoms:
            yield from _parts(sub)


def site_shape(data):
    result=sh.Polygon()
    for ring in data['site']:
        result=result.symmetric_difference(sh.make_valid(sh.Polygon([p[:2] for p in ring])))
    return result


def polygon(loops):
    return sh.make_valid(sh.force_2d(sh.Polygon(loops[0],loops[1:])))


def _slice(start,end,a,b):
    i,j=max(start,a[0]),min(end,b[0])
    if j-i>1e-6:
        return [[x,a[1]+(b[1]-a[1])*(x-a[0])/(b[0]-a[0])] for x in (i,j)]


def _color(out,p,q,el):
    if (p[1]-el)*(q[1]-el)<0:
        x=p[0]+(q[0]-p[0])*(el-p[1])/(q[1]-p[1])
        _color(out,p,[x,el],el)
        _color(out,[x,el],q,el)
        return
    if abs(p[1]-el)+abs(q[1]-el)>1e-7:
        out['cut' if p[1]+q[1]>2*el else 'fill'].append([p,q,[q[0],el],[p[0],el]])


def section(data,tin,name,ends,level=None):
    line=sh.LineString(ends)
    if len(ends)!=2 or not math.isfinite(line.length) or line.length<.1:
        raise ValueError('단면의 서로 다른 두 점을 지정하세요.')
    def intervals(poly):
        for seg in _parts(line.intersection(poly)):
            a,b=sorted(line.project(sh.Point(p)) for p in (seg.coords[0],seg.coords[-1]))
            if b-a>1e-6:
                yield [a,b]
    z0=data['origin'][2]
    out=dict(name=name,ends=ends,length=line.length,level=level,terrain=[],road=[],building=[],water=[],
             plan=[],wall=[],cut=[],fill=[],site=list(intervals(site_shape(data))))
    segments={}
    for idx in tin.tree.query(line,predicate='intersects'):
        for a,b in intervals(tin.tree.geometries[idx]):
            key=(round(a,6),round(b,6))
            if key not in segments:
                segments[key]=[[x,tin.height(line.interpolate(x).coords[0],idx)+z0] for x in (a,b)]
    out['terrain']=[segments[k] for k in sorted(segments)]
    for row in data.get('hydro',{}).get('surfaces',[]):
        if row.get('heightEl') is not None and row.get('loops') and row.get('surfaceOutput',True):
            for a,b in intervals(polygon(row['loops'])):
                out['water'].append([[a,row['heightEl']],[b,row['heightEl']]])
    if not (out['terrain'] or out['water']):
        raise ValueError('단면이 지형과 만나지 않습니다.')
    for row in data.get('buildings',[]):
        for a,b in intervals(polygon(row['loops'])):
            base=row['base']+z0
            high=base+row['height']
            out['building'].append(dict(id=row.get('id'),estimated=bool(row.get('estimated')),target=bool(row.get('target')),
                                         xy=[[a,base],[b,base],[b,high],[a,high]]))
    for rings in data.get('roadFootprint',[]):
        for a,b in intervals(polygon(rings)):
            for p,q in out['terrain']:
                part=_slice(a,b,p,q)
                if part:
                    out['road'].append(part)
    if level is not None:
        for a,b in out['site']:
            out['plan'].append([[a,level],[b,level]])
            for x in (a,b):
                point=line.interpolate(x)
                if point.distance(site_shape(data).boundary)>1.e-5:
                    continue
                z=tin.sample(point.coords[0])
                if z is not None:
                    out['wall'].append([[x,z+z0],[x,level]])
            for p,q in out['terrain']:
                piece=_slice(a,b,p,q)
                if piece:
                    _color(out,*piece,level)
    return out


def export(data,dest,level=None,extra=(),defaults=True):
    from .section_draw import dxf,pdf
    if level is not None:
        level=grade.plan(data,level)['level']
    paths=axes(data) if defaults else []
    paths.extend((f'C{i}',ends) for i,ends in enumerate(extra,1))
    if not paths:
        raise ValueError('중심 단면 또는 두 점을 선택하세요.')
    tin=Tin(data)
    rows=[section(data,tin,name,ends,level) for name,ends in paths]
    store(dest,'단면.json',dict(origin=data['origin'],sections=rows))
    dxf(rows,dest/'대지단면.dxf')
    pdf(rows,dest/'대지단면.pdf',data)
    return dest

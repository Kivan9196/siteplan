"""Parcel picker and circular CAD workbook. The same features feed SketchUp."""
from pathlib import Path
import math
import re
from datetime import datetime

import ezdxf
from shapely import get_parts, normalize, prepare
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from . import core, draw, vworld
from .site3d.extent import extent, footprint, windows


def nearby(x, y, reach):
    if not (math.isfinite(x) and math.isfinite(y) and 0<reach<=600):
        raise ValueError('필지 조회 범위를 확인하세요.')
    grouped = {}
    for props,g in vworld.fetch('parcel',(x-reach,y-reach,x+reach,y+reach)):
        pnu = props.get('PNU') or ''
        if re.fullmatch('[0-9]{19}',pnu):
            grouped.setdefault(pnu,(props,[]))[1].append(g)
    if not grouped:
        raise ValueError('해당 위치에 선택 가능한 필지가 없습니다. 지번주소를 확인하세요.')
    return {key:(p,unary_union(parts)) for key,(p,parts) in grouped.items()}


def selection(lots, keys, radius):
    if not keys or not set(keys)<=lots.keys():
        raise ValueError('선택 필지를 다시 조회하세요.')
    site = unary_union([lots[k][1] for k in sorted(set(keys))])
    pieces = list(get_parts(site))
    if not pieces or any(g.geom_type!='Polygon' or g.interiors or g.area<10 for g in pieces):
        raise ValueError('내부 구멍 또는 10㎡ 미만 독립 경계가 있습니다. 필지를 조정하거나 CAD 경계를 사용하세요.')
    center,bounds = extent(site,radius,0)
    return site,center,bounds


def address_map(address,reach):
    location = vworld.geocode(address)
    if not location:
        raise ValueError('주소를 찾지 못했습니다. 시·군·구와 지번까지 입력하세요.')
    x,y,label = location
    lots = nearby(x,y,reach)
    hits = [key for key,(_,g) in lots.items() if g.contains(Point(x,y))]
    # No nearest-parcel fallback. Let the user choose on a shared edge or roadway.
    selected = hits if len(hits)==1 and not (lots[hits[0]][0]['JIBUN'] or '').strip().endswith('도') else []
    return location, lots, selected


def parcels_in(area):
    tiles = list(windows(area))
    prepare(area)
    seen = set()
    for i,bounds in enumerate(tiles,1):
        print(f'지적도 구역 {i}/{len(tiles)}',flush=True)
        for props,g in vworld.fetch('parcel',bounds):
            pnu = props.get('PNU') or ''
            if not area.intersects(g):
                continue
            token = (pnu,normalize(g).wkb)
            if token in seen:
                continue
            seen.add(token)
            yield pnu,dict(pnu=pnu,jibun=props['JIBUN'],addr=props['addr']),g


def workbook(cfg,folder,site,center,bounds,radius,keys):
    area = footprint(center,bounds,radius)
    rows = list(parcels_in(area))
    selected = unary_union([g for pnu,_,g in rows if pnu in keys])
    if selected.symmetric_difference(site).area>.001:
        raise ValueError('조회한 지적도와 선택한 대지 경계가 다릅니다. 필지를 다시 확인하세요.')
    org = [math.floor(v/10)*10 for v in bounds[:2]]
    lots,roads = [],[]
    for _,p,g in rows:
        for poly in get_parts(g if area.covers(g) else area.intersection(g)):
            if poly.geom_type!='Polygon' or poly.area<.0001:
                continue
            local = core.to_cad(poly,org)
            lots.append(({'JIBUN':p['jibun']},local))
            if (p['jibun'] or '').strip().endswith('도'):
                roads.append(local)
    doc = draw.new_doc(cfg)
    ms = doc.modelspace()
    data = dict(parcels=lots,paved_u=unary_union(roads),zones=[],planned=[])
    draw.draw_map(ms,data,Polygon(),None,cfg,cut=False)
    for part in get_parts(site):
        draw.draw_poly(ms,core.to_cad(part,org),cfg['layer_names']['site'],width=cfg['widths'].get('site'))
    doc.layers.add('MODEL_RADIUS',color=4)
    ms.add_circle(tuple((c-o)*1000 for c,o in zip(center,org)),radius*1000,dxfattribs={'layer':'MODEL_RADIUS'})
    meta = dict(org=org,center=center,bbox=bounds,data_dir='',source='vworld',
                made=datetime.now().isoformat(timespec='seconds'),radius=radius)
    draw.put_meta(doc,meta)
    draw.set_view(doc)
    folder.mkdir(parents=True,exist_ok=False)
    dest = folder/'작업본.dxf'
    temp = folder/'지적도_검사중.dxf'
    doc.saveas(temp)
    check = ezdxf.readfile(temp)
    saved = draw.get_meta(check)
    actual = [core.from_cad(g,saved['org']) for _,g,_ in draw.read_sites(check,cfg['layer_names']['site'])]
    if check.audit().has_errors or unary_union(actual).symmetric_difference(site).area>.001:
        raise ValueError('지적도 DXF 경계 재열기 검사 실패')
    temp.rename(dest)
    from .disclosure import credits
    credits(folder)
    (folder/'선택필지.txt').write_text('\n'.join(sorted(keys)),encoding='utf-8-sig')
    print('지적도 저장 및 면적 검사 완료',dest,flush=True)
    return actual,saved,rows


def prepare_run(args,cfg):
    if not args.radius or args.reopen or not args.pnus:
        raise ValueError('필지 선택에는 새 작업 이름과 원형 반경이 필요합니다.')
    if re.search(r'[\\/:*?"<>|\x00-\x1f]',args.pick) or not args.pick.strip(' .') or args.pick!=args.pick.strip(' .'):
        raise ValueError('작업 이름을 확인하세요.')
    folder = Path(args.worksdir)/args.pick
    if folder.exists():
        raise ValueError('같은 작업 폴더가 있습니다. 새 이름을 입력하세요.')
    lots = nearby(*args.parcel_center)
    keys = set(args.pnus.split(','))
    site,center,bounds = selection(lots,keys,args.radius)
    if args.parcel_hash and digest(site)!=args.parcel_hash:
        raise ValueError('미리보기 이후 경계가 바뀌었습니다. 필지를 다시 확인하세요.')
    return workbook(cfg,folder,site,center,bounds,args.radius,keys)


def digest(site):
    from hashlib import sha256
    return sha256(normalize(site).wkb).hexdigest()

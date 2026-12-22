"""Embed georeferenced raster patches without altering the source model."""
from contextlib import ExitStack
import datetime
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw


def patches(data, pixel):
    xy = np.array(data['nodes'])[:, :2]
    step = max(pixel, max(np.ptp(xy,axis=0))/16384)
    points = xy[np.array(data['triangles'])]/step
    groups = {}
    for i,cell in enumerate(np.floor(points.mean(axis=1)/1536).astype(int)):
        groups.setdefault(tuple(cell),[]).append(i)
    for ids in groups.values():
        pts = points[ids].reshape(-1,2)
        lo = np.floor(pts.min(axis=0))-3
        hi = np.ceil(pts.max(axis=0))+3
        w,h = (hi-lo).astype(int)
        scale = max(1.,w/2048,h/2048)
        yield dict(ids=ids,x=lo[0]*step,y=hi[1]*step,
                   span=[w*step,h*step],size=[math.ceil(w/scale),math.ceil(h/scale)])


def prepare(folder,source,temp):
    try:
        import rasterio
        from rasterio.vrt import WarpedVRT
        from rasterio.transform import from_origin
        from rasterio.enums import Resampling
        from rasterio.warp import calculate_default_transform
    except ImportError:
        raise ValueError('정사영상 내장에는 python -m pip install rasterio 설치가 필요합니다.')
    data = json.loads((folder/'model.json').read_bytes())
    x,y = data['origin'][:2]
    paths = [source] if isinstance(source,(Path,str)) else source
    with ExitStack() as stack, Image.open(folder/'ground.png') as ground:
        sources = [stack.enter_context(rasterio.open(path)) for path in paths]
        resolutions = []
        for src in sources:
            if not src.crs or src.count < 3 or any(t!='uint8' for t in src.dtypes[:3]):
                raise ValueError('좌표계가 포함된 8비트 RGB GeoTIFF를 선택하세요.')
            affine,_,_ = calculate_default_transform(src.crs,5186,src.width,src.height,*src.bounds)
            resolutions.append(abs(affine.a))
        pixel = min(resolutions)
        items = list(patches(data,pixel))
        # Fill uncovered areas with the existing georeferenced ground map.
        from pyproj import Transformer
        spec = json.loads((folder/'input.json').read_bytes())
        web = Transformer.from_crs(5186,3857,always_xy=True)
        west,south,east,north = web.transform_bounds(*spec['bounds'])
        ground = ground.convert('RGB')
        count = 0
        for i,p in enumerate(items):
            w,h = p['size']
            dx,dy = p['span']
            left,top = x+p['x'],y+p['y']
            transform = from_origin(left,top,dx/w,dy/h)
            rgb = Image.new('RGB',(w,h))
            mask = np.zeros((h,w),dtype=np.uint8)
            for src in sources:
                with WarpedVRT(src,crs='EPSG:5186',transform=transform,width=w,height=h,
                               add_alpha=not any(c.name=='alpha' for c in src.colorinterp),
                               resampling=Resampling.bilinear) as vrt:
                    coverage = vrt.dataset_mask()
                    if coverage.any():
                        patch = Image.fromarray(vrt.read([1,2,3]).transpose(1,2,0))
                        rgb.paste(patch,mask=Image.fromarray(coverage))
                        np.maximum(mask,coverage,out=mask)
            if mask.min()<255:
                a,b = web.transform(left,top)
                c,d = web.transform(left+dx,top-dy)
                box = ((a-west)*ground.width/(east-west),(north-b)*ground.height/(north-south),
                       (c-west)*ground.width/(east-west),(north-d)*ground.height/(north-south))
                back = ground.transform((w,h),Image.Transform.EXTENT,box,Image.Resampling.BILINEAR)
                rgb = Image.composite(rgb,back,Image.fromarray(mask))
            footprint = Image.new('L',(w,h))
            pen = ImageDraw.Draw(footprint)
            for tid in p['ids']:
                coords = [data['nodes'][j] for j in data['triangles'][tid]]
                pen.polygon([((q[0]-p['x'])*w/dx,(p['y']-q[1])*h/dy) for q in coords],fill=255)
            inside = mask[np.asarray(footprint)>0]
            if inside.any():
                count += 1
            p['partial'] = bool((inside<255).any())
            rgb.save(temp/f'{i}.jpg',quality=96,subsampling=0)
        if not count:
            raise ValueError('정사영상이 모델과 겹치지 않습니다. 좌표계와 범위를 확인하세요.')
        print(f'정사영상 원본 {pixel:.3f}m/px · 재질 {len(items)}개 · 지도 보완 {sum(p["partial"] for p in items)}개',flush=True)
        (temp/'patches.json').write_text(json.dumps(items),encoding='utf8')


def export_copy(folder,source,open_skp):
    dest = folder/('영상내장_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    dest.mkdir()
    with tempfile.TemporaryDirectory(dir=dest) as work:
        temp = Path(work)
        prepare(folder,source,temp)
        shutil.copyfile(folder/'대지모델.skp',dest/'source.skp')
        os.environ['SITEPLAN_EXPORT'] = str(dest)
        for stage in ('source','verify'):
            os.environ['SITEPLAN_PATCHES'] = str(temp) if stage=='source' else ''
            proc = open_skp('portable.rb',dest/(stage+'.skp'))
            for _ in range(900):
                if (dest/'error.txt').exists():
                    raise RuntimeError((dest/'error.txt').read_text(encoding='utf8'))
                if (dest/(stage+'.json')).exists():
                    break
                if proc.poll() is not None:
                    raise RuntimeError('SketchUp 검사 창이 종료되었습니다.')
                time.sleep(1)
            else:
                raise RuntimeError('SketchUp 검사 시간 초과')
            proc.wait(timeout=90)
            if stage=='source':
                (dest/'source.skp').unlink()
                for jpg in temp.glob('*.jpg'):
                    jpg.unlink()
    result = dest/'대지모델_영상내장.skp'
    (dest/'verify.skp').rename(result)
    return result

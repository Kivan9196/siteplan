"""Material or geometry, selected without mutating the input survey or street data."""
from pathlib import Path
import math
import os
from tempfile import NamedTemporaryFile

import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer

from . import auto_history, bodies

MODES = {'geometry': '입체 모델링', 'projection': '영상 투영'}
WALKS = ('walk_rule', 'walk_hd', 'walk_edge')
MARKS = ('mark_rule', 'mark_hd')


def local_files(paths):
    if not paths:
        return []
    if isinstance(paths, (str, Path)):
        paths = [paths]
    result = []
    for path in paths:
        p = Path(path)
        if p.suffix.lower() not in ('.tif', '.tiff') or not p.is_file():
            raise ValueError('직접 사용할 수 있는 RGB GeoTIFF 파일을 선택하세요.')
        result.append(p.resolve())
    return result


def mode_for(args):
    mode = getattr(args, 'scene_mode', None) or 'legacy'
    if mode == 'legacy':
        return mode
    if mode not in MODES:
        raise ValueError('입체 모델링 또는 영상 투영을 선택하세요.')
    if any(getattr(args, flag, False) for flag in ('photo', 'ngii_ortho', 'live_photo')):
        raise ValueError('새 표현 방식에서는 외부 영상 조회를 함께 사용할 수 없습니다.')
    if getattr(args, 'ortho', None):
        if mode != 'projection':
            raise ValueError('정사영상을 사용하려면 영상 투영을 선택하세요.')
        local_files(args.ortho)
    return mode


def _spatial(data, spec):
    """Use the exact coordinate convention that produced the TIN UVs."""
    from .extent import footprint
    web = Transformer.from_crs(5186, 3857, always_xy=True)
    region = footprint(spec['center'], spec['bounds'], spec.get('radius'))
    bounds = web.transform_bounds(*region.bounds)
    west, south, east, north = bounds
    nodes = np.asarray(data['nodes'], dtype=float)
    if (nodes.ndim != 2 or nodes.shape[1] < 5 or len(nodes) < 3 or
            not np.isfinite(nodes).all() or not all(map(math.isfinite, bounds)) or
            east <= west or north <= south):
        raise ValueError('지형과 영상의 좌표 범위를 확인하세요.')
    x0, y0 = data['origin'][:2]

    def uv(x, y):
        a, b = web.transform(x + x0, y + y0)
        return ((a-west)/(east-west), (north-b)/(north-south))

    u, v = uv(nodes[:, 0], nodes[:, 1])
    err = np.max(np.abs(nodes[:, 3:5] - np.column_stack((u, v))))
    if not math.isfinite(err) or err * 2048 > .5:
        raise ValueError('저장한 지형과 투영 좌표가 일치하지 않습니다. 원본 결과 폴더를 확인하세요.')
    return bounds, uv, float(err)


def _ortho(paths, data, bounds, image):
    # Only user-selected local GeoTIFFs. No automatic download, cached path,
    # sidecar georeferencing, or expansion to the size of a national mosaic.
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    from rasterio.vrt import WarpedVRT
    w, h = image.size
    mask = np.zeros((h, w), dtype='uint8')
    footprint = Image.new('1', image.size)
    pen = ImageDraw.Draw(footprint)
    coords = [(round(p[3]*w), round(p[4]*h)) for p in data['nodes']]
    for tri in data['triangles']:
        pen.polygon([coords[i] for i in tri], fill=1)
    surface = np.asarray(footprint)
    if not surface.any():
        raise ValueError('지표면을 찾을 수 없습니다.')
    hashes = []
    transform = from_bounds(*bounds, w, h)
    for path in paths:
        before = auto_history.file_hash(path)
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_GEOREF_SOURCES='INTERNAL',
                              PROJ_NETWORK='OFF'), rasterio.open(path, driver='GTiff') as src:
                if (not src.crs or src.count < 3 or any(t != 'uint8' for t in src.dtypes[:3])
                        or [c.name for c in src.colorinterp[:3]] != ['red','green','blue']):
                    raise ValueError('영상 투영은 좌표계가 있는 8비트 RGB GeoTIFF를 사용합니다.')
                with WarpedVRT(src, crs='EPSG:3857', transform=transform, width=w, height=h,
                               add_alpha=not any(c.name == 'alpha' for c in src.colorinterp),
                               resampling=Resampling.bilinear) as view:
                    valid = view.dataset_mask()
                    if not np.any(valid[surface]):
                        raise ValueError('선택한 정사영상 중 모델과 겹치는 유효 픽셀이 없는 파일이 있습니다.')
                    pixels = view.read([1,2,3]).transpose(1,2,0)
                    image.paste(Image.fromarray(pixels), mask=Image.fromarray(valid))
                    np.maximum(mask, valid, out=mask)
        except (rasterio.errors.RasterioError, OSError):
            raise ValueError('정사영상 좌표계 또는 이미지 형식을 읽을 수 없습니다.') from None
        if before != auto_history.file_hash(path):
            raise ValueError('작업 중 정사영상이 변경되었습니다. 다시 선택하세요.')
        hashes.append(before)
    return hashes, round(100. * np.count_nonzero(mask[surface]) / surface.sum(), 3)


def _base(folder, size):
    from .city import COLORS
    path = folder/'land.png'
    if not path.is_file():
        raise ValueError('자체 지도 원본 land.png가 없어 다시 투영할 수 없습니다. 처음 생성한 폴더를 선택하세요.')
    with Image.open(path) as codes:
        if codes.mode != 'L' or max(codes.size) > 8192:
            raise ValueError('자체 지도 원본 정보를 확인하세요.')
        palette = [0] * 768
        for i, color in COLORS.items():
            palette[3*i:3*i+3] = bytes.fromhex(color[1:])
        for i, layer in ((0,bodies.BLOCK),(1,bodies.ROAD),(4,bodies.GREEN),(7,bodies.SITE)):
            palette[3*i:3*i+3] = bytes.fromhex(bodies.PALETTE[layer])
        img = codes.resize((size, size), Image.Resampling.NEAREST)
        img.putpalette(palette)
        return img.convert('RGB')


def _overlay(data, image, uv):
    # Draw only top triangles, not vertical curbs. Supersampling keeps thin
    # stripes at sub-pixel width visible without widening source geometry.
    size = image.width * 2
    canvas = image.resize((size, size), Image.Resampling.BILINEAR)
    pen = ImageDraw.Draw(canvas)
    counts = {'walk':0, 'paint':0}

    def draw(role, color, fill):
        for _, faces in bodies.surface_batches(data, role, color, projected=True):
            for face in faces:
                if color is None and len(face) != 3:
                    continue
                pts = [uv(p[0], p[1]) for p in face]
                if not all(math.isfinite(t) for pt in pts for t in pt):
                    raise ValueError('지상 시설물의 투영 좌표가 올바르지 않습니다.')
                pen.polygon([(round(x*size), round(y*size)) for x,y in pts],fill='#'+fill)
                counts['walk' if color is None else 'paint'] += 1
    if data.get('elements') is None or 'walk' in data['elements']:
        for key in WALKS:
            draw(key, None, bodies.PAVING)
    for key in MARKS:
        for color in (data.get('streets') or {}).get(key, {}):
            draw(key, color, bodies.MARKINGS.get(color, bodies.MARKINGS['white']))
    return canvas.resize(image.size, Image.Resampling.LANCZOS), counts


def _write(img, folder):
    with NamedTemporaryFile(dir=folder, suffix='.png', delete=False) as file:
        stage = Path(file.name)
    try:
        img.save(stage, optimize=True)
        with Image.open(stage) as check:
            check.verify()
        os.replace(stage, folder/'ground.png')
    finally:
        stage.unlink(missing_ok=True)


def prepare(folder, data, spec, mode, ortho=None):
    """Run only in a new result folder, before generating either native file."""
    if mode not in MODES:
        raise ValueError('지원하지 않는 모델 표현 방식입니다.')
    info = {'mode':mode, 'version':1, 'material':'solid'}
    folder = Path(folder)
    if mode == 'geometry':
        if ortho:
            raise ValueError('입체 모델링에는 정사영상을 지정할 수 없습니다.')
        # Keep the historical file contract for rollback and evidence only.
        # Never carry the previous result's photograph into an image-free copy.
        _write(Image.new('RGB',(1,1),'#D7D2C5'),folder)
    else:
        paths = local_files(ortho)
        bounds, uv, err = _spatial(data, spec)
        image = _base(folder, 2048)
        sources, cover = _ortho(paths, data, bounds, image) if paths else ([],0.)
        image, counts = _overlay(dict(data,scene_mode=mode), image, uv)
        # Limit photograph colours to reduce PNG material cost without moving pixels.
        if paths:
            image = image.quantize(256, method=Image.Quantize.FASTOCTREE,
                                   dither=Image.Dither.NONE).convert('RGB')
        _write(image, folder)
        info.update(material='geotiff' if paths else 'map', orthoSHA256=sources,
                    orthoPercent=cover, textureSize=list(image.size),
                    uvResidualPx=round(err*image.width,6), baked=counts,
                    groundSHA256=auto_history.file_hash(folder/'ground.png'))
    data.update(scene_mode=mode, scene=info)
    spec['scene_mode'] = mode
    auto_history.store(folder,'input.json',spec)
    auto_history.store(folder,'model.json',data)
    print(describe(data),flush=True)
    return info


def describe(data):
    info = data.get('scene') or {}
    if info.get('mode') == 'geometry':
        return '입체 모델링 · 영상 없이 지형 및 도로·블록과 확인된 녹지 계획 경계를 분리'
    if info.get('mode') == 'projection':
        src = ('정사영상 유효 범위 '+str(info['orthoPercent'])+'% · 빈 곳은 자체 지도'
               if info.get('orthoSHA256') else '자체 지도')
        counts = info['baked']
        return (f"영상 투영 · {src} · 보도 {counts['walk']:,}면과 노면표시 {counts['paint']:,}개를 "
                "지면에 투영 · 상판 위 시설물과 건물은 입체 유지")
    return ''

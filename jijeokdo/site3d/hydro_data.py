"""Bounded source reads for the hydrography model."""

import json
from math import ceil, floor
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from pyproj import Transformer
from shapely import GeometryCollection, Point, box, force_2d, get_parts, transform, union_all
from shapely.geometry import shape

from .extent import windows


COAST = 'lt_l_toisdepcntah'
RIVER = 'LT_C_WKMSTRM'
WORLDCOVER = 'ESA WorldCover 2021 v200'
WORLDCOVER_CREDIT = {
    'source': WORLDCOVER, 'resolution': '10m', 'year': 2021,
    'credit': ('© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) '
               'processed by ESA WorldCover consortium'),
    'license': 'CC BY 4.0', 'licenseUrl': 'https://creativecommons.org/licenses/by/4.0/',
    'sourceUrl': 'https://esa-worldcover.org/en/data-access',
    'doi': 'https://doi.org/10.5281/zenodo.7254221',
    'processing': '지표분류 80의 10m 셀을 벡터화·병합·좌표 변환. 평면 보조 근거이며 수위 미확인.',
}
WORLDCOVER_URL = ('https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/'
                  'ESA_WorldCover_10m_2021_v200_{}_Map.tif')


def _get_wfs(params):
    url = 'https://api.vworld.kr/req/wfs?' + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=12) as response:
                raw = response.read(32 * 1024 * 1024 + 1)
            if len(raw) > 32 * 1024 * 1024:
                raise ValueError('해안선 응답 용량 초과')
            return json.loads(raw)
        except HTTPError as error:
            if error.code < 500:
                raise RuntimeError(f'해안선 WFS HTTP {error.code}') from None
        except (URLError, TimeoutError, ValueError):
            pass
        if attempt < 2:
            sleep(.3 * 2 ** attempt)
    raise RuntimeError('해안선 WFS 응답을 세 번 읽지 못했습니다.')


def fetch_coastline(area, web, key, domain, *, reader=_get_wfs):
    """Yield complete, uncut EPSG:5186 coastline features for the requested area."""
    projection = Transformer.from_crs(3857, 5186, always_xy=True)
    cache = {}

    def read(bounds, depth=0):
        payload = reader(dict(key=key, domain=domain, service='WFS', request='GetFeature', version='1.1.0',
                              typename=COAST, output='application/json', srsname='EPSG:3857', maxfeatures=1000,
                              bbox=','.join(map(str, web.transform_bounds(*bounds)))))
        if not isinstance(payload, dict) or payload.get('type') != 'FeatureCollection':
            raise ValueError('해안선 WFS 응답 형식 오류')
        features = payload.get('features')
        if not isinstance(features, list):
            raise ValueError('해안선 WFS 객체 목록 누락')
        crs = ((payload.get('crs') or {}).get('properties') or {}).get('name')
        if crs and not str(crs).endswith((':3857', '/3857')):
            raise ValueError('해안선 WFS 좌표계 불일치')
        matched = payload.get('numberMatched', payload.get('totalFeatures'))
        partial = len(features) >= 1000 or (type(matched) is int and matched > len(features))
        if partial:
            if depth == 3:
                raise ValueError('해안선 WFS 일부 누락')
            left, bottom, right, top = bounds
            midx, midy = (left + right) / 2, (bottom + top) / 2
            for x1, x2 in ((left, midx), (midx, right)):
                for y1, y2 in ((bottom, midy), (midy, top)):
                    read((x1, y1, x2, y2), depth + 1)
            return
        for feature in features:
            ident = str(feature.get('id') or '')
            geom = feature.get('geometry')
            if not ident or not geom:
                raise ValueError('해안선 WFS 원본 ID 또는 형상 누락')
            if ident not in cache:
                line = transform(force_2d(shape(geom)), projection.transform, interleaved=False)
                cache[ident] = feature.get('properties') or {}, line

    for bounds in windows(area):
        read(bounds)
    return [(ident, props, line) for ident, (props, line) in sorted(cache.items()) if line.intersects(area)]


def _tile_index(lon, lat):
    latitude = f'{"N" if lat >= 0 else "S"}{abs(lat):02}'
    longitude = f'{"E" if lon >= 0 else "W"}{abs(lon):03}'
    return latitude + longitude


def worldcover(area):
    """Read only the requested EPSG:4326 grid windows and return EPSG:5186 evidence."""
    import aiohttp
    import fsspec
    import numpy as np
    import rasterio as rio
    from rasterio.features import shapes
    from rasterio.windows import Window, from_bounds, transform as window_transform

    ll = Transformer.from_crs(5186, 4326, always_xy=True)
    project = Transformer.from_crs(4326, 5186, always_xy=True)
    w, s, e, n = ll.transform_bounds(*area.bounds)
    tiles = [(x, y) for x in range(floor(w / 3) * 3, ceil(e / 3) * 3, 3)
             for y in range(floor(s / 3) * 3, ceil(n / 3) * 3, 3)]
    if len(tiles) > 4:
        raise ValueError('WorldCover 조회 타일 한도 초과')
    waters, land, wet, coverage, names = [], [], [], [], []
    pixels = 0
    http = aiohttp.ClientTimeout(total=15, connect=5, sock_read=8)
    deadline = monotonic() + 25
    filesystem = fsspec.filesystem('https', block_size=65536, cache_type='blockcache',
                                   client_kwargs={'timeout': http}, skip_instance_cache=True)
    for x, y in tiles:
        if monotonic() > deadline:
            raise TimeoutError('WorldCover 조회 시간 한도 초과')
        name = _tile_index(x, y)
        just_this_tile = max(w, x), max(s, y), min(e, x + 3), min(n, y + 3)
        with rio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR'), rio.open(WORLDCOVER_URL.format(name), opener=filesystem) as raster:
            if raster.crs is None or raster.crs.to_epsg() != 4326:
                raise ValueError('WorldCover 좌표계 불일치')
            window = from_bounds(*just_this_tile, transform=raster.transform)
            col, row = floor(window.col_off), floor(window.row_off)
            window = Window(col, row, ceil(window.col_off + window.width) - col,
                            ceil(window.row_off + window.height) - row).intersection(
                                Window(0, 0, raster.width, raster.height))
            pixels += window.width * window.height
            if pixels > 1_500_000:
                raise ValueError('WorldCover 150만 셀 한도 초과')
            values = raster.read(1, window=window)
            matrix = window_transform(window, raster.transform)
            water = values == 80
            waters.extend(shape(g) for g, _ in shapes(values, mask=water, transform=matrix, connectivity=4))
            for mask, output in ((water, wet), (np.isin(values, [10, 20, 30, 40, 50, 60]), land)):
                rows, cols = np.where(mask[::4, ::4])
                xx, yy = rio.transform.xy(matrix, rows * 4, cols * 4)
                mx, my = project.transform(xx, yy)
                output.extend(Point(a, b) for a, b in zip(mx, my))
            coverage.append(box(*rio.windows.bounds(window, raster.transform)))
            names.append(name)
    if monotonic() > deadline:
        raise TimeoutError('WorldCover 조회 시간 한도 초과')
    water = transform(union_all(waters), project.transform, interleaved=False) if waters else GeometryCollection()
    bounds = transform(union_all(coverage), project.transform, interleaved=False) if coverage else GeometryCollection()
    return dict(water=list(get_parts(water)), land=land, wet=wet, coverage=bounds, tiles=names, pixels=int(pixels))

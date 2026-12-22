"""Coarse context for sites without a local survey. Never used for grading."""
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
from pyproj import Transformer

SOURCE = '조감 전용 · Copernicus GLO-30 (약 30m 지표면, EGM2008, 평활화) · 계획고·절성토 미지원'
NOTICE = ('produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence '
          'and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; '
          'all rights reserved.')
BASE = 'https://copernicus-dem-30m.s3.amazonaws.com'


def tile(lon, lat, root):
    import rasterio
    import requests
    name = f'Copernicus_DSM_COG_10_N{lat:02}_00_E{lon:03}_00_DEM'
    path = root / (name+'.tif')
    if path.exists():
        return path
    root.mkdir(exist_ok=True, parents=True)
    print(f'광역 지형 조회 · {lat}°N {lon}°E',flush=True)
    with NamedTemporaryFile(dir=root, suffix='.tif', delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with requests.get(f'{BASE}/{name}/{name}.tif',stream=True,timeout=(10,40)) as res:
            if res.status_code != 200:
                raise ValueError(f'광역 지형 응답 {res.status_code}')
            with temp.open('wb') as fp:
                for chunk in res.iter_content(262144):
                    fp.write(chunk)
            if temp.stat().st_size != int(res.headers.get('Content-Length',temp.stat().st_size)):
                raise ValueError('광역 지형 전송 미완료')
        with rasterio.open(temp) as ds:
            if ds.crs.to_epsg()!=4326 or not ds.bounds.left < lon+.5 < ds.bounds.right or not ds.bounds.bottom < lat+.5 < ds.bounds.top:
                raise ValueError('광역 지형 좌표 불일치')
        os.replace(temp,path)
        return path
    finally:
        temp.unlink(missing_ok=True)


def samples(area, root=None):
    import rasterio
    from scipy.ndimage import gaussian_filter, median_filter
    from jijeokdo import home
    root = Path(root or home())/'cache'/'GLO30'
    w,s,e,n = area.bounds
    # A regular projected grid with a collar for filtering and cross-tile interpolation.
    x,y = np.meshgrid(np.arange(w-120,e+151,30),np.arange(s-120,n+151,30))
    lon,lat = Transformer.from_crs(5186,4326,always_xy=True).transform(x,y)
    z = np.full(x.shape,np.nan)
    for a in range(math.floor(lon.min()),math.floor(lon.max())+1):
        for b in range(math.floor(lat.min()),math.floor(lat.max())+1):
            with rasterio.open(tile(a,b,root)) as ds:
                rr,cc = rasterio.transform.rowcol(ds.transform,lon.ravel(),lat.ravel())
                valid = (rr>=0)&(rr<ds.height)&(cc>=0)&(cc<ds.width)
                if not valid.any():
                    continue
                r,c = rr[valid],cc[valid]
                chunk = ds.read(1,window=((r.min(),r.max()+1),(c.min(),c.max()+1)),masked=True)
                z.ravel()[valid] = chunk.filled(np.nan)[r-r.min(),c-c.min()]
    if not np.isfinite(z[1:-1,1:-1]).all():
        raise ValueError('광역 지형에 빈 격자가 있습니다.')
    z = gaussian_filter(median_filter(z[1:-1,1:-1],size=3),1)
    return list(zip(x[1:-1,1:-1].ravel(),y[1:-1,1:-1].ravel(),z.ravel()))

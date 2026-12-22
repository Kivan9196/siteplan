import os
import sys
import json
import urllib.parse
import urllib.request
from pathlib import Path

from pyproj import Transformer
from shapely import force_2d
from shapely.geometry import shape

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(ROOT))
from jijeokdo import topo, vworld, home
from jijeokdo.site3d.hydro_data import RIVER, fetch_coastline

OUT = Path(os.environ['SITEPLAN_SITE_RUN'])
LL = Transformer.from_crs(5186,4326,always_xy=True)
WEB = Transformer.from_crs(5186,3857,always_xy=True)
CENTER = tuple(json.loads(os.environ['SITEPLAN_CENTER']))
from extent import footprint, windows
RADIUS = int(os.environ.get('SITEPLAN_RADIUS','0'))
AREA = footprint(CENTER,json.loads(os.environ['SITEPLAN_BOUNDS']),RADIUS)


def configure():
    os.environ.setdefault('VWORLD_DOMAIN','http://localhost')

def query(layer, *, area=None, beyond=None):
    seen = set()
    region = AREA if area is None else area
    tiles = list(windows(region))
    for i,bounds in enumerate(tiles,1):
        print(f'{layer} 구역 {i}/{len(tiles)}',flush=True)
        for fid,p,g in fetch(layer,bounds):
            if fid not in seen and region.intersects(g):
                seen.add(fid)
                yield fid,p,g
            elif beyond is not None and fid not in seen and not g.is_empty:
                from shapely.geometry import Point
                beyond.append(g.distance(Point(*CENTER)))


def coastline(area):
    return fetch_coastline(area, WEB, vworld._key(), os.environ.get('VWORLD_DOMAIN', 'http://localhost'))

def fetch(layer,bounds):
    params = dict(service='data', request='GetFeature', version='2.0', format='json',
                  key=vworld._key(), domain=os.environ['VWORLD_DOMAIN'], size=1000,
                  crs='EPSG:5186', data=layer, geometry='true', attribute='true',
                  geomFilter='BOX(' + ','.join(map(str,bounds)) + ')')
    for page in range(1, 101):
        params['page'] = page
        url = vworld.API + '?' + urllib.parse.urlencode(params)
        import time
        for attempt in range(6):
            try:
                with urllib.request.urlopen(url, timeout=35) as res:
                    data = json.load(res)['response']
                break
            except (OSError,ValueError,KeyError):
                if attempt==5:
                    raise RuntimeError(f'{layer} {page}페이지 응답 오류') from None
                time.sleep(min(3.,.5*2**attempt))
        if data['status'] == 'NOT_FOUND':
            return
        if data['status'] != 'OK':
            raise RuntimeError(layer + ' 조회 오류')
        features = data['result']['featureCollection']['features']
        for obj in features:
            geom = shape(obj['geometry'])
            geom = force_2d(geom) if layer == RIVER else geom.buffer(0)
            if (not geom.is_empty if layer == RIVER else geom.area):
                yield obj['id'], obj['properties'], geom
        if page * 1000 >= int(data['record']['total']):
            return
    raise RuntimeError('조회 범위 초과')

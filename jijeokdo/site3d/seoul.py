"""서울 열린데이터광장 OA-22241, 공공누리 제1유형. 원본은 로컬 보관."""
import io
import tempfile
import zipfile
import hashlib
from pathlib import Path

import ezdxf
import requests
import shapefile
from pyproj import CRS, Transformer
from shapely import get_parts
from shapely.geometry import shape
from shapely.ops import transform

from site_data import AREA, OUT, home
from jijeokdo.cad_versions import dxf_version

PAGE = 'https://data.seoul.go.kr/dataList/OA-22241/F/1/datasetView.do'
DOWNLOAD = 'https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false'
SOURCE = '서울특별시 · 서울시 경사도 OA-22241 · 1:5,000 등고선·표고점 · EPSG:5186 변환 / 보간'
CHECKSUM = '4fbe3c7e061b5974e7403ec116855304ed8ae321eebcc0d12c31ca8fb7be30bf'

class SeoulSourceError(ValueError):
    """Only user-facing, redacted status. Do not print raw HTTP errors."""


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def archive():
    folder = Path(home())/'작업'/'_지형자료'/'seoul_OA22241'
    folder.mkdir(exist_ok=True, parents=True)
    path = folder/'seoul2.zip'
    if path.is_file():
        if _digest(path) == CHECKSUM:
            print('서울시 경사도 · 해시를 확인한 로컬 원본 사용',flush=True)
            return path
        raise SeoulSourceError('서울시 경사도 로컬 ZIP의 해시가 다릅니다. 원본은 보존했습니다. '
                               '자료 버전을 확인하고 기존 파일을 별도로 옮긴 뒤 다시 시도하세요.')
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        tmp = Path(staging)/'source.zip'
        try:
            with requests.post(DOWNLOAD, data=dict(infId='OA-22241',seqNo='',seq=2,infSeq=1),
                               headers={'Referer':PAGE},stream=True,timeout=60) as response:
                if response.status_code == 503:
                    raise SeoulSourceError('서울 열린데이터광장 일시 중단(HTTP 503). 점검 공지를 확인하거나 '
                                           '검증된 서울시 원본 ZIP 또는 수치지형도 DXF를 사용하세요.')
                response.raise_for_status()
                with tmp.open('wb') as f:
                    for chunk in response.iter_content(1024*1024):
                        if f.tell()+len(chunk)>64*1024*1024:
                            raise SeoulSourceError('서울시 경사도 원본의 크기가 예상 범위를 넘습니다. 다운로드를 중단했습니다.')
                        f.write(chunk)
        except requests.RequestException as exc:
            raise SeoulSourceError('서울시 경사도 연결 실패. 네트워크 또는 제공처 공지를 확인하세요.') from exc
        if _digest(tmp) != CHECKSUM:
            raise SeoulSourceError('서울시 응답이 검증된 원본과 다릅니다. 공지 페이지 또는 자료 변경 여부를 확인하세요.')
        if path.exists():
            if _digest(path)==CHECKSUM:
                return path
            raise SeoulSourceError('동시에 추가된 서울시 원본을 덮어쓰지 않았습니다. 로컬 ZIP을 확인하세요.')
        # Windows rename fails if the destination was created at the same time.
        try:
            tmp.rename(path)
        except FileExistsError:
            if _digest(path)!=CHECKSUM:
                raise SeoulSourceError('서울시 로컬 ZIP이 변경되었습니다. 원본을 확인하세요.') from None
    return path

def extract():
    folder = OUT/'서울시지형_03'
    folder.mkdir(exist_ok=True,parents=True)
    doc = ezdxf.new(dxf_version())
    doc.units = 6
    space = doc.modelspace()
    clip = AREA.buffer(1800 if AREA.area > 500000 else 120)
    counts = dict(contour=0,spot=0)
    with zipfile.ZipFile(archive()) as z:
        for name in z.namelist():
            if not name.endswith(('N3L_F001.shp','N3P_F002.shp')):
                continue
            prefix = name[:-4]
            crs = CRS.from_wkt(z.read(prefix+'.prj').decode())
            project = Transformer.from_crs(crs,5186,always_xy=True)
            bounds = Transformer.from_crs(5186,crs,always_xy=True).transform_bounds(*clip.bounds)
            files = {k:io.BytesIO(z.read(prefix+'.'+k)) for k in ('shp','shx','dbf')}
            with shapefile.Reader(**files,encoding='cp949',encodingErrors='replace') as reader:
                for rec in reader.iterShapeRecords(bbox=bounds):
                    height = float(rec.record['HEIGHT'])
                    geom = transform(project.transform,shape(rec.shape.__geo_interface__))
                    for part in get_parts(clip.intersection(geom)):
                        if part.is_empty:
                            continue
                        if part.geom_type == 'Point' and name.endswith('F002.shp'):
                            space.add_point((part.x,part.y,height),dxfattribs={'layer':'F0027217'})
                            counts['spot'] += 1
                        elif part.geom_type == 'LineString' and part.length > .01:
                            space.add_polyline3d([(x,y,height) for x,y in part.coords],
                                                 dxfattribs={'layer':'F0017111'})
                            counts['contour'] += 1
    if not any(counts.values()):
        raise ValueError('서울시 등고선 또는 표고점 누락')
    doc.saveas(folder/'Seoul_OA22241_5186.dxf')
    (folder/'출처.txt').write_text(f'{SOURCE}\n{PAGE}\n{counts}\n{CHECKSUM}',encoding='utf8')
    print(SOURCE,counts)
    return folder

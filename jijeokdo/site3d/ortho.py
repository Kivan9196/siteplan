"""NGII catalogue and project-local raster intake. No stored credentials."""
from collections import Counter
import csv
import json
from pathlib import Path
import time
import requests
from urllib.request import urlopen
import zipfile

from pyproj import Transformer
from shapely.geometry import box
from shapely.ops import transform
from .. import ngii
from .extent import footprint

PAGE = ngii.BASE + '/pd/ctlsSvc/ctlsSvc.do'
SEARCH = ngii.BASE + '/pd/ctlsSvc/selectCtlsSvcDataOrtMap.do'


def sheets(spec):
    region = footprint(spec['center'],spec['bounds'],spec.get('radius') or 0)
    ll = transform(Transformer.from_crs(5186,4326,always_xy=True).transform,region)
    result = []
    for code in ngii.codes_for(ll.bounds,5000):
        row,col = divmod(int(code[-3:])-1,10)
        r,c = divmod(int(code[3:5])-1,4)
        left = 120+int(code[2])+c*.25+col*.025
        if left < 124:
            left += 10
        top = int(code[:2])+1-r*.25-row*.025
        if ll.intersection(box(left,top-.025,left+.025,top)).area>1e-14:
            result.append(code)
    return sorted(result)


def query(code,district):
    params = dict(sidoCode=district[:2],sigunguCode=district,indexNumber=code,
                  zoneYy='',strPageIndex=1,strPageRow=10)
    response = requests.get(SEARCH,params=params,timeout=15)
    response.raise_for_status()
    data = response.json()
    if 'ortMapList' not in data:
        raise ValueError('국토정보플랫폼 정사영상 목록 응답 확인 필요')
    candidates = [r for r in data['ortMapList'] if str(r['map5000Nu'])==code and
                  str(r['fileForma']).upper() in ('TIF','TIFF') and
                  str(r['zoneYy']).isdigit() and r.get('mapPrice')==0]
    return max(candidates,key=lambda r:int(r['zoneYy']),default=None)


def catalogue(folder,spec):
    data = json.loads((folder/'model.json').read_bytes())
    districts = Counter(str(p[0])[:5] for p in data['parcels'] if str(p[0])[:5].isdigit())
    rows = []
    with (folder/'정사영상_도엽.csv').open('w',newline='',encoding='utf-8-sig') as f:
        out = csv.writer(f)
        out.writerow(['도엽번호','촬영년도','도엽명','형식','가격(원)','신청'])
        for code in sheets(spec):
            row = None
            for district,_ in districts.most_common(8):
                row = query(code,district)
                if row:
                    break
            values = [code,row['zoneYy'],row['map5000Na'],row['fileForma'],0] if row else [code,'미확인','','','']
            out.writerow(values+[PAGE])
            print('국토정보플랫폼',*values,flush=True)
            if row:
                rows.append(row)
    return rows


def application(rows,project):
    # Only open the official form after the user explicitly selects NGII.
    from ..shot3d import _Tab
    if not rows:
        raise ValueError('신청 가능한 무료 TIF가 없습니다. 도엽표를 확인하세요.')
    if not ngii.open_browser(url=PAGE):
        raise ValueError('국토정보플랫폼 전용 Chrome을 열 수 없습니다.')
    root = ngii._tab()
    target = root.call('Target.createTarget',url=PAGE)['targetId']
    root.ws.close()
    tab = None
    for _ in range(40):
        time.sleep(.5)
        if tab is None:
            with urlopen(f'http://127.0.0.1:{ngii.profile_port()}/json',timeout=3) as f:
                info = next((x for x in json.load(f) if x['id']==target),None)
            if not info:
                continue
            tab = _Tab(info['webSocketDebuggerUrl'])
        if tab.js('location.origin+location.pathname')==PAGE and tab.js("typeof downloadMapData==='function'"):
            break
    else:
        raise ValueError('국토정보플랫폼 신청 페이지를 확인하세요.')
    try:
        tab.call('Page.bringToFront')
        if not tab.js("fetch('/mn/loginCheck.do',{method:'POST'}).then(r=>r.json()).then(j=>j.isLogin===true)"):
            print('전용 Chrome에서 로그인한 뒤 국토원 신청을 다시 누르세요.',flush=True)
            return False
        payload = [{'ids':str(int(row['ortCartParam']))} for row in rows]
        if tab.js('location.origin+location.pathname')!=PAGE:
            raise ValueError('국토정보플랫폼 신청 화면이 변경됐습니다.')
        tab.js("downloadMapData('3','online',"+json.dumps(payload)+");true")
        return True
    finally:
        tab.ws.close()


def sources(directory):
    """Use only project imagery, never the user's general download directory."""
    paths = []
    for p in sorted(directory.rglob('*')):
        if not p.is_file() or not p.resolve().is_relative_to(directory.resolve()):
            continue
        if p.suffix.lower() in ('.tif','.tiff'):
            paths.append(str(p))
        elif p.suffix.lower()=='.zip':
            with zipfile.ZipFile(p) as archive:
                for item in archive.infolist():
                    name = item.filename
                    if name.lower().endswith(('.tif','.tiff')) and '..' not in name and not name.startswith(('/','\\')):
                        paths.append('/vsizip/'+p.resolve().as_posix()+'/'+name)
    return paths


def receive(folder,spec,request=False,wait=900,*,output='SKP'):
    project = folder.parent.parent
    directory = project/'정사영상'
    if not request:
        try:
            files = sources(directory)
        except (OSError,zipfile.BadZipFile) as exc:
            print('정사영상 파일 확인 필요 · '+type(exc).__name__,flush=True)
            files = []
        if not files:
            print(f'정사영상 없음 · 기본 {output}를 유지합니다. 도엽 조회는 국토원 신청에서 선택하세요.',flush=True)
        return files
    directory.mkdir(exist_ok=True)
    print('정사영상 수신 폴더',directory,flush=True)
    rows = catalogue(folder,spec)
    if len(rows)!=len(sheets(spec)):
        raise ValueError('일부 도엽 미확인. 도엽표를 확인한 후 영상 내장을 사용하세요.')
    def snapshot():
        return {str(p):(p.stat().st_size,p.stat().st_mtime_ns) for p in sorted(directory.rglob('*')) if p.is_file()}
    initial = snapshot()
    if not application(rows,project):
        raise ValueError('로그인 대기 중입니다. 모델은 유지됩니다.')
    print('신청 내용·이용조건 확인 후 위 폴더로 다운로드하세요. 15분 동안 도엽번호가 포함된 파일을 기다립니다.',flush=True)
    last = None
    deadline = time.monotonic()+wait
    while time.monotonic()<deadline:
        try:
            state = snapshot()
            if state and state==last and not any(n.lower().endswith(('.part','.tmp','.crdownload')) for n in state):
                changed = [Path(n).as_posix() for n in state if initial.get(n)!=state[n]]
                files = [f for f in sources(directory) if any(f==str(Path(n)) or f.startswith('/vsizip/'+n+'/') for n in changed)]
                if all(any(str(r['map5000Nu']) in f for f in files) for r in rows):
                    return files
            last = state
        except (OSError,zipfile.BadZipFile):
            last = None
        time.sleep(5)
    raise ValueError('수신 대기 종료. 다운로드 완료 후 영상 내장에서 직접 선택하세요.')

# -*- coding: utf-8 -*-
"""국토정보플랫폼(map.ngii.go.kr) 수치지형도 도엽 찾기와 신청·내려받기.

도엽 번호(2026-10-29 플랫폼의 공개 색인 조회로 확인):
  1:50,000  위도 정수 2자리 + 경도 정수 끝자리 + 15′ 칸 번호 2자리(4×4, 북서쪽부터 01~16)  예) 37608
  1:10,000  위 + 3′ 칸 번호 2자리(5×5, 01~25)
  1:1,000   위 + 0.3′(=0.005°) 칸 번호 2자리(10×10, 01~100 — 100 은 00)          예) 376081665
  1:5,000   1:50,000 + 1.5′ 칸 번호 3자리(10×10, 001~100)                        예) 37608085
  범위 조회: /ms/map/query/index.do?method=findByCode&code=<번호>  (로그인 없이, EPSG:5179)

신청·내려받기는 로그인이 필요하다. 도구 전용 크롬 창(프로필은 Windows 사용자별로 격리)을 원격 조종해
사용자의 로그인 상태를 쓴다. 선택한 경우에만 생년월일·사용 목적을 채운다. 별도 승인한 수치지도만 동일한 준수사항을 확인하고 제출한다.
"""
import json, math, os, time, urllib.request, subprocess

BASE = 'https://map.ngii.go.kr'



def _cell(v, origin, step, n):
    return min(n - 1, max(0, int(math.floor((v - origin) / step + 1e-9))))


def code_1k(lon, lat):
    la, lo = int(math.floor(lat)), int(math.floor(lon))
    top50 = la + 1
    r50 = _cell(top50 - lat, 0, 0.25, 4)
    c50 = _cell(lon - lo, 0, 0.25, 4)
    c = f"{la:02d}{lo % 10}{r50 * 4 + c50 + 1:02d}"
    t50, l50 = top50 - r50 * 0.25, lo + c50 * 0.25
    r10, c10 = _cell(t50 - lat, 0, 0.05, 5), _cell(lon - l50, 0, 0.05, 5)
    c += f"{r10 * 5 + c10 + 1:02d}"
    t10, l10 = t50 - r10 * 0.05, l50 + c10 * 0.05
    r1, c1 = _cell(t10 - lat, 0, 0.005, 10), _cell(lon - l10, 0, 0.005, 10)
    c += f"{(r1 * 10 + c1 + 1) % 100:02d}"
    return c


def code_5k(lon, lat):
    la, lo = int(math.floor(lat)), int(math.floor(lon))
    top50 = la + 1
    r50, c50 = _cell(top50 - lat, 0, 0.25, 4), _cell(lon - lo, 0, 0.25, 4)
    t50, l50 = top50 - r50 * 0.25, lo + c50 * 0.25
    r5, c5 = _cell(t50 - lat, 0, 0.025, 10), _cell(lon - l50, 0, 0.025, 10)
    return f"{la:02d}{lo % 10}{r50 * 4 + c50 + 1:02d}{r5 * 10 + c5 + 1:03d}"


def codes_for(bbox_ll, scale=1000):
    """경위도 상자(lon0,lat0,lon1,lat1)에 걸치는 도엽 번호들."""
    lon0, lat0, lon1, lat1 = bbox_ll
    step = 0.005 if scale == 1000 else 0.025
    f = code_1k if scale == 1000 else code_5k
    out = []
    lat = lat0
    while lat < lat1 + step:
        lon = lon0
        while lon < lon1 + step:
            c = f(min(lon, lon1), min(lat, lat1))
            if c not in out:
                out.append(c)
            lon += step
        lat += step
    return out


class PlatformOffline(RuntimeError):
    pass


class LoginInterrupted(RuntimeError):
    """Login tab lost before any application was opened."""


def lookup(code):
    """공개 색인 조회. [{'scale','code','name','left','bottom','right','top'}] (EPSG:5179)"""
    url = f'{BASE}/ms/map/query/index.do?method=findByCode&code={code}'
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'jijeokdo'}),
                                timeout=30) as r:
        body=r.read().decode('utf-8', 'replace')
        if '/popup_default.png' in body:
            raise PlatformOffline('국토정보플랫폼 점검 중')
        items = json.loads(body).get('items', [])
    return [i for i in items if i.get('code') == code]


def sheets_for(bbox_ll, log=print):
    """대지 범위에 걸치는 실제 있는 도엽. 1:1,000 이 없는 곳은 1:5,000 으로."""
    got, missing = [], []
    for c in codes_for(bbox_ll, 1000):
        it = lookup(c)
        (got if it else missing).append(it[0] if it else c)
    if missing:
        # 1:1,000 이 없는 칸은 그 자리의 1:5,000 으로 채운다
        for c in codes_for(bbox_ll, 5000):
            it = lookup(c)
            if it and it[0] not in got:
                got.append(it[0])
        log(f"  1:1,000 이 없는 칸 {len(missing)}개 → 1:5,000 으로 채움")
    return got


# ---------------------------------------------------------------- 전용 브라우저 조종
def profile_port():
    from .preferences import directory
    from urllib.parse import urlsplit
    try:
        path=directory()/'국토정보_브라우저'/'DevToolsActivePort'
        port,token=path.read_text(encoding='ascii').splitlines()[:2]
        port=int(port)
        if not 0<port<65536 or not token.startswith('/devtools/browser/'):
            return None
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version',timeout=.7) as f:
            ws=urlsplit(json.load(f)['webSocketDebuggerUrl'])
        if ws.scheme=='ws' and ws.hostname=='127.0.0.1' and ws.port==port and ws.path==token:
            return port
    except (OSError,ValueError,KeyError,TypeError):
        pass


def _pages():
    port=profile_port()
    if not port:
        return []
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/json',timeout=2) as f:
        tabs=json.load(f)
    return [t for t in tabs if t.get('type')=='page'
            and t.get('url','').startswith(BASE+'/')
            and t.get('webSocketDebuggerUrl','').startswith(f'ws://127.0.0.1:{port}/devtools/page/')]


def open_browser(url=BASE+'/mn/mainPage.do',*,show=False):
    from .shot3d import browser
    from .preferences import directory,public_env
    if not url.startswith(BASE+'/'):
        raise ValueError('국토정보플랫폼 주소를 확인하세요.')
    if not show and _pages():
        return True
    exe=browser()
    if not exe:
        return False
    profile=directory()/'국토정보_브라우저'
    profile.mkdir(parents=True,exist_ok=True)
    subprocess.Popen([exe,'--remote-debugging-port=0','--remote-debugging-address=127.0.0.1',
                      f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',url],
                     env=public_env())
    for _ in range(40):
        time.sleep(.25)
        if _pages():
            return True
    return False


_confirmed_page = None


def _connect(page, *, checking=False):
    from .shot3d import _Tab
    tab = _Tab(page['webSocketDebuggerUrl'])
    try:
        if checking:
            tab.ws.settimeout(10)
        if tab.js('location.origin') != BASE:
            raise ValueError('국토정보플랫폼 주소를 확인하세요.')
        return tab
    except Exception:
        tab.ws.close()
        raise


def _tab():
    global _confirmed_page
    confirmed, _confirmed_page = _confirmed_page, None
    pages = _pages()
    if not pages:
        raise ValueError('전용 브라우저에서 국토정보플랫폼을 열어 주세요.')
    if confirmed is not None:
        # Never navigate a different tab if the authenticated tab has gone away.
        for page in pages:
            if page['webSocketDebuggerUrl'] == confirmed:
                return _connect(page)
        raise ValueError('로그인을 확인한 전용 탭이 닫혔습니다.')
    return _connect(pages[0])


def logged_in():
    """Use the portal's own session check, including after a login popup redirects."""
    global _confirmed_page
    _confirmed_page = None
    offline = False
    checked = False
    for page in _pages():
        try:
            t = _connect(page, checking=True)
            try:
                if t.js("!!document.querySelector('img[src*=popup_default]')"):
                    offline = True
                    continue
                active = t.js("""location.origin==='https://map.ngii.go.kr' &&
                    fetch('/mn/loginCheck.do',{method:'POST',cache:'no-store',
                        credentials:'same-origin',signal:AbortSignal.timeout(7000)})
                    .then(r=>r.ok ? r.json() : null).then(j=>j?.isLogin===true)""")
                if active is True:
                    _confirmed_page = page['webSocketDebuggerUrl']
                    return True
                checked = True
            finally:
                t.ws.close()
        except Exception:
            # The popup can navigate or close while we inspect it.
            continue
    if offline and not checked:
        raise PlatformOffline('국토정보플랫폼 점검 중')
    if not checked:
        raise ValueError('전용 탭에서 로그인 상태를 읽을 수 없습니다.')
    return False


def request(sheets, download_dir, form=None, kind='v1', log=print, wait=600):
    """도엽들을 신청한다. sheets: lookup 결과 목록.
    kind v1 = 수치지도 V1.0(DXF) — 도구가 바로 읽는다. 신청서가 뜨면 form(생년월일·사용목적)이 있을 때만
    채운다. 미승인 신청은 브라우저에서 직접 제출한다.
    돌려주는 것: 'downloaded' (바로 내려옴) | 'requested' (준비되면 신청내역에서) | 'cancelled' | 'timeout'"""
    try:
        T = _tab()
    except Exception as exc:
        raise LoginInterrupted('신청 전 전용 탭 연결이 끊겼습니다.') from exc
    try:
        return _request_in_tab(T,sheets,download_dir,form,kind,log,wait)
    finally:
        T.ws.close()


def _request_in_tab(T,sheets,download_dir,form,kind,log,wait):
    try:
        T.call('Page.navigate', url=BASE + '/pd/ctlsSvc/ctlsSvc.do')
        for _ in range(40):
            time.sleep(.5)
            try:
                ready = T.js("""location.origin==='https://map.ngii.go.kr' &&
                    location.pathname==='/pd/ctlsSvc/ctlsSvc.do' &&
                    document.readyState!=='loading' && typeof downloadMapData==='function'""")
            except RuntimeError:
                continue  # execution context replaced by the redirect
            if ready is True:
                break
        else:
            raise LoginInterrupted('신청 화면이 준비되지 않았습니다.')
    except Exception as exc:
        raise LoginInterrupted('국토정보플랫폼 신청 화면을 열지 못했습니다.') from exc
    os.makedirs(download_dir, exist_ok=True)
    tp = '0' if kind == 'v1' else '3'
    arr = [{'orderTp': tp, 'mapScale': str(s['scale']), 'mapKind': '0', 'mapNo': s['code'],
            'mapName': s['name'], 'mapHistoryNo': '0'} for s in sheets]
    T.js('''(function(){window.__kv={done:null};
      var orig = window.fnRequestComplete; window.fnRequestComplete = function(){ window.__kv.done='requested';
        return orig && orig.apply(this, arguments); };
      // 바로 내려줄 때 사이트는 팝업 창(INNORIX 전송)을 연다. 응답 뒤에 열려 크롬이 막는다.
      // 팝업 대신 받을 목록만 잡아 두고, 도구가 같은 로그인으로 직접 받는다.
      window.fnFileDownload = function(list, no, prc){ window.__kv.done='downloaded';
        window.__kv.args = {orderDownList: list, unityOrderNo: no, prcCode: prc}; if (window.fnCloseModal) fnCloseModal(); };
      var oa = window.alertMsg; window.alertMsg = function(m){ window.__kv.msg = m; return oa && oa.apply(this, arguments); };
    })()''')
    if kind=='v1' and sheets and form and form.get('notice'):
        T.js('''window.__kv.topo=true;
        document.addEventListener('click',ev=>{
          if(ev.isTrusted && ev.target.closest('#modalPopup.mapApplication.online'))
              window.__kv.manual=true;
        },true);''')
    elif form:
        form={k:v for k,v in form.items() if k!='notice'}
    T.js(f"downloadMapData('1', 'online', {json.dumps(arr, ensure_ascii=False)}); true")
    time.sleep(2)
    sent=False
    if form and form.get('brthdy') and form.get('purpose'):
        from . import order_form
        sent=order_form.apply(T,form,log)
    else:
        log("  국토정보플랫폼 창에서 신청서(생년월일·사용목적·동의)를 넣고 [다운로드]를 눌러 주십시오.")
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(2)
        st = T.js('window.__kv && window.__kv.done')
        if st == 'downloaded':
            args = T.js('window.__kv.args')
            n = fetch_files(args, download_dir, log=log)
            log(f"  받은 파일 {n}개")
            return st
        if st:
            return st
        msg = T.js('window.__kv && window.__kv.msg')
        if msg:
            log('  국토정보플랫폼 안내가 있습니다. 전용 창을 확인하세요.')
            return 'requested' if sent else 'cancelled'
        if not T.js("[...document.querySelectorAll('.popup')].some(e=>e.offsetParent!==null)"):
            return 'requested' if sent else 'cancelled'
    return 'requested' if sent else 'timeout'


DL = 'https://nlippd.ngii.go.kr/nlippd/pd/innorix'


def fetch_files(args, out_dir, log=print, exts=('.dxf', '.xml')):
    """신청이 바로 처리되면 받는 목록(args)으로 파일을 직접 받는다.

    사이트는 팝업 → INNORIX 전송 프로그램으로 받게 하지만, 그 팝업 페이지(innorixdownLoad.do)에 파일마다
    받기 주소(innorixDownLoad2.do?fileName=&directory=)가 들어 있다. 주소 안의 값이 받기 권한이라
    로그인 쿠키 없이 받아진다(2026-10-29 확인, 시험 구역 20장 40파일 크기 일치).
    """
    import re, urllib.parse
    from concurrent.futures import ThreadPoolExecutor
    q = [('unityOrderNo', args['unityOrderNo'])] + [('orderList', x) for x in str(args['orderDownList']).split(',')]
    req = urllib.request.Request(DL + '/innorixdownLoad.do', data=urllib.parse.urlencode(q).encode(),
                                 headers={'User-Agent': 'Mozilla/5.0', 'Referer': BASE + '/'})
    page = urllib.request.urlopen(req, timeout=60).read().decode('utf-8', 'replace')
    items = re.findall(r'printFileName\s*:\s*"([^"]+)",\s*fileSize\s*:\s*"(\d+)",\s*downloadUrl\s*:\s*"([0-9A-Fa-f]+)"', page)
    os.makedirs(out_dir, exist_ok=True)

    def one(it):
        name, size, d = it
        url = DL + '/innorixDownLoad2.do?' + urllib.parse.urlencode({'fileName': name, 'directory': d})
        r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=300)
        m = re.search(r'filename="([^"]+)"', r.headers.get('Content-Disposition', ''))
        fn = urllib.parse.unquote(m.group(1)) if m else name
        if not fn.lower().endswith(exts):
            return None
        data = r.read()
        if len(data) != int(size):
            raise IOError(f'{fn}: {len(data)} / {size} bytes')
        open(os.path.join(out_dir, os.path.basename(fn)), 'wb').write(data)
        return fn
    with ThreadPoolExecutor(4) as ex:
        got = [x for x in ex.map(one, items) if x]
    return len(got)

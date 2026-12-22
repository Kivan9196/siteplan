"""등록된 로컬 키로 브이월드 3D 뷰어를 열고 현재 화면의 건물만 읽는다.

원격 타일 URL을 따로 요청하거나 파일에 캐시하지 않는다. 뷰어가 그린
한 장면의 응답만 사용한다. 외부 저장·가공 허용 여부는 호출 측에서 판단한다.
"""
import base64
import contextlib
import html
import http.server
import json
import math
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from .. import shot3d


class ViewerError(ValueError):
    """주소·키·응답 본문을 포함하지 않는 사용자 안내."""


_PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>지적도 및 대지 생성  |  브이월드 3D</title>
<style>html,body,#vmap{margin:0;width:100%%;height:100%%;overflow:hidden}</style>
<script src="%s"></script>
</head><body><div id="vmap"></div><script>
var map3d = new vw.Map();
map3d.setOption({mapId:"vmap",logo:true,navigation:true,
  initPosition:new vw.CameraPosition(new vw.CoordZ(%s,%s,%s),new vw.Direction(0,-90,0))});
map3d.start();
</script></body></html>"""


def _camera(lon, lat, radius, elevation=0):
    try:
        lon, lat, radius, elevation = map(float, (lon, lat, radius, elevation))
    except (ValueError, TypeError, OverflowError):
        raise ViewerError('브이월드 조회 중심이나 범위를 확인해 주세요.') from None
    if not (123 <= lon <= 133 and 32 <= lat <= 40 and 0 < radius <= 10000
            and -500 <= elevation <= 4000):
        raise ViewerError('브이월드 조회 중심이나 범위를 확인해 주세요.')
    # 정사각 화면의 세로 시야각 60°. 대지 기준고에 건물 높이와 표고차 여유를 더한다.
    return lon, lat, max(0.0, elevation) + 2.0 * max(100.0, radius) + 100.0


def viewer_page(lon, lat, radius, env, *, elevation=0):
    """외부 파일로 기록하지 말고 local_page에 전달한다."""
    key = str(env.get('VWORLD_API_KEY') or '').strip()
    domain = str(env.get('VWORLD_DOMAIN') or 'http://localhost').rstrip('/')
    if not key:
        raise ViewerError('브이월드 인증키 설정이 필요합니다.')
    if domain not in ('http://localhost', 'http://127.0.0.1', 'localhost', '127.0.0.1'):
        raise ViewerError('브이월드 3D 지도를 사용할 로컬 도메인 등록을 확인해 주세요.')
    query = urllib.parse.urlencode(dict(version='3.0', apiKey=key, domain=domain))
    script = html.escape('https://map.vworld.kr/js/webglMapInit.js.do?' + query)
    return (_PAGE % (script, *_camera(lon, lat, radius, elevation))).encode('utf-8')


@contextlib.contextmanager
def local_page(page, loaded=None):
    """폴더 노출 없이 임시 경로에 뷰어 한 페이지만 제공한다."""
    route = '/' + secrets.token_urlsafe(24)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path != route or self.headers.get('Host') != host:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(page)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'origin')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(page)
            if loaded is not None:
                loaded.set()

    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        host = f'localhost:{server.server_port}'
        worker = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        worker.start()
        try:
            yield 'http://' + host + route
        finally:
            server.shutdown()
            worker.join()


# 표준 Cesium tileVisible 이벤트로 렌더 프레임의 타일과 변환행렬을 짝짓는다.
# 카메라 애니메이션과 LOD 갱신이 끝나기 전의 응답을 섞지 않는다.
_FRAME = r"""
(async () => {
  const v = window.ws3d?.viewer, K = window.Cesium;
  if (!v?.scene || !K) return null;
  const sets = [];
  function visit(p) {
    for (let i = 0; i < p.length; ++i) {
      const q = p.get(i);
      if (!q || q.show === false) continue;
      if (q.tileVisible && q.ready) sets.push(q);
      else if (q instanceof K.PrimitiveCollection) visit(q);
    }
  }
  visit(v.scene.primitives);
  const rows = [], active = new Set();
  const remove = sets.map(q => q.tileVisible.addEventListener(tile => {
    const url = tile.content?.url;
    if (!url || !/\.b3dm(?:[?#]|$)/i.test(url)) return;
    active.add(q);
    rows.push({url,transform:K.Matrix4.toArray(tile.computedTransform),
               upAxis:q.asset?.gltfUpAxis || "Y"});
  }));
  try {
    await new Promise(done => {
      const off = v.scene.postRender.addEventListener(() => done());
      const id = setTimeout(done, 1500);
      remove.push(off, () => clearTimeout(id));
      v.scene.requestRender();
    });
    const c = v.camera.positionCartographic;
    return {lon:K.Math.toDegrees(c.longitude),lat:K.Math.toDegrees(c.latitude),
            height:c.height, ready:[...active].every(q => q.tilesLoaded), rows};
  } finally {remove.forEach(f => f());}
})()
"""


def _building(url):
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ''
    return (parsed.scheme == 'https' and host.endswith('.vworld.kr')
            and parsed.path.rsplit('/', 1)[-1].lower().endswith('.b3dm'))


class _ViewerTab(shot3d._Tab):
    """shot3d의 격리된 탭에서 현재 응답 식별자만 기억한다."""

    def __init__(self, url):
        super().__init__(url)
        self.ws.settimeout(12)
        self.responses = {}

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps(dict(id=self.n, method=method, params=params)))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get('id') == self.n:
                if 'error' in msg:
                    raise ViewerError('3D 지도 화면 응답을 읽지 못했습니다.')
                return msg.get('result', {})
            if msg.get('method') == 'Network.responseReceived':
                event = msg['params']
                response = event['response']
                if response['status'] == 200 and _building(response['url']):
                    self.responses[response['url']] = event['requestId']
            if msg.get('method') == 'Page.javascriptDialogOpening':
                raise ViewerError('브이월드의 3D 지도 사용 설정과 인증키를 확인해 주세요.')


def _open_browser(exe, profile):
    from ..preferences import public_env
    return subprocess.Popen([
        exe, '--headless=new', '--incognito', '--no-first-run', '--disable-background-networking',
        '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank',
    ], env=public_env(),stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _connect(profile, proc):
    endpoint = Path(profile) / 'DevToolsActivePort'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(100):
        if proc.poll() is not None:
            break
        try:
            port = int(endpoint.read_text('ascii').splitlines()[0])
            with opener.open(f'http://127.0.0.1:{port}/json', timeout=2) as response:
                tabs = json.load(response)
            target = next(item for item in tabs if item['type'] == 'page')
            return _ViewerTab(target['webSocketDebuggerUrl'])
        except (OSError, StopIteration, KeyError, ValueError, IndexError):
            time.sleep(0.15)
    raise ViewerError('브이월드용 브라우저를 열지 못했습니다.')


@contextlib.contextmanager
def _tab(url):
    exe = shot3d.browser()
    if not exe:
        raise ViewerError('브이월드 3D 지도를 보려면 Chrome 또는 Edge가 필요합니다.')
    profile = tempfile.mkdtemp(prefix='siteplan_view_')
    proc = tab = None
    try:
        proc = _open_browser(exe, profile)
        tab = _connect(profile, proc)
        tab.call('Emulation.setDeviceMetricsOverride', width=1400, height=1400,
                 deviceScaleFactor=1, mobile=False)
        tab.call('Network.enable', maxTotalBufferSize=160 << 20, maxResourceBufferSize=24 << 20)
        tab.call('Page.enable')
        tab.call('Page.navigate', url=url)
        yield tab
    finally:
        if tab is not None:
            with contextlib.suppress(Exception):
                tab.call('Browser.close')
            with contextlib.suppress(Exception):
                tab.ws.close()
        if proc is not None:
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(5)
        shutil.rmtree(profile, ignore_errors=True)


def _stable_rows(tab, camera, timeout):
    deadline = time.monotonic() + timeout
    lon, lat, height = camera
    previous = None
    while time.monotonic() < deadline:
        time.sleep(0.65)
        frame = tab.js(_FRAME)
        if (not frame or not frame['ready'] or not frame['rows']
                or abs(frame['lon'] - lon) > 0.0001 or abs(frame['lat'] - lat) > 0.0001
                or abs(frame['height'] - height) > 10):
            previous = None
            continue
        rows = {r['url']: r for r in frame['rows'] if _building(r['url'])}
        if rows and rows == previous:
            return [rows[key] for key in sorted(rows)]
        previous = rows
    raise ViewerError('브이월드에서 이 위치의 3D 건물 화면을 확인하지 못했습니다.')


def _read_visible(tab, rows):
    out, size = [], 0
    for row in rows:
        matrix = row['transform']
        request = tab.responses.get(row['url'])
        if (not request or len(matrix) != 16 or not all(map(math.isfinite, matrix))
                or row['upAxis'] not in ('X', 'Y', 'Z')):
            raise ViewerError('3D 지도와 건물 위치 정보를 대조하지 못했습니다.')
        body = tab.call('Network.getResponseBody', requestId=request)
        if not body.get('base64Encoded'):
            raise ViewerError('브이월드 건물 응답 형식을 확인해 주세요.')
        data = base64.b64decode(body['body'], validate=True)
        size += len(data)
        if not data.startswith(b'b3dm') or size > (128 << 20):
            raise ViewerError('지원하는 3D 건물 형식과 조회 범위를 확인해 주세요.')
        out.append(dict(data=data, transform=matrix, upAxis=row['upAxis']))
    return out


def capture(lon, lat, radius, env, *, elevation=0, timeout=45):
    """브이월드 화면의 건물 응답과 ECEF 열 우선 변환행렬을 메모리에서 반환한다."""
    try:
        page = viewer_page(lon, lat, radius, env, elevation=elevation)
        with local_page(page) as url, _tab(url) as tab:
            rows = _stable_rows(tab, _camera(lon, lat, radius, elevation), timeout)
            return _read_visible(tab, rows)
    except ViewerError:
        raise
    except Exception:
        raise ViewerError('브이월드 3D 지도 연결을 확인해 주세요.') from None

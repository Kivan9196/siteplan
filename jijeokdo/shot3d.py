# -*- coding: utf-8 -*-
"""브이월드 3D 조감 사진을 규칙대로 찍는다.

브이월드 3D 지도 API(WebGL) 를 띄운 작은 페이지를 localhost 에서 열고, 창을 띄우지 않는
크롬(헤드리스)으로 찍는다. 페이지 안의 뷰어(ws3d.viewer, Cesium 계열)에 지형 높이를 묻고
카메라를 직접 놓는다.

규칙(설정 shot3d 절):
  - 대지 경계 전체의 가운데를 화면 정중앙에 둔다. 높이 기준은 그 자리의 지형 높이.
  - 대지 전체(외접원)가 화면 세로 시야에 여유를 두고 들어가는 거리.
  - 동·서·남·북에서 대지 쪽을 보거나 대지 기준 대각선을 사용한다.
  - 대지 경계를 빨간 선으로 올린다(건물에 가려도 보이게).
"""
import os, json, math, time, base64, socket, threading, subprocess, functools, http.server, urllib.request
import tempfile, shutil

CHROME = [os.path.join(os.environ[key], exe)
          for exe, roots in [(r'Google\Chrome\Application\chrome.exe', ('ProgramFiles','ProgramFiles(x86)','LOCALAPPDATA')),
                             (r'Microsoft\Edge\Application\msedge.exe', ('ProgramFiles(x86)','ProgramFiles'))]
          for key in roots if os.environ.get(key)]
WIND = ['북', '북동', '동', '남동', '남', '남서', '서', '북서']


def browser():
    for p in CHROME:
        if p and os.path.exists(p):
            return p
    return None


def wind(bearing):
    """방위각(북 0, 시계방향) → 8방위 이름"""
    return WIND[int(((bearing % 360) + 22.5) // 45) % 8]


def headings(axis_deg, mode='diagonal'):
    """대지 긴 변의 방향(수학 각도, 동쪽 0·반시계)에서 카메라가 '바라보는' 방위각 4개.

    diagonal: 긴 변에 45° · cardinal: 긴 변과 나란히/수직(대지 기준 정면 4방향)
    """
    if mode == 'compass':
        # Camera position is opposite the viewing azimuth, in east/west/south/north order.
        return [270, 90, 0, 180]
    off = 45 if mode == 'diagonal' else 0
    out = []
    for k in range(4):
        look_math = axis_deg + off + 90 * k
        out.append((90 - look_math) % 360)          # 수학 각도 → 방위각
    return out


class _Tab:
    def __init__(self, ws_url):
        import websocket
        self.ws = websocket.create_connection(ws_url, timeout=120, suppress_origin=True)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({'id': self.n, 'method': method, 'params': params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get('id') == self.n:
                if 'error' in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get('result', {})

    def js(self, expr):
        r = self.call('Runtime.evaluate', expression=expr, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in r:
            raise RuntimeError('JS: ' + json.dumps(r['exceptionDetails'], ensure_ascii=False)[:500])
        return r.get('result', {}).get('value')


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


PAGE = '''<!doctype html><html><head><meta charset="utf-8">
<style>html,body,#vmap{{margin:0;width:100%;height:100%;overflow:hidden;background:#000}}</style>
<script src="https://map.vworld.kr/js/webglMapInit.js.do?version=2.0&apiKey={key}&domain={dom}"></script>
</head><body><div id="vmap"></div><script>
var cam = new vw.CameraPosition(new vw.CoordZ({lon}, {lat}, 1500), new vw.Direction(0, -60, 0));
var opt = new vw.MapOptions(vw.BasemapType.PHOTO, "", vw.DensityType.FULL, vw.DensityType.BASIC, false, cam, cam);
var map3d = new vw.Map("vmap", opt);
</script></body></html>'''

# 카메라를 놓고 경계선을 올리는 스크립트. 값은 파이썬에서 채운다.
SETUP = '''(function(){
  var v = ws3d.viewer, K = ws3d.common, D = Math.PI / 180;
  var rings = %(rings)s, c = %(center)s;
  var gh = function(lon, lat){ var h = v.scene.globe.getHeight(new K.Cartographic(lon*D, lat*D, 0)); return (h === undefined) ? null : h; };
  var h0 = gh(c[0], c[1]);
  if (h0 === null) return {ok:false, why:'no ground height yet'};
  // 경계선: 꼭짓점마다 지형 높이 + 1.5 m. 건물에 가려도 보이게 depthFail 도 빨강.
  if (window.__site) window.__site.forEach(function(e){ v.entities.remove(e); });
  window.__site = [];
  rings.forEach(function(ring){
    var pos = [];
    for (var i = 0; i < ring.length; i++) {
      var h = gh(ring[i][0], ring[i][1]); if (h === null) h = h0;
      pos.push(K.Cartesian3.fromDegrees(ring[i][0], ring[i][1], h + 1.5));
    }
    window.__site.push(v.entities.add({polyline:{positions:pos, width:%(lw)s, material:K.Color.RED,
                                      depthFailMaterial:K.Color.RED.withAlpha(0.6)}}));
  });
  var f = v.camera.frustum, asp = v.canvas.clientWidth / v.canvas.clientHeight;
  var fovy = (f.fovy !== undefined) ? f.fovy : (asp > 1 ? 2*Math.atan(Math.tan(f.fov/2)/asp) : f.fov);
  var range = %(radius)s * %(margin)s / Math.sin(fovy / 2);
  var tgt = K.Cartesian3.fromDegrees(c[0], c[1], h0 + %(lift)s);
  v.camera.lookAt(tgt, new K.HeadingPitchRange(%(heading)s * D, %(pitch)s * D, range));
  v.camera.lookAtTransform(K.Matrix4.IDENTITY);
  // 제공기관의 로고와 안내문은 그대로 둔다.
  return {ok:true, ground:h0, range:range, fovy:fovy/D};
})()'''


def capture(sites_ll, center_ll, out_dir, key, domain, heads, pitch=-45.0, size=(1600, 1000),
            margin=1.25, lift=10.0, line_w=5, wait_max=120, stem='3D', log=print):
    """sites_ll: [[(lon,lat),...], ...] 대지 경계(경위도) · center_ll: (lon, lat) 화면 가운데
    heads: 카메라가 바라보는 방위각 목록. 돌려주는 것: [(파일, 바라보는 방위, 카메라 위치 방위이름)]"""
    exe = browser()
    if not exe:
        raise RuntimeError('크롬이나 엣지를 찾지 못했습니다.')
    lon0, lat0 = center_ll
    kx = 111320.0 * math.cos(math.radians(lat0))
    radius = max(math.hypot((x - lon0) * kx, (y - lat0) * 110540.0) for r in sites_ll for x, y in r)
    tmp = tempfile.mkdtemp(prefix='jijeokdo3d_')
    import secrets
    from urllib.parse import quote
    from .preferences import public_env
    route='/'+secrets.token_hex(24)
    data=PAGE.format(key=quote(key,safe=''), dom=quote(domain.rstrip('/'),safe=':/'),
                     lon=lon0,lat=lat0-0.01).encode('utf8')
    class Page(http.server.BaseHTTPRequestHandler):
        def log_message(self,*a):
            pass
        def do_GET(self):
            if self.path!=route:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),Page)
    port,dport=srv.server_port,_free_port()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    proc = subprocess.Popen([exe, '--headless=new', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
                             '--ignore-gpu-blocklist', '--hide-scrollbars', '--no-first-run',
                             f'--remote-debugging-port={dport}',
                             f'--user-data-dir={os.path.join(tmp, "prof")}',
                             f'--window-size={size[0]},{size[1]}', 'about:blank'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,env=public_env())
    out = []
    T = None
    try:
        page = None
        for _ in range(100):
            try:
                ps = [t for t in json.load(urllib.request.urlopen(f'http://127.0.0.1:{dport}/json'))
                      if t.get('type') == 'page']
                if ps:
                    page = ps[0]
                    break
            except Exception:
                pass
            time.sleep(0.2)
        if not page:
            raise RuntimeError('헤드리스 브라우저가 열리지 않았습니다.')
        T = _Tab(page['webSocketDebuggerUrl'])
        T.call('Emulation.setDeviceMetricsOverride', width=size[0], height=size[1], deviceScaleFactor=1,
               mobile=False)
        T.call('Page.navigate', url=f'http://localhost:{port}{route}')
        t0 = time.time()
        while time.time() - t0 < 60:              # 뷰어가 생길 때까지
            time.sleep(1)
            try:
                if T.js("typeof ws3d!=='undefined' && !!ws3d.viewer && !!ws3d.viewer.scene"):
                    break
            except Exception:
                pass
        else:
            raise RuntimeError('브이월드 3D 뷰어가 뜨지 않았습니다(인증키에 3D 지도 API가 켜져 있는지 확인).')
        ring_js = json.dumps([[list(p) for p in r] for r in sites_ll])
        for hd in heads:
            res = None
            # 지형 높이는 그 자리 타일이 내려와야 나온다. 처음엔 위에서 보고 기다린다.
            for _ in range(40):
                res = T.js(_setup(ring_js, lon0, lat0, line_w, radius, margin, lift, hd, pitch))
                if res and res.get('ok'):
                    break
                time.sleep(1.5)
            if not res or not res.get('ok'):
                raise RuntimeError(f'지형 높이를 받지 못했습니다: {res}')
            _wait_loaded(T, wait_max)
            # 카메라를 놓은 뒤 더 가까운 타일이 다시 내려온다. 한 번 더 놓고 기다린다(높이 갱신).
            res = T.js(_setup(ring_js, lon0, lat0, line_w, radius, margin, lift, hd, pitch))
            _wait_loaded(T, wait_max)
            png = base64.b64decode(T.call('Page.captureScreenshot', format='png')['data'])
            from_dir = wind(hd + 180)
            fn = os.path.join(out_dir, f'{stem}_{from_dir}쪽에서.png')
            open(fn, 'wb').write(png)
            log(f"  3D {from_dir}쪽에서: 바라보는 방위 {hd:.0f}° · 기울기 {pitch:.0f}° · 거리 {res['range']:,.0f} m · "
                f"지형 {res['ground']:.1f} m")
            out.append((fn, hd, from_dir))
    finally:
        if T is not None:
            try:
                T.ws.close()
            except Exception:
                pass
        proc.terminate()
        srv.shutdown()
        srv.server_close()
        try:
            proc.wait(10)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def _setup(ring_js, lon0, lat0, lw, radius, margin, lift, hd, pitch):
    return SETUP % dict(rings=ring_js, center=json.dumps([lon0, lat0]), lw=lw, radius=radius,
                        margin=margin, lift=lift, heading=hd, pitch=pitch)


def _wait_loaded(T, wait_max):
    """지형 타일과 건물(3D 타일)이 다 내려올 때까지. 연속 4번(약 4초) 다 내려와 있으면 끝."""
    t0, ok = time.time(), 0
    time.sleep(3)
    while time.time() - t0 < wait_max:
        done = T.js('''(function(){var s=ws3d.viewer.scene, g=s.globe.tilesLoaded, t=true;
            var p=s.primitives; for (var i=0;i<p.length;i++){var q=p.get(i);
              if (q && q.tilesLoaded===false) t=false;
              if (q && q._primitives){ for (var j=0;j<q._primitives.length;j++){var r=q._primitives[j]; if(r && r.tilesLoaded===false) t=false;} } }
            return g && t;})()''')
        ok = ok + 1 if done else 0
        if ok >= 4:
            break
        time.sleep(1)
    time.sleep(2)

"""Bridge the registered VWorld viewer and the existing protected building workflow."""
import json
import math
import threading
import webbrowser

from pyproj import Transformer

from . import vworld_view

_CREDIT = '© 브이월드 · 공간정보 오픈플랫폼 3D 지도 (www.vworld.kr)'
_FOCUS_M = 400  # Larger camera heights can suppress ordinary low-rise buildings.


def _location(model):
    try:
        x, y, z = map(float, model['origin'][:3])
        radius = float(model.get('radius') or 0)
        if not radius:
            radius = max(math.hypot(*map(float, point[:2])) for point in model['nodes'])
        projection = Transformer.from_crs(5186, 4326, always_xy=True)
        lon, lat = projection.transform(x, y)
        if (not 123 <= lon <= 133 or not 32 <= lat <= 40 or not math.isfinite(z)
                or not 0 < radius <= 10000):
            raise ValueError
        return lon, lat, radius, projection
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        raise ValueError('대지 모델의 EPSG:5186 원점과 범위를 확인하세요.') from None


def _held(reason):
    return dict(version=1, sourceType='vworld', status='held', count=0, items=[],
                sha256='', reason=reason, credit=_CREDIT, warnings=[])


def prepare(model, env):
    """Only for approved use. Never return tile bodies, browser state or credentials."""
    if not model.get('buildings'):
        return _held('기존 주변 건물이 없어 대조를 생략했습니다.')
    try:
        lon, lat, radius, _ = _location(model)
    except ValueError as exc:
        return _held(str(exc))
    try:
        import DracoPy  # noqa: F401  Check before starting a browser.
        from . import vworld_geometry
    except (ImportError, OSError):
        return _held('3D 건물 해석 모듈이 없습니다. python -m pip install DracoPy==2.2.0 설치를 확인하세요.')
    try:
        focus = min(radius, _FOCUS_M)
        tiles = vworld_view.capture(lon, lat, focus, env, elevation=float(model['origin'][2]))
        if not tiles:
            return _held('현재 시야에서 브이월드 3D 건물 자료를 확인할 수 없습니다.')
        result = vworld_geometry.prepare(model, tiles)
        result.update(sourceType='vworld', credit=_CREDIT, visibleTiles=len(tiles), focusM=focus)
        if radius > focus:
            result.setdefault('warnings', []).append(
                f'대지 중심 {focus}m 기준으로 확대한 한 화면의 건물만 대조했습니다. 미수신 구간은 기존 건물을 유지합니다.')
        return result
    except vworld_view.ViewerError as exc:
        return _held(str(exc))
    except Exception:
        # Network/driver exceptions can include the full initialization URL.
        return _held('브이월드 3D 응답을 처리하지 못했습니다. 미리보기와 환경 점검을 확인하세요.')


def _boundary(model, projection):
    x, y = map(float, model['origin'][:2])
    rings = []
    for ring in model.get('site') or ():
        coords = []
        for pt in ring:
            dx, dy = map(float, pt[:2])
            if not math.hypot(dx, dy) <= 10000:
                raise ValueError
            coords.append(projection.transform(x + dx, y + dy))
        if len(coords) >= 3:
            if coords[0] != coords[-1]:
                coords.append(coords[0])
            rings.append(coords)
    return rings


def _preview_html(model, env):
    lon, lat, radius, projection = _location(model)
    html = vworld_view.viewer_page(lon, lat, radius, env, elevation=float(model['origin'][2])).decode('utf-8')
    parameters = json.dumps([lon, lat, radius, float(model['origin'][2]), _boundary(model, projection), _FOCUS_M],
                            allow_nan=False, separators=(',', ':'))
    ui = _PANEL.replace('__LOCATION__', parameters)
    return (html.replace('</body>', ui + '</body>') if '</body>' in html else html + ui).encode('utf-8')


def preview(model, env):
    """Hand off a single in-memory page to the user's browser, without exporting geometry."""
    try:
        html = _preview_html(model, env)
        loaded = threading.Event()
        with vworld_view.local_page(html, loaded=loaded) as url:
            if webbrowser.open(url, new=2) and loaded.wait(25):
                return
    except vworld_view.ViewerError:
        raise
    except Exception:
        raise ValueError('브이월드 3D 미리보기를 시작하지 못했습니다. 대지 원점과 등록 설정을 확인하세요.') from None
    raise ValueError('기본 브라우저에서 3D 미리보기를 열지 못했습니다. 다시 시도하세요.')


_PANEL = """
<style>
#kv-view{position:fixed;z-index:100000;top:14px;left:50%;transform:translateX(-50%);box-sizing:border-box;
 width:max-content;max-width:96vw;padding:12px 16px;background:#122637f5;color:#fff;border-radius:12px;
 box-shadow:0 6px 24px #06131f42;font:14px/1.5 'Malgun Gothic',sans-serif}
#kv-view header,#kv-view nav{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
#kv-view header{justify-content:space-between;margin:0 0 9px}
#kv-view small{color:#c6d6e1;font-size:12px}
#kv-view button{font:inherit;color:#fff;cursor:pointer;background:#284355;border:1px solid #537083;
 border-radius:7px;padding:5px 11px}
#kv-view button:disabled{opacity:.6;cursor:wait}
#kv-view button:hover,#kv-view button[aria-pressed=true]{color:#072432;background:#7fe2da}
#kv-view [data-edge]::before{content:'━ ';color:#ff5d41}
#kv-view output{display:block;margin-top:7px;font-size:12px;color:#c9d8e3}
</style>
<section id="kv-view" aria-label="주변 건물 3D 미리보기">
<header><strong>주변 건물 3D</strong><small id="kv-radius"></small><small>지적도 및 대지 생성 · © 브이월드</small></header>
<nav><button disabled>수직</button><button disabled>남쪽에서</button><button disabled>동쪽에서</button>
<button disabled data-edge aria-pressed="true">대지 경계</button><button disabled hidden>근경</button></nav>
<output>3D 지도 연결 중…</output>
</section>
<script>
(() => {
 const [lon,lat,radius,elevation,rings,focus]=__LOCATION__;
 document.title='지적도 및 대지 생성 · 주변 건물 3D 미리보기';
 const panel=document.querySelector('#kv-view'), info=panel.querySelector('output');
 const buttons=panel.querySelectorAll('button'), edge=buttons[3];
 panel.querySelector('#kv-radius').textContent='중심에서 '+Math.round(radius).toLocaleString()+' m';
 const started=Date.now();
 const timer=setInterval(()=>{
   if (Date.now()-started>45000) {
     info.textContent='3D 지도를 열 수 없습니다. 키와 등록 도메인, 네트워크 연결을 확인하세요.';
     clearInterval(timer); return;
   }
   const v=window.ws3d?.viewer, K=window.Cesium || window.ws3d?.common;
   if (!v?.scene || !K?.Cartesian3 || !v.entities) return;
   const pos=v.camera.positionCartographic;
   if (Date.now()-started<12000 && (!pos || Math.abs(K.Math.toDegrees(pos.latitude)-lat)>.0001 ||
       Math.abs(K.Math.toDegrees(pos.longitude)-lon)>.0001)) return;
   clearInterval(timer);
   try {
     const lines=rings.map(ring=>v.entities.add({polyline:{
       positions:ring.map(([a,b])=>K.Cartesian3.fromDegrees(a,b,elevation+1)),
       width:4,material:K.Color.TOMATO,depthFailMaterial:K.Color.TOMATO.withAlpha(.75)
     }}));
     edge.disabled=false;edge.hidden=!lines.length;
     edge.onclick=()=>{const show=edge.getAttribute('aria-pressed')!=='true';
       lines.forEach(e=>e.show=show); edge.setAttribute('aria-pressed',String(show));v.scene.requestRender();};
     function aim(heading,pitch,extent=radius){
       const center=K.Cartesian3.fromDegrees(lon,lat,elevation);
       const f=v.camera.frustum, distance=extent*1.12/Math.sin(Math.min(f.fov,f.fovy)/2);
       v.camera.lookAt(center,new K.HeadingPitchRange(heading*Math.PI/180,pitch*Math.PI/180,distance));
       v.camera.lookAtTransform(K.Matrix4.IDENTITY);v.scene.requestRender();
     }
     [[0,-90],[0,-36],[-90,-36]].forEach(([h,p],i)=>{
       buttons[i].disabled=false;buttons[i].onclick=()=>aim(h,p);
     });
     if (radius>focus) {
       buttons[4].hidden=false;buttons[4].disabled=false;buttons[4].onclick=()=>aim(0,-36,focus);
     }
     aim(0,-36);
     info.textContent='휠로 확대 · 드래그로 이동 · 이 화면에서는 형상을 저장하지 않습니다.';
   } catch {info.textContent='지도 조작 도구를 열 수 없습니다. 브이월드 연결을 확인하세요.';}
 },300);
})();
</script>
"""

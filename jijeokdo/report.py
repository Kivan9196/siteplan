# -*- coding: utf-8 -*-
"""사용 자료 리포트(HTML)."""
import os, json, datetime
from .core import ZONE_NAME, FACIL_NAME


def _mt(p):
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime('%Y-%m-%d %H:%M')
    except Exception:
        return '?'


def build(out_dir, meta, cfg, r):
    shp = meta.get('shp', {})
    lat, lon = r['center']
    sb = r.get('setback')
    clearance = (f"건축선 {sb[0]}m / 인접대지경계선 {sb[1]}m · 공지선 안쪽 면적 {r['xr_area']:,.2f} m²"
                 if sb and r.get('xr_area') is not None else '확인 필요 (공지선 생략)')
    rows = ''.join(
        f"<tr><td>{x['name']}</td><td>{x['deg']:+.3f}°</td><td>{x['w']:.1f} × {x['h']:.1f} m</td>"
        f"<td>{('1/' + str(x['scale'])) if x['scale'] else '안 들어감'}</td>"
        f"<td>{'' if not x['occ'] else f'{x[chr(39)+chr(111)+chr(99)+chr(99)+chr(39)][0]:.0f}% × {x[chr(39)+chr(111)+chr(99)+chr(99)+chr(39)][1]:.0f}%'}</td></tr>"
        if False else
        f"<tr><td>{x['name']}</td><td>{x['deg']:+.3f}°</td><td>{x['w']:.1f} × {x['h']:.1f} m</td>"
        f"<td>{('1/' + str(x['scale'])) if x['scale'] else '안 들어감'}</td>"
        f"<td>{'' if not x['occ'] else '%.0f%% × %.0f%%' % x['occ']}</td></tr>"
        for x in r['rows'])
    src = ''.join(
        f"<tr><td>{k}</td><td><code>{os.path.basename(v)}</code></td>"
        f"<td><b>{os.path.basename(v).rsplit('_', 1)[-1].replace('.shp', '')}</b></td>"
        f"<td>{_mt(v)}</td></tr>" for k, v in shp.items())
    ev = ''
    if r['elev']:
        ev = ('<table><tr><th>#</th><th>위도</th><th>경도</th><th>수치지형도 참고 EL</th></tr>'
              + ''.join(f"<tr><td>{i}</td><td>{e['lat']}</td><td>{e['lon']}</td><td>{e['el']}</td></tr>"
                        for i, e in enumerate(r['elev'][:12], 1)) + '</table>')
    from html import escape
    from .summary import fields
    details = fields(r.get('summary', []))
    eum_html = '<table>' + ''.join(
        f'<tr><th>{escape(k or "비고")}</th><td>{escape(v)}</td></tr>'
        for k, v in details) + '</table>'
    html = f"""<!doctype html><meta charset="utf-8"><title>지적도 및 대지 생성 자료 리포트</title>
<style>body{{font-family:'Malgun Gothic',sans-serif;max-width:900px;margin:40px auto;padding:0 20px;line-height:1.7;color:#222}}
h1{{border-bottom:3px solid #333;padding-bottom:8px}} h2{{margin-top:34px;border-left:5px solid #666;padding-left:10px}}
table{{border-collapse:collapse;width:100%;margin:10px 0}} th,td{{border:1px solid #ccc;padding:6px 9px;font-size:14px;text-align:left}}
th{{background:#f0f0f0}} .warn{{background:#fff4e5;border-left:5px solid #e8a33d;padding:12px 16px;margin:14px 0}}
.ok{{background:#eaf5ea;border-left:5px solid #4a9a4a;padding:12px 16px;margin:14px 0}}
code{{background:#f4f4f4;padding:1px 5px;border-radius:3px}}</style>
<h1>지적도 및 대지 생성 — 사용 자료 리포트</h1>
<p>{r['project']} · 생성 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} · 산출물 <code>{r['stem']}.dwg</code></p>

<h2>1. 사용한 자료</h2>
<table><tr><th>구분</th><th>파일</th><th>기준 연월</th><th>파일 날짜</th></tr>{src}</table>
<div class="warn"><b>최신성은 사람이 확인하십시오.</b> 파일명 끝이 자료 기준 연월입니다.
이 도구는 받은 파일을 그대로 썼다는 기록만 남깁니다.</div>

<h2>2. 대지</h2>
<table>
<tr><th>대지 면적</th><td>{r['site_area']:,.1f} m²</td></tr>
<tr><th>대지안의 공지</th><td>{clearance}</td></tr>
<tr><th>도곽 안 필지</th><td>{r['inside']['필지']}개 (대지 내부 {r['inside']['삭제']}개 삭제, {r['inside']['절단']}개 절단)</td></tr>
<tr><th>도로 해치</th><td>덩어리 {r['inside']['도로덩어리']}개 · 구멍 {r['inside']['구멍']}개 · 해치 1개</td></tr>
<tr><th>대지 위 계획시설</th><td>{r['inside']['계획시설']}개 — 해치하지 않고 선만</td></tr>
<tr><th>도로폭 주기</th><td>{r['wl']}개 (블록 밖)</td></tr>
</table>

<h2>3. 축척·회전</h2>
<table><tr><th>후보</th><th>회전</th><th>필요 범위</th><th>축척</th><th>점유율</th></tr>{rows}</table>
<div class="ok">채택: <b>{r['rot_name']}</b> · 회전 <b>{r['rot']:+.3f}°</b> ·
기하 <b>1/{r['scale']}</b> · 출력({cfg['scale']['print_basis']}) <b>1/{r['scale'] * 2}</b><br>
기준: 대지 + 사방 접한 도로(대지 밖 {cfg['scale']['road_show_m']:.0f}m까지)가 도곽에 들어가는 가장 큰 축척.
같은 축척이면 {'긴 직선변 정렬' if cfg['scale']['rotate_pref'] == 'edge_align' else '정북'} 우선.</div>

<h2>4. 토지이용계획 상세</h2>{eum_html}
<div class="warn">건폐율과 용적률은 용도지역별 일반 기준입니다. 복수 용도지역, 지구단위계획, 건축물 용도별 예외 및 최신 조례는 별도 확인이 필요합니다. 시행령 범위는 참고용입니다.</div>

<h2>5. 대지 표고</h2>
<p><b>도면에 레벨을 넣지 않았습니다.</b> 브이월드 지형 절대고도로 직접 찍어 DWG에 넣으십시오.</p>
<div class="ok"><b>대지 중심</b> 위도 <b>{lat:.7f}</b> · 경도 <b>{lon:.7f}</b><br>
<a href="https://map.vworld.kr/map/maps.do" target="_blank">브이월드 지도</a> ·
<a href="https://eum.go.kr/web/am/amMain.jsp" target="_blank">토지이음</a> ·
<a href="https://map.ngii.go.kr/mn/mainPage.do" target="_blank">국토정보플랫폼</a> ·
<a href="https://map.naver.com/" target="_blank">네이버 지도</a></div>
{ev}
<div class="warn">브이월드 3D DEM API는 폐쇄돼 자동 조회가 불가능합니다(2D데이터·WFS·지오코더는 정상).
수치지형도 보간값은 표고점 대조 기준 <b>평균 오차 1.1m, 최대 2.5m</b>입니다.
어느 값이든 <b>현황측량 전 참고값</b>이며 FL 확정에 쓸 수 없습니다.</div>
"""
    p = os.path.join(out_dir, r['stem'] + '_report.html')
    with open(p, 'w', encoding='utf-8') as output:
        output.write(html)
    return p

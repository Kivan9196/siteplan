"""Fixed nationwide checks through the production Python path for ④ site modeling."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .. import __version__


REPORT = '검증결과.json'
UPSTREAM_NOTICE = '브이월드조회보류.json'
RADIUS = 225
WINDOW = 22
SITES = (
    ('urban','도심','대전 둔산동 시청 주변',127.3848,36.3504),
    ('coast','해안','포항 두호동 영일대 해안',129.3775,36.0541),
    ('river','하천','진주 남강 진주성 주변',128.0815,35.1881),
    ('mountain','산지','평창 대관령면 횡계리',128.7038,37.6758),
    ('rural','농촌','홍성 홍동면 운월리',126.6898,36.5584),
    ('structure','입체교통','서울 한남나들목 방향 도로망',127.0061,37.5334),
    ('urban','도심','대구 범어동 교차로권',128.6263,35.8592),
    ('coast','해안','인천 북성동 월미도 주변',126.6001,37.4752),
    ('river','하천','대전 갑천 둔산 방향',127.3672,36.3695),
    ('mountain','산지','속초 설악동 저지대',128.5125,38.1690),
    ('rural','농촌','김제 금산면 소재지 주변',127.0014,35.7198),
    ('structure','입체교통','서울 잠실 종합운동장 서쪽 도로망',127.0770,37.5147),
    ('urban','도심','광주 상무지구 중심부',126.8540,35.1512),
    ('coast','해안','여수 중앙동 항만 배후',127.7368,34.7358),
    ('river','하천','광주 영산강 임동 방향',126.8200,35.1714),
    ('mountain','산지','산지 표본 중부 내륙',128.4500,37.5500),
    ('rural','농촌','이천 백사면 소재지 주변',127.4890,37.3430),
    ('structure','입체교통','부산 원동나들목 방향 도로망',129.1208,35.1880),
    ('urban','도심','수원 인계동 시청 주변',127.0287,37.2635),
    ('coast','해안','속초 동명항 배후',128.6009,38.2115),
    ('river','하천','부산 낙동강 대저 방면',128.9680,35.1950),
    ('mountain','산지','단양 영춘면 온달 주변',128.4861,37.0280),
    ('rural','농촌','의성 안계면 소재지 주변',128.4377,36.3859),
    ('structure','입체교통','인천 남동나들목 방향 도로망',126.7278,37.4418),
    ('urban','도심','청주 성안동 도심권',127.4891,36.6356),
    ('coast','해안','목포 북항 배후',126.3684,34.8154),
    ('river','하천','원주 원주천 중앙동 방향',127.9515,37.3480),
    ('mountain','산지','산청 시천면 중산리 방향',127.7537,35.2933),
    ('rural','농촌','해남 산이면 간척농경지',126.4490,34.7194),
    ('structure','입체교통','대전 유성나들목 방향 도로망',127.3267,36.3638),
)
SUPPLEMENTS = (
    ('coast-extra-01','해안','여수 중앙동 이순신광장 북쪽',127.736736,34.739552,
     'https://www.yeosu.go.kr/tour/information/trafficinfo/public_parking?idx=6982&mode=view'),
    ('coast-extra-02','해안','속초 동명항 배후 · 응답 장애 후 재대조',128.6009,38.2115,None),
    ('structure-extra-01','입체교통','서울 청담대교 북단 방향 도로망',127.0668,37.5311,
     'https://mapcarta.com/29276222'),
)
LIMITS = ['고정 좌표 주변 22×22m 합성 대지 · 실제 사업대지 및 지적 경계 인수 시험은 별도',
          '표본 지명은 탐색 위치이며 현장 계측을 통한 형상·교량 귀속 정답은 없음',
          '서버 정상 0건은 카탈로그/이 좌표 범위의 응답이며 현장 부재를 뜻하지 않음',
          '광역 DSM은 현황 조감용이며 절성토·계획고·실측 검증 대상에서 제외']


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _stamp():
    return datetime.now().strftime('%Y%m%d_%H%M%S_%f')


def _write(path, values):
    with NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as file:
        temporary = Path(file.name)
        json.dump(values, file, ensure_ascii=False, allow_nan=False, indent=2)
        file.write('\n')
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _roster():
    indices = Counter()
    rows = []
    for key, kind, label, lon, lat in SITES:
        indices[key] += 1
        rows.append(dict(id=f'{key}-{indices[key]:02}', kind=kind, label=label, lon=lon, lat=lat, radius=RADIUS,
                         state='pending', fieldStatus='unverified', sketchupStatus='unverified', limits=list(LIMITS)))
    return rows


def _metrics(model, spec):
    street = model.get('streets') or {}
    stats = street.get('stats') or {}
    detail = model.get('detail') or {}
    hydro = model.get('hydro') or {}
    support = model.get('supports') or {}
    grading = model.get('grading') or {}
    site_area = model.get('siteArea')
    return dict(siteArea=site_area, siteAreaDelta=round(abs(site_area-WINDOW**2), 7) if site_area is not None else None,
                extractedArea=grading.get('area'), parcels=len(model.get('parcels') or ()),
                queriedParcels=(model.get('layers') or [None,None,None])[0],
                queriedBuildings=(model.get('layers') or [None,None,None])[1],
                queriedAddresses=(model.get('layers') or [None,None,None])[2],
                buildings=len(model.get('buildings') or ()), terrainFaces=len(model.get('triangles') or ()),
                waterBodies=len(hydro.get('surfaces') or ()), waterArea=round(sum(row.get('area') or 0 for row in hydro.get('surfaces', ())), 3),
                waterCandidates=len(hydro.get('candidates') or ()), waterHeld=sum(row.get('status') == 'held' for row in hydro.get('review', ())),
                deckCandidates=len({row['id'] for row in detail.get('deck_sources', ())}),
                deckFaces=len(detail.get('decks') or ()), underpasses=len(model.get('underpasses') or ()),
                supportKinds=dict(Counter(row['kind'] for row in support.get('surfaces', ()))),
                roadSections=len(detail.get('sections') or ()), roadProfiles=len(detail.get('profiles') or ()),
                roadAxisCount=stats.get('centrelines'), crossings=len(street.get('bars_xy') or ()),
                crossingSourceCount=stats.get('crossing_sources'), roadOmittedPaint=stats.get('rejected_paint'),
                buildingOmitted=len(model.get('omitted') or ()), buildingReview=sum(bool(b.get('review')) for b in model.get('buildings', ())),
                buildFlat=model.get('flat'), regional=model.get('regional'), radius=spec['radius'])


def _coverage(kind, metrics, queries, warnings):
    failed = sorted({row['source'] for row in queries if row['state'] == 'failed'})
    missing = []
    if kind in ('해안','하천') and not metrics.get('waterBodies'):
        missing.append('고정 반경 안 채택 수계 0개')
    if kind == '입체교통' and not metrics.get('deckCandidates') and not metrics.get('underpasses'):
        missing.append('고정 반경 안 상판·지하차도 표본 미확보')
    if metrics.get('roadAxisCount') and not metrics.get('crossingSourceCount'):
        missing.append('도로축 응답에 대해 횡단 원본 도형 미확보')
    state = 'partial-source' if failed or any(('조회 미완료' in text and '자료 없음 또는' not in text)
                                  or '일부 누락 가능' in text for text in warnings) else (
        'sparse' if missing else 'inputs-recorded')
    return dict(dataStatus=state,dataGaps=missing,failedSources=failed)


def _files(folder):
    results = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.name not in ('field_result.json', 'source.skp', 'verify.skp'):
            with path.open('rb') as file:
                sha256 = hashlib.file_digest(file, 'sha256').hexdigest()
            results.append(dict(name=path.name, bytes=path.stat().st_size, sha256=sha256))
    return results


def _instrument(reader, entries, source):
    def record(*args, **kwargs):
        started = time.monotonic()
        label = source(*args, **kwargs) if callable(source) else source
        try:
            items = list(reader(*args, **kwargs))
        except Exception as error:
            entries.append(dict(source=label, state='failed', count=None, seconds=round(time.monotonic()-started, 3),
                                error=type(error).__name__))
            raise
        row = dict(source=label, state='ok' if items else 'empty', count=len(items), seconds=round(time.monotonic()-started,3))
        if label == 'lt_c_a3drivewaysection':
            row['roadTypeCounts'] = dict(Counter(str((item.get('properties') or {}).get('roadtype') or '미기록')
                                                for item in items))
        entries.append(row)
        return items
    return record


def _local_caches(root, entries):
    """Use the app's readers, while confining new data caches to the audit root."""
    from . import regional
    import seoul

    own = root/'_자료캐시'
    references = [Path(__file__).resolve().parents[2]]
    app_home = os.environ.get('SITEPLAN_FIELD_REFERENCE_HOME') or os.environ.get('JIJEOK_HOME')
    if app_home:
        references.insert(0, Path(app_home))
    elif root.parent.parent.name == '검증':
        references.insert(0, root.parents[2])
    os.environ['JIJEOK_HOME'] = str(own)
    original_tile = regional.tile
    archive = seoul.archive

    def tile(lon, lat, directory):
        name = f'Copernicus_DSM_COG_10_N{lat:02}_00_E{lon:03}_00_DEM.tif'
        target = directory/name
        cached = target.is_file()
        if not cached:
            for source_root in references:
                source = source_root/'cache'/'GLO30'/name
                if source.is_file() and source.stat().st_size:
                    directory.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
                    cached = True
                    break
        start = time.monotonic()
        try:
            return original_tile(lon, lat, directory)
        finally:
            entries.append(dict(source='Copernicus GLO-30', state=('cache' if cached else 'ok') if target.exists() else 'failed',
                                count=int(target.exists()), tile=f'N{lat:02}E{lon:03}', seconds=round(time.monotonic()-start,3)))

    def seoul_archive():
        start = time.monotonic()
        for directory in [own, *references]:
            for group in ('_지형자료',):
                source = directory/'작업'/group/'seoul_OA22241'/'seoul2.zip'
                if source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == seoul.CHECKSUM:
                    entries.append(dict(source='서울시 OA-22241', state='cache', count=1, seconds=round(time.monotonic()-start,3)))
                    return source
        try:
            source = archive()
        except Exception:
            entries.append(dict(source='서울시 OA-22241', state='failed', count=None, seconds=round(time.monotonic()-start,3)))
            raise
        entries.append(dict(source='서울시 OA-22241', state='ok', count=1, seconds=round(time.monotonic()-start,3)))
        return source

    regional.tile = tile
    seoul.archive = seoul_archive


def _upstream_notice(root):
    path = root/UPSTREAM_NOTICE
    if path.is_file():
        return json.loads(path.read_bytes())
    return {}


def _probe_upstream(env):
    import requests

    params = dict(service='data', request='GetFeature', version='2.0', data='LP_PA_CBND_BUBUN', format='json',
                  key=env['VWORLD_API_KEY'], domain=env.get('VWORLD_DOMAIN','http://localhost'),
                  crs='EPSG:5186', size=1, geomFilter='BOX(200000,550000,200002,550002)')
    try:
        response = requests.get('https://api.vworld.kr/req/data', params=params, timeout=(5,10), allow_redirects=False)
        target = response.headers.get('Location', '')
        code = response.status_code
        payload = response.json() if code == 200 else {}
        available = isinstance(payload, dict) and isinstance(payload.get('response'), dict) and (
            payload['response'].get('status') in ('OK','NOT_FOUND'))
        reason = ('서비스 공지 페이지 리디렉션' if '/notice/serviceNotice.html' in target else
                  '인증 데이터 응답 확인' if available else '정상 지적 조회 응답 미확보')
        return dict(held=not available, httpStatus=code, reason=reason, observed=_now())
    except (requests.RequestException, ValueError):
        return dict(held=True, reason='정상 지적 조회 응답 미확보', observed=_now())


def _execution_notice(root, env):
    notice = _upstream_notice(root)
    if notice.get('held'):
        return notice
    path = root/REPORT
    if not path.is_file():
        return notice
    report = json.loads(path.read_bytes())
    rows = (row for group in ('samples','radiusComparisons','supplementary') for row in report.get(group, ())
            if row.get('finished') and row.get('state') in ('generated','failed'))
    previous = max(rows, key=lambda row:(row['finished'], row.get('path','')), default=None)
    if previous is None or notice.get('observed','') >= previous['finished']:
        return notice
    failed = {layer for query in previous.get('queries', ()) if query.get('state') == 'failed'
              and (layer := str(query.get('source') or '').lower()).startswith(('lp_', 'lt_'))}
    if len(failed) >= 4:
        notice = _probe_upstream(env)
        notice.update(trigger='multiple-vworld-layer-failures', previousSample=previous['id'],
                      failedLayers=sorted(failed))
        _write(root/UPSTREAM_NOTICE, notice)
    return notice


def _deferred(notice):
    return dict(state='deferred', stage='source-gate', dataStatus='upstream-gap',
                warning=notice['reason']+' · 전체 레이어 조회 보류', queries=[], warnings=[],
                upstream=notice, workerVersion=__version__, workerSeconds=0.0)


def _worker(folder, sample):
    from pyproj import Transformer
    from shapely.geometry import box, mapping
    from .extent import extent

    xy = Transformer.from_crs(4326, 5186, always_xy=True).transform(sample['lon'], sample['lat'])
    half = WINDOW / 2
    site = box(xy[0]-half, xy[1]-half, xy[0]+half, xy[1]+half)
    center, bounds = extent(site, sample['radius'], 0)
    spec = dict(center=center, bounds=bounds, org=[int(value)//100*100 for value in center],
                name=sample['label'], radius=sample['radius'], flat=False, allowRegional=True, ramps=True,
                selectedPNU=None, sites=[mapping(site)], off=[])
    _write(folder/'input.json', spec)
    os.environ.update(SITEPLAN_SITE_RUN=str(folder), SITEPLAN_SITE_PYTHON=sys.executable,
                      SITEPLAN_CENTER=json.dumps(center), SITEPLAN_BOUNDS=json.dumps(bounds), SITEPLAN_RADIUS=str(sample['radius']))
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # Same import boundary as run.execute.
    import site_data
    queries = []
    cache_root = next((parent for parent in folder.parents if (parent/REPORT).is_file()), folder.parents[2])
    notice = _upstream_notice(cache_root)
    if notice.get('held'):
        _write(folder/'field_result.json', _deferred(notice))
        return 0
    _local_caches(cache_root, queries)
    site_data.query = _instrument(site_data.query, queries, lambda layer, **options: layer)
    site_data.coastline = _instrument(site_data.coastline, queries, 'lt_l_toisdepcntah')
    started = time.monotonic()
    result = dict(queries=queries, state='failed', warnings=[], workerVersion=__version__, stage='build')
    try:
        import detail
        from . import detail as packaged_detail
        detail.road_features = _instrument(detail.road_features, queries, lambda params, **options: params['typename'])
        packaged_detail.road_features = _instrument(packaged_detail.road_features, queries,
                                                   lambda params, **options: params['typename'])
        from build import build
        from .export_cad import export
        model = build(spec, site)
        hydro = model.get('hydro') or {}
        for entry in hydro.get('sources', ()):
            if 'WorldCover' in entry['source']:
                queries.append(dict(source=entry['source'], state=entry.get('status'), count=entry.get('count'),
                                    tiles=entry.get('tiles', []), pixels=entry.get('pixels')))
        metrics = _metrics(model, spec)
        result.update(source=model.get('source'), metrics=metrics, warnings=model.get('mapWarnings') or [], stage='export')
        export(folder, model)
        result['stage'] = 'verify'
        if not all((folder/name).stat().st_size for name in ('input.json','model.json','ground.png','대지지형_3D.dxf')):
            raise ValueError('필수 Python 결과 파일이 비었습니다.')
        if metrics['siteAreaDelta'] is None or metrics['siteAreaDelta'] > .01:
            raise ValueError('합성 대지 면적 대조 실패')
        if metrics['extractedArea'] is None or abs(metrics['extractedArea'] - WINDOW**2) > .02:
            raise ValueError('추출 지형 면적 대조 실패')
        import ezdxf
        document = ezdxf.readfile(folder/'대지지형_3D.dxf')
        if document.units != 4 or not len(document.modelspace()):
            raise ValueError('DXF mm 단위 또는 모형 공간 대조 실패')
        metrics['dxfUnits'] = document.units
        metrics['dxfEntities'] = len(document.modelspace())
        from . import diagnostic_crossings, pedestrian
        crossing = diagnostic_crossings.analyze(model)
        mobility = pedestrian.analyze(model, crossing)
        metrics.update(crossingEnds=mobility['totals']['ends'], pedestrianReview=mobility['totals']['review'],
                       pedestrianUnknown=mobility['totals']['unknown'], islandComparePairs=mobility['totals']['islandPairs'])
        raw_warnings = model.get('mapWarnings') or []
        result.update(state='generated', stage='verified-python', source=model.get('source'), metrics=metrics,
                      warnings=model.get('mapWarnings') or [],
                      **_coverage(sample['kind'], metrics, queries, raw_warnings),
                      files=_files(folder), hydroReview=hydro.get('review', [])[:30])
    except Exception as error:
        # Exceptions that contain a request URL must never be included in distributable evidence.
        result.update(error=type(error).__name__, warning='생산 빌드 또는 저장 검사 단계 실패')
        allowed = ('합성 대지 면적 대조 실패', '추출 지형 면적 대조 실패', 'DXF mm 단위 또는 모형 공간 대조 실패')
        if isinstance(error, ValueError) and str(error) in allowed:
            result['warning'] = str(error)
        if any(row['source']=='LP_PA_CBND_BUBUN' and row['state']=='empty' for row in queries):
            result['warning'] = '반경 내 필지 조회 0건 · 생산 빌드가 필지 경계 부족으로 중단'
            result['dataStatus'] = 'sparse'
            from .extent import ParcelCoverageError
            if isinstance(error, ParcelCoverageError):
                result.update(warning=str(error),nearestParcelM=error.nearest,suggestedRadiusM=error.suggested)
    result['workerSeconds'] = round(time.monotonic()-started, 3)
    _write(folder/'field_result.json', result)
    return 0 if result['state'] == 'generated' else 1


def _update_report(path, report, seconds):
    count = Counter(row['state'] for row in report['samples'])
    report['summary'] = dict(planned=len(report['samples']), started=len(report['samples'])-count['pending']-count['deferred'],
                             generated=count['generated'], failed=count['failed'], pending=count['pending'], deferred=count['deferred'],
                             running=count['running'], sketchupVerified=sum(row['sketchupStatus']=='verified' for row in report['samples']))
    report['elapsedSeconds'] = round(seconds, 3)
    report['updated'] = _now()
    notice = _upstream_notice(path.parent)
    if notice:
        report['upstream'] = notice
    _write(path, report)


def compare_radius(base, other):
    """Compare source IDs and generated geometry within a common inset model area."""
    from shapely import union_all
    from shapely.geometry import Point, Polygon

    origin, alternate = base['origin'], other['origin']
    if sum((origin[i]-alternate[i])**2 for i in range(2)) > 1.e-8:
        raise ValueError('같은 EPSG:5186 중심을 가진 반경 표본이 필요합니다.')
    core = min(base['radius'], other['radius']) - 40
    if core <= 0:
        raise ValueError('반경 대조 공통 내부 범위가 부족합니다.')
    footprint = Point(0,0).buffer(core, quad_segs=90)

    def buildings(model):
        found = defaultdict(list)
        for row in model.get('buildings', []):
            if not row.get('id') or row.get('clipped') or not row.get('loops'):
                continue
            polygon = Polygon(row['loops'][0], row['loops'][1:])
            if polygon.is_valid and footprint.covers(polygon):
                found[row['id']].append((polygon, row.get('height')))
        return {key:(union_all([row[0] for row in group]), sorted({row[1] for row in group if row[1] is not None}))
                for key,group in found.items()}

    a, b = buildings(base), buildings(other)
    changed, max_delta = [], 0.
    common = a.keys() & b.keys()
    for ident in sorted(common):
        (first, first_h), (second, second_h) = a[ident], b[ident]
        delta = first.hausdorff_distance(second)
        max_delta = max(max_delta, delta)
        if delta > .05 or first_h != second_h:
            changed.append(dict(id=ident, planDeltaM=round(delta,6), heightsBefore=first_h, heightsAfter=second_h))

    def crossings(model):
        result = {}
        for ident, bars in model.get('streets', {}).get('bars_xy', {}).items():
            parts = [Polygon(bar) for bar in bars]
            if parts and all(p.is_valid for p in parts):
                area = union_all(parts)
                if footprint.covers(area):
                    result[ident] = area
        return result

    c, d = crossings(base), crossings(other)
    common_crossings = c.keys() & d.keys()
    delta_crossings = [key for key in sorted(common_crossings) if c[key].hausdorff_distance(d[key]) > .05]

    def water(model):
        faces = model.get('hydro', {}).get('surfaces', [])
        return union_all([Polygon(p['loops'][0], p['loops'][1:]).intersection(footprint)
                          for p in faces if p.get('loops') and p.get('status') == 'accepted'])

    before_water, after_water = water(base), water(other)
    return dict(radiusBefore=base['radius'], radiusAfter=other['radius'], coreRadiusM=core, planReviewToleranceM=.05,
                buildings=dict(before=len(a), after=len(b), common=len(common), beforeOnly=sorted(a.keys()-b.keys()),
                               afterOnly=sorted(b.keys()-a.keys()), changed=changed, maxHausdorffM=round(max_delta,6)),
                crossings=dict(before=len(c), after=len(d), common=len(common_crossings),
                               beforeOnly=sorted(c.keys()-d.keys()), afterOnly=sorted(d.keys()-c.keys()), changed=delta_crossings),
                water=dict(beforeArea=round(before_water.area,4), afterArea=round(after_water.area,4),
                           symmetricDifferenceArea=round(before_water.symmetric_difference(after_water).area,4)),
                scope='작은 반경에서 40m 안쪽, 끝에서 잘린 건물은 제외 · 같은 원본 ID와 생성 형상의 안정성 검사')


def _execute_sample(row, folder, env, timeout, root):
    lap = time.monotonic()
    notice = _execution_notice(root, env)
    if notice.get('held'):
        result = _deferred(notice)
        _write(folder/'field_result.json', result)
        row.update(result, elapsedSeconds=round(time.monotonic()-lap, 3), finished=_now())
        return
    try:
        subprocess.run([sys.executable, '-m', 'jijeokdo.site3d.field_audit', '--worker', str(folder), json.dumps(row)],
                       env={k:v for k,v in env.items() if k.upper()!='VWORLD_API_KEY'},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        result = json.loads((folder/'field_result.json').read_bytes())
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        result = dict(state='failed', error=type(error).__name__, queries=[], warnings=[],
                      warning='실행 제한시간 초과 또는 결과 파일 미확보')
    row.update(result, elapsedSeconds=round(time.monotonic()-lap, 3), finished=_now())


def _compare_samples(args, root, report, update, env):
    prior = {row['id'] for row in report['radiusComparisons'] if row['radius']==args.compare_radius and row['state']=='generated' and row.get('comparisonStatus')!='superseded'}
    def eligible(row):
        return row['state']=='generated' or (
            row['state']=='failed' and args.compare_radius>row['radius'] and
            any(q.get('source')=='LP_PA_CBND_BUBUN' and q.get('state')=='empty'
                for q in row.get('queries',())))
    available = [row for row in report['samples'] if eligible(row) and row['id'] not in prior and
                 (not args.sample or row['id'] in args.sample)]
    for base in available[:args.limit]:
        if base['radius'] == args.compare_radius:
            continue
        alternative = {key:base[key] for key in ('id','kind','label','lon','lat','limits')}
        alternative.update(radius=args.compare_radius, baseRadius=base['radius'], fieldStatus='unverified', sketchupStatus='unverified',
                           started=_now(), state='running')
        folder = root/'반경비교'/base['id']/'대지모델링'/_stamp()
        folder.mkdir(parents=True)
        alternative['path'] = folder.relative_to(root).as_posix()
        report['radiusComparisons'].append(alternative)
        update()
        _execute_sample(alternative, folder, env, args.timeout, root)
        if alternative['state']=='generated' and base['state']=='failed':
            alternative.update(comparisonStatus='recovered',
                               warning='기본 반경 필지 0건 · 확대 범위에서만 생성되어 형상 비교 불가')
        elif alternative['state'] == 'generated':
            try:
                other = json.loads((folder/'model.json').read_bytes())
                original = json.loads((root/base['path']/'model.json').read_bytes())
                alternative['comparison'] = compare_radius(original, other)
            except (OSError,ValueError,KeyError) as error:
                alternative['comparisonStatus'] = 'unverified'
                alternative['comparisonError'] = type(error).__name__
        print(alternative['id'], 'radius', alternative['state'], flush=True)
        update()


def _recheck(root, report, sample_ids):
    import ezdxf
    from . import diagnostic_crossings, pedestrian

    for row in report['samples']:
        if sample_ids and row['id'] not in sample_ids:
            continue
        if row['state'] == 'failed':
            queries = row.get('queries', ())
            if any(q.get('source')=='LP_PA_CBND_BUBUN' and q.get('state')=='empty' for q in queries):
                row.update(dataStatus='sparse', dataGaps=['고정 반경 안 필지 조회 0건 · Python 생성 중단'])
            elif sum(q.get('state')=='failed' for q in queries) >= 4:
                row.update(dataStatus='upstream-gap', dataGaps=['공급자 다수 레이어 연결 실패 · Python 생성 중단'])
            continue
        if row['state'] != 'generated':
            continue
        folder = (root/row['path']).resolve()
        if not folder.is_relative_to(root):
            raise ValueError('검증 범위를 벗어난 현장 산출물 경로입니다.')
        try:
            model_path = folder/'model.json'
            with model_path.open('rb') as stream:
                digest = hashlib.file_digest(stream,'sha256').hexdigest()
            chain = {item['name']:item['sha256'] for item in row.get('files', ())}
            if chain.get('model.json') != digest:
                raise ValueError('모델 파일 지문 변경')
            model = json.loads(model_path.read_bytes())
            dxf_path = folder/'대지지형_3D.dxf'
            with dxf_path.open('rb') as stream:
                dxf_hash = hashlib.file_digest(stream,'sha256').hexdigest()
            if chain.get(dxf_path.name) != dxf_hash:
                raise ValueError('DXF 파일 지문 변경')
            doc = ezdxf.readfile(dxf_path)
            crossing = diagnostic_crossings.analyze(model)
            walking = pedestrian.analyze(model,crossing)
            if doc.units != 4 or not len(doc.modelspace()):
                raise ValueError('DXF 단위 또는 공간 대조 실패')
            row['metrics'].update(dxfUnits=doc.units,dxfEntities=len(doc.modelspace()), crossingEnds=walking['totals']['ends'],
                                  pedestrianReview=walking['totals']['review'], pedestrianUnknown=walking['totals']['unknown'],
                                  islandComparePairs=walking['totals']['islandPairs'])
            row.update(_coverage(row['kind'],row['metrics'],row.get('queries', ()),row.get('warnings', ())))
            row['localRecheck'] = dict(status='verified-python', observed=_now(), modelFingerprint=digest,
                                       scope='저장된 Python 모델 지문·DXF mm 단위 재열기·보행 진단')
        except (OSError, ValueError, ezdxf.DXFError) as error:
            row['localRecheck'] = dict(status='failed', observed=_now(), error=type(error).__name__)


def _run(args):
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root/REPORT
    if path.exists():
        report = json.loads(path.read_bytes())
        old_roster = [(s['id'], s['lon'], s['lat'], s['radius']) for s in report['samples']]
        if old_roster != [(s['id'], s['lon'], s['lat'], s['radius']) for s in _roster()]:
            raise ValueError('고정 표본 정의가 바뀌었습니다. 새 출력 폴더를 사용하세요.')
    else:
        report = dict(version=__version__, runScope='independent-fixed-sites', method='실제 브이월드·표고 조회 → ④ build → DXF',
                      methodLimits=list(LIMITS), samples=_roster(), radiusComparisons=[],
                      notMeasured=dict(inPerson='미측정', manualTime='미측정', performance100x='미측정'))
    if report['version'] != __version__:
        report.setdefault('initialProgramVersion', report['version'])
        for row in report['samples']:
            if row['state'] in ('generated','failed'):
                row.setdefault('workerVersion', '실행 당시 미기록')
        report['version'] = __version__
    refresh=getattr(args,'refresh',False)
    if refresh and (not args.sample or args.recheck or args.compare_radius or args.supplement):
        raise ValueError('새 조회는 --refresh와 --sample을 함께 사용하세요.')
    if args.recheck:
        _recheck(root,report,args.sample)
        _update_report(path,report,report.get('elapsedSeconds',0))
        return 0
    from .. import preferences
    env = dict(os.environ)
    env['VWORLD_API_KEY'] = preferences.current()['key']
    if not env.get('VWORLD_API_KEY'):
        raise ValueError('데이터 설정에서 브이월드 키를 등록하세요.')
    if args.check_upstream:
        notice = _probe_upstream(env)
        _write(root/UPSTREAM_NOTICE, notice)
        print(notice['reason'], flush=True)
        if notice['held']:
            _update_report(path,report,report.get('elapsedSeconds',0))
            return 2
    started = time.monotonic()
    previous_time = report.get('elapsedSeconds', 0)
    def update():
        _update_report(path, report, previous_time+time.monotonic()-started)
    update()
    if args.supplement:
        rows = report.setdefault('supplementary', [])
        done = {r['id'] for r in rows if r['state'] == 'generated'}
        selected = [s for s in SUPPLEMENTS if s[0] not in done and (not args.sample or s[0] in args.sample)]
        for ident,kind,label,lon,lat,source in selected[:args.limit]:
            folder = root/'보충표본'/ident/'대지모델링'/_stamp()
            folder.mkdir(parents=True)
            row = dict(id=ident, kind=kind, label=label, lon=lon, lat=lat, locationSource=source, radius=RADIUS,
                       state='running', fieldStatus='unverified', sketchupStatus='unverified', limits=list(LIMITS),
                       started=_now(), path=folder.relative_to(root).as_posix())
            rows.append(row)
            update()
            _execute_sample(row, folder, env, args.timeout, root)
            print(ident, 'supplement', row['state'], flush=True)
            update()
        return 0
    if args.compare_radius is not None:
        _compare_samples(args, root, report, update, env)
        return 0
    available = [row for row in report['samples'] if (not args.sample or row['id'] in args.sample) and
                 (row['state'] in ('pending','running','deferred') or (args.retry_failed and row['state'] == 'failed') or
                  (refresh and row['state']=='generated'))]
    for row in available[:args.limit]:
        folder = root/row['id']/'대지모델링'/_stamp()
        folder.mkdir(parents=True)
        if row.get('path'):
            observed=tuple(k for k in row if k not in ('id','kind','label','lon','lat','radius','attempts'))
            row.setdefault('attempts', []).append({key:row[key] for key in observed if key in row})
            for key in ('finished','elapsedSeconds','error','warning','queries','metrics','source','dataStatus',
                        'dataGaps','workerVersion','nearestParcelM','suggestedRadiusM','stage','files','warnings',
                        'failedSources','upstream','workerSeconds','recheck','rechecked'):
                row.pop(key,None)
        if refresh:
            row.update(sketchupStatus='unverified',fieldStatus='unverified')
            for comp in report['radiusComparisons']:
                if comp['id']==row['id'] and comp.get('comparisonStatus')!='superseded':
                    comp['comparisonStatus']='superseded'
                    comp['warning']='기준 현장 재조회 전 기록'
        row.update(state='running', started=_now(), path=folder.relative_to(root).as_posix())
        update()
        _execute_sample(row, folder, env, args.timeout, root)
        print(row['id'], row['state'], f"{row['elapsedSeconds']:.2f}s", flush=True)
        update()
    return 0


def main():
    parser = argparse.ArgumentParser(description='고정 전국 표본의 ④ Python 생성 검증')
    parser.add_argument('--output', type=Path)

    parser.add_argument('--limit', type=int, default=30)
    parser.add_argument('--timeout', type=int, default=180)
    parser.add_argument('--sample', action='append')
    parser.add_argument('--compare-radius', type=int)
    parser.add_argument('--supplement', action='store_true')
    parser.add_argument('--recheck', action='store_true', help='네트워크 없이 저장된 Python 모델과 DXF 및 진단만 검사')
    parser.add_argument('--retry-failed', action='store_true')
    parser.add_argument('--refresh',action='store_true',help='지정한 표본의 기존 결과를 보존하고 새 자료로 다시 검사')
    parser.add_argument('--check-upstream', action='store_true', help='브이월드 한 번만 확인한 후 정상일 때만 재개')
    parser.add_argument('--worker', nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    from .. import preferences
    preferences.start()
    if args.worker:
        return _worker(Path(args.worker[0]), json.loads(args.worker[1]))
    if (args.output is None or args.limit < 0 or args.timeout < 1 or
            (args.compare_radius is not None and not 41 <= args.compare_radius <= 1000)):
        parser.error('--output과 양수 제한시간을 확인하세요.')
    try:
        return _run(args)
    except ValueError as error:
        parser.error(str(error))


if __name__ == '__main__':
    raise SystemExit(main())

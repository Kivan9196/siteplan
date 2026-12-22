"""Create an offline report from already recorded independent field-audit results."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re

from .. import __version__

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
RESULT = '검증결과.json'
SKETCHUP_RESULT = 'SketchUp검사.json'
HTML = '전국표본검증.html'
_RUN = re.compile(r'[0-9]{8}_[0-9]{6}_[0-9]{6}(?:_[0-9]+)?')
_STATES = {'pending','running','generated','failed','held','deferred','missing','unverified','verified'}
_GAPS = {'partial','missing','unavailable','error','failed','timeout','truncated',
         '자료 공백','자료 없음','조회 실패','일부 응답','누락'}
_METRICS = {
    'siteArea':'사업대지 면적', 'siteAreaDelta':'대지 면적 차이', 'parcels':'필지',
    'buildings':'건물', 'terrainFaces':'지형 면', 'waterBodies':'수면', 'waterArea':'수면 면적',
    'waterCandidates':'수계 후보', 'deckCandidates':'상판 후보', 'underpasses':'지하차도',
    'roadSections':'차도 단면', 'crossings':'횡단보도', 'buildingOmitted':'제외 건물',
    'skpBytes':'SKP 용량', 'expandedFaces':'배치 전개 면', 'expandedEdges':'배치 전개 선',
    'buildSeconds':'생성·저장 시간', 'reopenSeconds':'재열기 검사 시간',
    'orbitFrames':'회전 프레임 수', 'orbitFrameMs':'회전 1프레임 시간',
    'extractedArea':'추출 지형 면적', 'queriedParcels':'조회 필지', 'queriedBuildings':'조회 건물',
    'queriedAddresses':'조회 주소', 'waterHeld':'수면 표시 보류', 'deckFaces':'상판 면',
    'roadProfiles':'도로 형상 근거', 'roadAxisCount':'도로축', 'crossingSourceCount':'횡단 원본',
    'roadOmittedPaint':'제외 도색', 'buildingReview':'건물 윤곽 검토', 'dxfEntities':'DXF 모형 공간 객체',
    'crossingEnds':'횡단 접속 끝점', 'pedestrianReview':'보행 추가 검토',
    'pedestrianUnknown':'보행 근거 미확인', 'islandComparePairs':'교통섬 비교쌍',
}
_SHA256 = re.compile(r'[0-9a-f]{64}')


def _obj(value):
    return value if isinstance(value,dict) else {}


def _rows(value):
    return value if isinstance(value,list) else []


def _number(value):
    try:
        if type(value) in (int,float) and math.isfinite(value):
            return value
    except OverflowError:
        pass
    return None


def _text(value):
    return value.strip() if isinstance(value,str) else None


def _relative(value):
    raw = _text(value)
    if not raw:
        return None
    path = PureWindowsPath(raw)
    if path.anchor or '..' in path.parts:
        return None
    return path.as_posix()


def _texts(values):
    return [line for item in _rows(values) if (line := _text(item))]


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _query(value):
    row = _obj(value)
    state = _text(row.get('state') or row.get('status')) or 'unknown'
    return dict(source=_text(row.get('source')), state=state,
                count=_count(row.get('count')), seconds=_number(row.get('seconds')),
                evidence=_text(row.get('reason') or row.get('detail')),
                gap=state.lower() in _GAPS)


def _entry(value):
    row = _obj(value)
    key = _text(row.get('id'))
    if not key:
        raise ValueError('표본에 원본 ID가 없습니다.')
    state = _text(row.get('state'))
    lon, lat = _number(row.get('lon')), _number(row.get('lat'))
    if lon is None or lat is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        lon = lat = None
    measured = _obj(row.get('metrics'))
    queries = [_query(item) for item in _rows(row.get('queries')) if isinstance(item,dict)]
    gaps = _texts(row.get('dataGaps'))
    upstream = _obj(row.get('upstream'))
    warning = _text(row.get('warning') or upstream.get('reason'))
    warnings = _texts(row.get('warnings')) + ([warning] if warning else [])
    return dict(id=key, label=_text(row.get('label')) or key, kind=_text(row.get('kind')) or '미분류',
                state=state if state in _STATES else 'unverified',
                fieldStatus=_text(row.get('fieldStatus')) or 'unverified',
                sketchupStatus='unverified', reportedSketchupStatus=_text(row.get('sketchupStatus')),
                lon=lon, lat=lat, radius=_number(row.get('radius')),
                elapsedSeconds=_number(row.get('elapsedSeconds')) if state != 'deferred' else None,
                started=_text(row.get('started')) if state != 'deferred' else None,
                path=_relative(row.get('path')), source=_text(row.get('source')),
                upstreamStatus=_count(upstream.get('httpStatus')), upstreamObserved=_text(upstream.get('observed')),
                metrics={name:_number(measured.get(name)) for name in _METRICS if name in measured},
                queries=queries, dataGap=bool(row.get('dataGap') is True or gaps or
                                            row.get('dataStatus') in ('partial-source','sparse') or
                                            any(query['gap'] for query in queries)),
                dataStatus=_text(row.get('dataStatus')), warnings=warnings, limits=_texts(row.get('limits')),
                dataGaps=gaps, failedSources=_texts(row.get('failedSources')), error=_text(row.get('error')),
                terrain=dict(flat=measured.get('buildFlat') if isinstance(measured.get('buildFlat'),bool) else None,
                             regional=measured.get('regional') if isinstance(measured.get('regional'),bool) else None,
                             dxfUnits=_number(measured.get('dxfUnits'))),
                files=[dict(name=_relative(item.get('name')), bytes=_count(item.get('bytes')),
                            sha256=_text(item.get('sha256')))
                       for item in _rows(row.get('files')) if isinstance(item,dict)])


def _radius_comparisons(value, samples):
    rows = []
    radii = {row['id']: row['radius'] for row in samples}
    for item in _rows(value):
        if not isinstance(item,dict):
            continue
        compare = _obj(item.get('comparison'))
        def category(name):
            info = _obj(compare.get(name))
            amounts = {field: _count(info.get(field)) for field in ('before','after','common')}
            amounts.update({field: len(info[field]) if isinstance(info.get(field),list) else None
                            for field in ('beforeOnly','afterOnly','changed')})
            amounts['maxHausdorffM'] = _number(info.get('maxHausdorffM'))
            return amounts
        water = {key:_number(_obj(compare.get('water')).get(key))
                 for key in ('beforeArea','afterArea','symmetricDifferenceArea')}
        ident = _text(item.get('id'))
        state = _text(item.get('state'))
        status = _text(item.get('comparisonStatus'))
        if state == 'deferred':
            status = 'deferred'
        elif not status:
            status = 'compared' if compare else (state if state in ('pending','running','failed','held') else 'unverified')
        before = _number(compare.get('radiusBefore') or item.get('baseRadius')) or radii.get(ident)
        rows.append(dict(id=ident, label=_text(item.get('label')), state=state, comparisonStatus=status,
                         warning=_text(item.get('warning') or item.get('comparisonError') or
                                       _obj(item.get('upstream')).get('reason')),
                         before=before, after=_number(compare.get('radiusAfter') or item.get('radius')),
                         core=_number(compare.get('coreRadiusM')), tolerance=_number(compare.get('planReviewToleranceM')),
                         scope=_text(compare.get('scope')), buildings=category('buildings'),
                         crossings=category('crossings'), water=water))
    return rows


def _merge_sketchup(rows, native, notes):
    if native is None:
        return
    if not isinstance(native,dict) or native.get('version') != 1 or not isinstance(native.get('results'),dict):
        notes.append('별도 SketchUp 검사 파일의 형식을 확인할 수 없습니다.')
        return
    unmatched = set(native['results']) - {row['id'] for row in rows}
    if unmatched:
        notes.append(f'이 표본 목록에 없는 별도 SketchUp 검사 기록 {len(unmatched):,}건.')
    differing = []
    for row in rows:
        record = native['results'].get(row['id'])
        if not isinstance(record,dict):
            continue
        digest = _text(record.get('modelSha256'))
        digest = digest.lower() if digest else None
        reported = {str(item['sha256']).lower() for item in row['files']
                    if item['name'] and Path(item['name']).name == 'model.json'}
        if not digest or not _SHA256.fullmatch(digest) or reported != {digest}:
            row['sketchupRecord'] = dict(status='unverified',reason='표본 모델의 입력 지문과 대조할 수 없어 합치기 보류')
            differing.append(row['id'])
            continue
        status = _text(record.get('status'))
        if status not in ('verified','failed'):
            continue
        row['sketchupStatus'] = status
        row['sketchupRecord'] = dict(status=status, modelSha256=digest, solid=_count(record.get('solid')),
                                     triangles=_count(record.get('triangles')), skpBytes=_count(record.get('skpBytes')),
                                     seconds=_number(record.get('seconds')), reason=_text(record.get('reason')))
    if differing:
        notes.append(f'별도 SketchUp 검사 중 입력 지문 대조를 보류한 표본 {len(differing):,}곳 · ' + ', '.join(differing))


def _merge_rhino(rows, report, notes):
    if report is None:
        return
    if not isinstance(report,dict) or report.get('version')!=1 or not isinstance(report.get('results'),dict):
        notes.append('별도 Rhino 검사 파일 형식 확인 필요')
        return
    for row in rows:
        record=report['results'].get(row['id'])
        if not isinstance(record,dict) or row['state']!='generated':
            continue
        verified=record.get('status')=='verified'
        files={f['name']:f['sha256'] for f in row['files']}
        inputs=_obj(record.get('inputHashes'))
        if (not {'model.json','input.json','ground.png'}.issubset(inputs) or
                any(not isinstance(v,str) or not _SHA256.fullmatch(v) or files.get(k)!=v for k,v in inputs.items())
                or inputs['model.json']!=record.get('modelSha256') or
                (verified and (not _SHA256.fullmatch(_text(record.get('fileSha256')) or '') or
                    _count(record.get('solid'))!=row['metrics'].get('buildings') or
                    not _count(record.get('meshes')) or not _count(record.get('fileBytes'))))):
            notes.append(f"{row['id']} · 입력 지문 또는 검사 수치가 달라 Rhino 기록 대조 보류")
            continue
        if record.get('status') in ('failed','verified'):
            row['rhinoRecord']=dict(status=record['status'], solid=_count(record.get('solid')),
                                   meshes=_count(record.get('meshes')),fileBytes=_count(record.get('fileBytes')),
                                   seconds=_number(record.get('seconds')),reason=_text(record.get('reason')))


def normalize(result, digest, native=None, native_digest=None, rhino=None, rhino_digest=None):
    if not isinstance(result,dict) or not isinstance(result.get('samples'),list):
        raise ValueError('전국 표본 데이터의 samples 목록을 확인하세요.')
    rows = [_entry(value) for value in result['samples']]
    if len({row['id'] for row in rows}) != len(rows):
        raise ValueError('전국 표본 데이터에 중복 ID가 있습니다.')
    counts = Counter(row['state'] for row in rows)
    declared = _count(_obj(result.get('summary')).get('planned'))
    if declared is None:
        declared = len(rows)
    notes = _texts(result.get('notes')) + _texts(result.get('warnings')) + _texts(result.get('methodLimits'))
    _merge_sketchup(rows,native,notes)
    _merge_rhino(rows,rhino,notes)
    if declared != len(rows):
        notes.append(f'계획 {declared:,}곳과 개별 표본 기록 {len(rows):,}곳의 차이는 미확인입니다.')
    summary = dict(planned=declared, records=len(rows),
                   started=sum(row['state'] in ('generated','running','failed','held','verified') or
                               bool(row['started']) for row in rows),
                   generated=counts['generated']+counts['verified'], failed=counts['failed'],
                   pending=counts['pending']+counts['running'], held=counts['held'], deferred=counts['deferred'],
                   dataGap=sum(row['dataGap'] or row['state']=='missing' for row in rows),
                   sketchupVerified=sum(row['sketchupStatus']=='verified' for row in rows),
                   sketchupFailed=sum(row['sketchupStatus']=='failed' for row in rows),
                   rhinoVerified=sum(row.get('rhinoRecord',{}).get('status')=='verified' for row in rows),
                   rhinoFailed=sum(row.get('rhinoRecord',{}).get('status')=='failed' for row in rows),
                   fieldVerified=sum(row['fieldStatus']=='verified' for row in rows))
    method = result.get('method')
    if isinstance(method,dict):
        method = {key: value for key,value in method.items() if isinstance(value,(str,bool)) or _number(value) is not None}
    elif not isinstance(method,str):
        method = _texts(method)
    return dict(reportVersion=__version__, datasetVersion=_text(result.get('version')), runScope=_text(result.get('runScope')),
                elapsedSeconds=_number(result.get('elapsedSeconds')), method=method, sourceSha256=digest,
                sketchupSourceSha256=native_digest, rhinoSourceSha256=rhino_digest,
                summary=summary, samples=rows, radiusComparisons=_radius_comparisons(result.get('radiusComparisons'),rows),
                notMeasured={key: value for key,value in _obj(result.get('notMeasured')).items()
                             if key in ('inPerson','manualTime','performance100x') and isinstance(value,(bool,str))},
                notes=notes, metricLabels=_METRICS)


def generate(path: Path, output_root: Path | None = None, *, reuse=False) -> Path:
    source = Path(path).resolve(strict=True)
    if source.is_dir():
        source = source / RESULT
    raw = source.read_bytes()
    supplemental = source.parent / SKETCHUP_RESULT
    native = native_digest = None
    if supplemental.is_file() and not supplemental.is_symlink():
        try:
            supplemental_bytes = supplemental.read_bytes()
            native_digest = hashlib.sha256(supplemental_bytes).hexdigest()
            native = json.loads(supplemental_bytes)
        except (OSError, ValueError):
            native = {}
    rhino=rhino_digest=None
    extra=source.parent/'Rhino검사.json'
    if extra.is_file() and not extra.is_symlink():
        try:
            raw3dm=extra.read_bytes()
            rhino_digest=hashlib.sha256(raw3dm).hexdigest()
            rhino=json.loads(raw3dm)
        except (OSError,ValueError):
            rhino={}
    normalized = normalize(json.loads(raw), hashlib.sha256(raw).hexdigest(),native,native_digest,rhino,rhino_digest)
    template = (HERE/'field_report.html').read_text(encoding='utf8')
    if template.count('__FIELD_DATA__') != 1:
        raise ValueError('전국 표본 HTML 양식을 확인하세요.')
    payload = json.dumps(normalized, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    escaped = payload.translate({ord(char): fr'\u{ord(char):04x}' for char in '<>&\u2028\u2029'})
    content = template.replace('__FIELD_DATA__',escaped).encode('utf8')
    base = Path(output_root).resolve() if output_root is not None else source.parent/'전국표본보고서'
    base.mkdir(parents=True,exist_ok=True)
    if reuse:
        for folder in sorted(base.iterdir(),reverse=True):
            previous = folder / HTML
            if not _RUN.fullmatch(folder.name) or previous.is_symlink() or not previous.is_file():
                continue
            try:
                if folder.resolve().parent == base.resolve() and previous.read_bytes() == content:
                    return previous
            except OSError:
                continue
            break
    stamp = datetime.now(KST).strftime('%Y%m%d_%H%M%S_%f')
    for suffix in range(1000):
        folder = base / (f'{stamp}_{suffix}' if suffix else stamp)
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        with (folder/HTML).open('xb') as output:
            output.write(content)
        return folder / HTML
    raise ValueError('새 전국 표본 보고서 폴더를 만들 수 없습니다.')

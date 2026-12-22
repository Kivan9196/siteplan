"""Generate and verify one previously generated nationwide SketchUp sample."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import time

from . import auto_history, auto_verify, run

REPORT = '검증결과.json'
RESULT = 'SketchUp검사.json'
OUTPUT = 'SKP검사'
SKP = '대지모델.skp'
ASSETS = ('model.json', *auto_history.ASSETS)
STAMP = re.compile(r'\d{8}_\d{6}_\d{6}')
SAMPLE = re.compile(r'[a-z][a-z0-9-]*-\d{2}')
SHA256 = re.compile(r'[0-9a-f]{64}')


def _local(path):
    if path.resolve() != path:
        raise ValueError('표본 폴더 안의 실제 파일 또는 폴더를 선택하세요.')
    return path


def _json(path):
    value = json.loads(_local(path).read_bytes())
    if not isinstance(value,dict):
        raise ValueError(f'{path.name} 형식을 확인하세요.')
    return value


def _sample(root, ident):
    samples = _json(root/REPORT).get('samples')
    if not isinstance(samples,list):
        raise ValueError('전국표본의 samples 목록을 확인하세요.')
    rows = [row for row in samples if isinstance(row,dict) and row.get('id') == ident]
    if len(rows) != 1 or rows[0].get('state') != 'generated':
        raise ValueError('생성이 확인된 고유 표본 ID를 선택하세요.')
    row = rows[0]
    raw = row.get('path')
    parts = PurePosixPath(raw).parts if isinstance(raw,str) else ()
    if len(parts) != 3 or parts[:2] != (ident,'대지모델링') or not STAMP.fullmatch(parts[-1]):
        raise ValueError('표본 입력 경로가 선택한 ID 또는 시각 폴더와 일치하지 않습니다.')
    return _local(root.joinpath(*parts)),row


def _assets(folder, row):
    entries = row.get('files')
    if not isinstance(entries,list):
        raise ValueError('표본 입력의 파일 지문 목록이 없습니다.')
    hashes = {}
    for name in ASSETS:
        matches = [entry for entry in entries if isinstance(entry,dict) and entry.get('name') == name]
        path = _local(folder/name)
        if (name == '광역지형_출처.txt' and not matches and not path.exists()
                and row.get('metrics',{}).get('regional') is False
                and _json(folder/'model.json').get('regional') is False):
            continue
        if len(matches) != 1:
            raise ValueError(f'입력 파일 지문을 확인하세요 ({name}).')
        expected = matches[0].get('sha256')
        size = matches[0].get('bytes')
        if (not isinstance(expected,str) or not SHA256.fullmatch(expected) or type(size) is not int or size <= 0
                or not path.is_file() or path.stat().st_size != size or auto_history.file_hash(path) != expected):
            raise ValueError(f'입력 파일과 검증결과의 지문이 일치하지 않습니다 ({name}).')
        hashes[name] = expected
    return hashes


@contextmanager
def _locked(root, application='SketchUp'):
    with _local(root/f'.{application}검사.lock').open('a+b') as stream:
        try:
            if sys.platform == 'win32':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(f'이 표본 폴더의 다른 {application} 검사가 진행 중입니다.') from error
        yield


def _existing(root):
    path = _local(root/RESULT)
    if not path.exists():
        return dict(version=1,results={})
    result = _json(path)
    rows = result.get('results')
    if (type(result.get('version')) is not int or result['version'] != 1 or not isinstance(rows,dict)
            or any(not isinstance(row,dict) or row.get('status') not in ('verified','failed') for row in rows.values())):
        raise ValueError('기존 SketchUp검사.json 형식을 확인하세요.')
    for row in rows.values():
        if row['status'] == 'verified' and (not isinstance(row.get('path'),str)
                or type(row.get('skpBytes')) is not int or row['skpBytes'] <= 0
                or any(not isinstance(row.get(key),str) or not SHA256.fullmatch(row[key])
                       for key in ('modelSha256','skpSha256'))):
            raise ValueError('기존 SketchUp 검증 결과의 파일 지문 또는 경로 형식이 잘못되었습니다.')
    return result


def _reusable(root, ident, record, hashes):
    if not record or record['status'] != 'verified' or record.get('modelSha256') != hashes['model.json']:
        return False
    raw = record.get('path')
    parts = PurePosixPath(raw).parts if isinstance(raw,str) else ()
    if parts == ('..',OUTPUT,ident,SKP) and 'inputHashes' not in record:
        path = _local(root.parent/OUTPUT/ident/SKP)
    elif len(parts) == 4 and parts[:2] == (OUTPUT,ident) and STAMP.fullmatch(parts[2]) and parts[3] == SKP:
        if record.get('inputHashes') != hashes:
            return False
        path = _local(root.joinpath(*parts))
    else:
        raise ValueError('기존 SketchUp 검증 결과가 허용된 경로 밖을 가리킵니다.')
    if (not path.is_file() or path.stat().st_size != record.get('skpBytes')
            or auto_history.file_hash(path) != record.get('skpSha256')):
        raise ValueError('기존 검증 SKP의 파일 지문이 일치하지 않습니다.')
    return True


def _compare(row, data, spec, built, reopened):
    auto_verify.cost_reopen(built,reopened)
    metrics = row['metrics']
    if (metrics['buildings'] != len(data['buildings']) or metrics['terrainFaces'] != len(data['triangles'])
            or spec.get('radius') != metrics.get('radius')):
        raise ValueError('표본 모델과 검증결과의 건물·지형·반경 수치가 일치하지 않습니다.')
    for key in ('version','groups','streets','water','supports'):
        if built.get(key) != reopened.get(key):
            raise ValueError(f'SKP 저장과 재열기 수치가 일치하지 않습니다 ({key}).')
    for stage, report in (('built',built),('reopened',reopened)):
        if (report.get('stage') != stage or report.get('triangles') != metrics['terrainFaces']
                or report.get('buildings') != metrics['buildings'] or report.get('solid') != metrics['buildings']
                or report.get('origin') != data['origin'] or report.get('radius_m') != spec.get('radius')
                or not math.isclose(report['site_area_m2'],metrics['siteArea'],rel_tol=0,abs_tol=.01)):
            raise ValueError(f'SKP의 지형·건물·원점·반경·대지면적이 표본과 일치하지 않습니다 ({stage}).')


def verify_sample(root, ident):
    root = Path(root).resolve(strict=True)
    if not SAMPLE.fullmatch(ident):
        raise ValueError('전국표본 ID를 확인하세요.')
    with _locked(root):
        ledger = _existing(root)
        source,row = _sample(root,ident)
        hashes = _assets(source,row)
        if _reusable(root,ident,ledger['results'].get(ident),hashes):
            return ledger['results'][ident],True

        exe,template = run._application()
        folder = _local(root/OUTPUT/ident/datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        folder.mkdir(parents=True)
        for name in hashes:
            shutil.copyfile(source/name,folder/name)
        if _assets(folder,row) != hashes:
            raise ValueError('검사 사본과 표본 원본의 입력 지문이 일치하지 않습니다.')
        data = _json(folder/'model.json')
        spec = _json(folder/'input.json')
        started = time.monotonic()
        record = dict(modelSha256=hashes['model.json'],inputHashes=hashes,
                      evidence=folder.relative_to(root).as_posix())
        try:
            reopened,_ = run._render(folder,data,spec,exe,template,skp_only=True)
            built = _json(folder/'built.json')
            _compare(row,data,spec,built,reopened)
            if not (folder/'reopened.png').is_file() or not (folder/'reopened.png').stat().st_size:
                raise ValueError('SketchUp 재열기 이미지 증거가 누락되었습니다.')
            skp = _local(folder/SKP)
            record.update(status='verified',solid=reopened['solid'],triangles=reopened['triangles'],
                          skpBytes=skp.stat().st_size,skpSha256=auto_history.file_hash(skp),
                          expandedFaces=reopened['costGeometry']['expandedFaces'],path=skp.relative_to(root).as_posix(),
                          reason='생성·재열기 품질과 지형·대지·건물·원점·보호 요소 수치 일치')
        except Exception as error:
            if ident not in ledger['results'] or ledger['results'][ident]['status'] != 'verified':
                record.update(status='failed',reason=f'SketchUp 생성·재열기 검증 실패 ({type(error).__name__})',
                              seconds=round(time.monotonic()-started,3))
                ledger['results'][ident] = record
                auto_history.store(root,RESULT,ledger)
            raise
        if _sample(root,ident) != (source,row) or _assets(source,row) != hashes:
            raise ValueError('검사 중 표본 원본 또는 검증결과가 변경되었습니다.')
        record['seconds'] = round(time.monotonic()-started,3)
        ledger['results'][ident] = record
        auto_history.store(root,RESULT,ledger)
        return record,False


def main(argv=None):
    parser = argparse.ArgumentParser(description='전국표본 한 건의 SketchUp 생성·재열기 확인')
    parser.add_argument('--input',required=True,type=Path,help='전국표본 폴더')
    parser.add_argument('--sample',required=True,help='생성된 표본 ID (예: urban-01)')
    args = parser.parse_args(argv)
    try:
        record,reused = verify_sample(args.input,args.sample)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(1,f'SketchUp 검사 보류 · {error}\n')
    print(f"{args.sample} · {'기존 검증 재사용' if reused else '생성·재열기 검증 완료'} · {record['path']}")


if __name__ == '__main__':
    main()

"""Receive NGII map sheets for the saved extent before building the terrain."""
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time

from ezdxf.lldxf.validator import is_dxf_file, is_binary_dxf_file
from pyproj import Transformer

from . import ngii, preferences


def status(message):
    print('수치지형도 · '+message, flush=True)


def available(folder):
    """Match full sheet codes, never dates, partial codes or empty placeholders."""
    result = set()
    for file in folder.rglob('*.dxf'):
        if file.is_file() and (is_dxf_file(str(file)) or is_binary_dxf_file(str(file))):
            result.update(re.findall(r'(?<!\d)\d{8,9}(?!\d)',file.stem))
    return result


def wait_login(seconds=600):
    """A login redirect can briefly leave no NGII tab or no reachable browser."""
    until = time.monotonic() + seconds
    disconnected = 0
    last_minute = None
    while True:
        try:
            if ngii.logged_in():
                return True
            disconnected = 0
            reason = '국토정보플랫폼 전용 창에서 로그인하세요.'
        except ngii.PlatformOffline:
            raise
        except Exception:
            disconnected = 0 if ngii.profile_port() else disconnected + 1
            if disconnected >= 3:
                status('미완료 — 전용 브라우저 연결이 끊겼습니다. 로그인 후 다시 시도하세요.')
                return False
            reason = '로그인 이동 또는 일시적인 연결 오류입니다. 전용 창을 열어 두세요.'
        remaining = until - time.monotonic()
        if remaining <= 0:
            status('미완료 — 로그인 대기 시간이 지났습니다. 로그인 후 다시 시도하세요.')
            return False
        minute = int((remaining + 59.999) // 60)
        if minute != last_minute:
            status(f'로그인 대기 · 약 {minute}분 남음 — {reason} 확인되면 자동으로 이어집니다.')
            last_minute = minute
        time.sleep(min(2, remaining))


def unpack(folder):
    """Keep user ZIPs. Only extract DXFs that do not replace an existing file."""
    import io
    import zipfile
    def extract(source,depth):
        with zipfile.ZipFile(source) as archive:
            for entry in archive.infolist():
                name = Path(entry.filename).name
                if not name or ':' in name or entry.is_dir():
                    continue
                if name.lower().endswith('.zip') and depth < 2:
                    extract(io.BytesIO(archive.read(entry)),depth+1)
                if name.lower().endswith('.dxf') and not (folder/name).exists():
                    data = archive.read(entry)
                    with (folder/name).open('xb') as output:
                        output.write(data)
    for path in folder.glob('*.zip'):
        try:
            extract(path,0)
        except (OSError,zipfile.BadZipFile,RuntimeError):
            print('일부 ZIP을 읽지 못했습니다. 원본을 확인하세요.')


def receive(project, meta, *, automatic=True):
    """Serialize users of the shared dedicated browser, even across app windows."""
    root = preferences.directory()
    root.mkdir(parents=True, exist_ok=True)
    with (root/'topo.lock').open('a+b') as lock:
        try:
            if sys.platform == 'win32':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            status('미완료 — 다른 창에서 수치지형도를 받고 있습니다. 완료 후 다시 시도하세요.')
            return False
        return _receive(project, meta, automatic)


def _receive(project, meta, automatic):
    folder = Path(project)/'수치지형도'
    if not automatic:
        unpack(folder)
    transform = Transformer.from_crs(5186,4326,always_xy=True)
    bounds = transform.transform_bounds(*meta['bbox'])
    have = available(folder)
    codes = set(ngii.codes_for(bounds,1000))
    if codes and codes <= have:
        status(f'보유 도엽 {len(codes)}장 사용')
        return True
    status('도엽 조회 중')
    try:
        sheets = ngii.sheets_for(bounds)
    except ngii.PlatformOffline:
        status('미완료 — 국토정보플랫폼 점검 중입니다. 점검 후 수치지형도 받기를 다시 실행하세요.')
        return False
    required = {s['code'] for s in sheets}
    need = [s for s in sheets if s['code'] not in have]
    if not required:
        status('미완료 — 범위에 해당하는 도엽을 찾지 못했습니다.')
        return False
    print(f'수치지형도 도엽 {len(required)}장 · 이미 받음 {len(required & have)} · 받을 것 {len(need)}',flush=True)
    if not need:
        status(f'보유 도엽 {len(required)}장 사용')
        return True
    record = folder/'_신청.json'
    history = json.loads(record.read_text('utf8')) if record.exists() else []
    relevant = [r for r in history if set(r['sheets']) & (required-have)]
    pending = any(r['result'] in ('submitting','requested','partial') for r in relevant)
    if automatic and pending:
        status('미완료 — 기존 신청 건이 있습니다. 국토정보플랫폼 신청내역에서 수신을 확인하세요.')
        return False
    if automatic and relevant and relevant[-1]['result'] in ('cancelled','timeout'):
        status('미완료 — 앞서 신청이 중단됐습니다. 01 수치지형도 받기로 직접 다시 시작하세요.')
        return False
    if not ngii.open_browser():
        status('미완료 — 국토정보플랫폼을 열지 못했습니다. Chrome 또는 Edge를 확인하세요.')
        return False
    try:
        logged = wait_login()
    except ngii.PlatformOffline:
        status('미완료 — 국토정보플랫폼 점검 중입니다. 신청서를 제출하지 않았습니다.')
        return False
    if not logged:
        return False
    status('로그인 확인 완료 — 누락 도엽만 신청합니다.')
    saved = preferences.current()
    form = dict(brthdy=saved['birth'],purpose=saved['purpose']) if saved['auto'] else None
    if form and saved.get('auto_submit') and saved.get('notice') and not pending:
        form['notice']=saved['notice']
        status('신청서 확인 — 승인한 수치지도 준수사항과 대조합니다.')
    else:
        status('신청서 확인 — 국토정보플랫폼에서 직접 동의하고 다운로드를 눌러 주세요.')
    folder.mkdir(parents=True,exist_ok=True)
    # Keep incomplete transfers away from the terrain reader.
    with TemporaryDirectory(dir=project,prefix='.topo-') as tmp:
        entry = dict(when=datetime.now().isoformat(timespec='seconds'),
                     result='submitting', sheets=[s['code'] for s in need])
        history.append(entry)
        def save_history():
            temp_record = Path(tmp)/'_신청.json'
            temp_record.write_text(json.dumps(history,ensure_ascii=False,indent=1),'utf8')
            temp_record.replace(record)

        # A stopped worker may already have clicked Download. Do not resubmit on build.
        if form and form.get('notice'):
            save_history()
        try:
            result = ngii.request(need,tmp,form=form)
        except ngii.LoginInterrupted:
            # No form was opened and nothing could have been sent.
            entry['result'] = 'login_interrupted'
            save_history()
            status('미완료 — 신청 전 전용 창 연결이 끊겼습니다. 로그인 후 다시 시도하세요.')
            return False
        except Exception:
            if not form or not form.get('notice'):
                raise
            # Avoid a second automatic application after an interrupted transmission.
            result='requested'
            status('신청 상태 확인 필요 — 국토정보플랫폼 신청내역을 확인하세요.')
        if result=='downloaded':
            for path in Path(tmp).iterdir():
                if path.suffix.lower() not in ('.dxf','.xml') or not path.stat().st_size:
                    continue
                if path.suffix.lower()=='.dxf':
                    import ezdxf
                    try:
                        ezdxf.readfile(path)
                    except (OSError, ValueError, ezdxf.DXFError):
                        continue
                target = folder/path.name
                if not target.exists():
                    path.rename(target)
        missing = required - available(folder)
        if result=='downloaded' and missing and form and form.get('notice'):
            result = 'partial'
        entry.update(when=datetime.now().isoformat(timespec='seconds'),result=result)
        save_history()
    if missing:
        reason = {'requested':'신청 상태나 자료 준비 여부를 신청내역에서 확인하세요.',
                  'partial':'수신 자료가 불완전합니다. 신청내역에서 누락 파일을 확인하세요.',
                  'timeout':'신청서 대기 시간이 지났습니다.',
                  'cancelled':'신청을 취소했거나 신청 창이 닫혔습니다.'}.get(result,'수신 파일을 확인하세요.')
        status(f'미완료 — {len(missing)}장 미수신. {reason}')
        return False
    status(f'DXF {len(required)}장 준비 완료')
    return True


def before_comparison(args, project, meta):
    """Use the original workbook extent before the drawing recenters on SITE."""
    if not (getattr(args,'compare_topo',False) and getattr(args,'auto_topo',False)):
        return
    if getattr(args,'topo',None):
        return
    status('비교도 준비 — 작업본 범위의 도엽을 다시 확인합니다.')
    try:
        if not receive(project,meta):
            status('보유 자료로 도면을 계속 만듭니다. 수신 결과는 위 기록을 확인하세요.')
    except Exception as exc:
        status(f'미완료 — 비교도 자료 확인 오류 ({type(exc).__name__}). 보유 자료로 계속합니다.')


def after_save(args,project,meta):
    if not getattr(args,'auto_topo',False) or getattr(args,'flat',False):
        return
    try:
        ready = receive(project,meta)
    except Exception as exc:
        # Never print browser payloads, URLs or application form data.
        status(f'미완료 — 조회 또는 수신 오류 ({type(exc).__name__})')
        ready = False
    if not ready:
        print('작업본은 유지합니다. 새 지형 자료가 부족하면 기존 지형 설정으로 진행합니다.',flush=True)
    elif getattr(args,'parcel_center',None):
        status('대지 모델 생성 중')

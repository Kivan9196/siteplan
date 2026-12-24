"""Local Windows profile for the public edition. No migration from other installs."""
from __future__ import annotations
import ctypes
from ctypes import wintypes as wt
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlsplit, urlencode
import urllib.request
from . import outputs

ROOT=Path(__file__).resolve().parents[1]
NAME='profile-v1.dat'
PATHS=('work','shp','topo','actual')
DEFAULTS=dict(key='',domain='http://localhost',work='',shp='',topo='',actual='',local_shp=False,
              template='',block='',width=840.,height=594.,frame=[34,42.621,820,538],
              factor=1,north='',north_scale=1.,logo='',logo_block='LOGO',
              tags=['PROJECT','DWGTITLE','SCALE','PAGE'],birth='',purpose='',auto=False,auto_submit=False,notice='')
DEFAULTS.update(dict.fromkeys(outputs.KEYS,''))
_active=None
problem=''


def directory():
    base=os.environ.get('LOCALAPPDATA') or str(Path.home()/'AppData/Local')
    return (Path(base)/'지적도 및 대지 생성').resolve()


def outside_source(path):
    if Path(path).resolve().is_relative_to(ROOT):
        raise ValueError('개인 자료와 작업 폴더는 공개용 소스 폴더 밖에서 선택하세요.')


def location(key,profile=None):
    cfg=profile if profile is not None else current()
    if cfg.get(key):
        return Path(cfg[key])
    sub={'work':'작업','shp':'assets/지적','topo':'assets/수치지형도','actual':'assets/실제자료'}
    return directory()/sub[key]


def defaults():
    import copy
    return copy.deepcopy(DEFAULTS)


class Blob(ctypes.Structure):
    _fields_=[('cbData',wt.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]


def crypt(data,decode=False):
    if os.name!='nt':
        raise ValueError('개인 설정 저장에는 Windows 사용자 계정이 필요합니다.')
    dll=ctypes.WinDLL('crypt32',use_last_error=True)
    fn=dll.CryptUnprotectData if decode else dll.CryptProtectData
    ref=ctypes.POINTER(Blob)
    fn.argtypes=[ref,ctypes.c_void_p,ref,ctypes.c_void_p,ctypes.c_void_p,wt.DWORD,ref]
    fn.restype=wt.BOOL
    free=ctypes.WinDLL('kernel32').LocalFree
    free.argtypes=[ctypes.c_void_p]
    free.restype=ctypes.c_void_p
    buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    src=Blob(len(data),buf)
    result=Blob()
    try:
        if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(result)):
            raise ValueError('이 Windows 계정에서 개인 설정을 열거나 저장할 수 없습니다.')
        return ctypes.string_at(result.pbData,result.cbData)
    finally:
        ctypes.memset(buf,0,len(data))
        if result.pbData:
            ctypes.memset(result.pbData,0,result.cbData)
            free(result.pbData)


def load():
    path=directory()/NAME
    if not path.is_file():
        return defaults()
    try:
        values=json.loads(crypt(path.read_bytes(),True))
        if values.get('version')!=1:
            raise ValueError
        data={k:values.get(k,v) if k in (*outputs.KEYS,'auto_submit','notice') else values[k]
              for k,v in DEFAULTS.items()}
        if values.get('formChoice')!='fill-only-1':
            data.update(auto=False,birth='',purpose='')
        if not data['auto'] or values.get('orderChoice')!='topo-online-1' or data['auto_submit'] is not True:
            data.update(auto_submit=False,notice='')
        if any(not isinstance(data[k],str) or '\0' in data[k] for k in outputs.KEYS):
            raise ValueError
        return data
    except (ValueError,KeyError,OSError,TypeError,AttributeError):
        raise ValueError('개인 설정을 읽지 못했습니다. 계정과 파일을 확인하거나 설정 창에서 초기화하세요.') from None


def current():
    return _active if _active is not None else defaults()


def check_access(key,domain):
    key=key.strip()
    if key and not re.fullmatch('[A-Za-z0-9._~-]{6,256}',key):
        raise ValueError('브이월드 인증키에 공백이나 잘못된 문자가 있습니다.')
    domain=domain.strip().rstrip('/') or 'http://localhost'
    try:
        u=urlsplit(domain)
        port=u.port
    except ValueError:
        raise ValueError('등록한 서비스 URL과 포트를 확인하세요.') from None
    if (u.scheme not in ('http','https') or not u.hostname or u.username is not None or u.password is not None
            or not re.fullmatch(r'https?://[A-Za-z0-9.:\[\]-]+(?:/[A-Za-z0-9._~/-]*)?',domain)):
        raise ValueError('서비스 URL은 http 또는 https 주소만 입력하세요. 계정·쿼리·키는 넣지 마세요.')
    return key,domain


def validate(raw):
    from .templates import validate_sheet
    data=defaults()
    data.update({k:v.strip() if isinstance(v,str) else v for k,v in raw.items() if k in data})
    data['key'],data['domain']=check_access(data['key'],data['domain'])
    if not data['template']:
        data['logo']=''
    for key in (*PATHS,'template','logo'):
        if not data[key]:
            continue
        p=Path(data[key])
        if not p.is_absolute():
            raise ValueError('파일과 폴더는 전체 경로로 지정하세요.')
        outside_source(p)
        if key=='work':
            if p.exists() and not p.is_dir():
                raise ValueError('작업 폴더가 올바르지 않습니다.')
        elif key in PATHS:
            if not p.is_dir():
                raise ValueError('자료 폴더를 찾을 수 없습니다. 선택을 해제하거나 다시 지정하세요.')
        elif not p.is_file():
            raise ValueError('선택한 파일을 찾을 수 없습니다.')
        data[key]=str(p.resolve())
    if data['auto']:
        if not re.fullmatch('[0-9]{8}',data['birth']) or not data['purpose']:
            raise ValueError('자동 신청서에 생년월일 8자리와 사용 목적이 필요합니다.')
        try:
            if datetime.strptime(data['birth'],'%Y%m%d')>datetime.now():
                raise ValueError
        except ValueError:
            raise ValueError('신청서 생년월일을 확인하세요.') from None
    else:
        data['birth']=data['purpose']=''
    if not data['auto'] or data['auto_submit'] is not True:
        data.update(auto_submit=False,notice='')
    else:
        from .order_form import OPTIONS
        if data['purpose'] not in OPTIONS or not re.fullmatch('[a-f0-9]{64}',data['notice']):
            raise ValueError('사용 목적을 목록에서 선택하고 수치지도 준수사항을 확인하세요.')
    if data['local_shp']:
        from .core import find_shapefiles
        files=find_shapefiles(str(location('shp',data)))
        if not files or not files.get('LDREG'):
            raise ValueError('지적 SHP 폴더에서 LDREG 자료를 찾지 못했습니다.')
    outputs.validate(data)
    validate_sheet(data)
    return data


def activate(profile):
    global _active
    base=directory()
    outside_source(base)
    work=location('work',profile)
    outside_source(work)
    # Do not read credentials, settings or user paths inherited from a parent launcher.
    for key in ('JIJEOK_DATA','JIJEOK_TEMPLATE','JIJEOK_TOPO','VWORLD_API_KEY','SITEPLAN_FIELD_REFERENCE_HOME'):
        os.environ.pop(key,None)
    os.environ.update(JIJEOK_HOME=str(base),JIJEOK_WORK=str(work),VWORLD_DOMAIN=profile['domain'])
    # Keep credentials in the active profile. Shell associations can inherit
    # this process's environment even when an explicit env is not available.
    os.environ['JIJEOK_TOPO']=str(location('topo',profile))
    outputs.activate(profile)
    _active=profile


def public_env():
    return {k:v for k,v in os.environ.items() if not k.upper().startswith(('JIJEOK_', 'VWORLD_'))}


def start():
    global problem
    problem=''
    base=directory()
    outside_source(base)
    for sub in ['config','작업','assets/실제자료','assets/수치지형도','assets/지적','assets/도곽']:
        (base/sub).mkdir(exist_ok=True,parents=True)
    for name in ('default.yaml','조례.yaml'):
        p=base/'config'/name
        if not p.exists():
            shutil.copyfile(ROOT/'config'/name,p)
    try:
        activate(load())
    except ValueError as exc:
        problem=str(exc)
        activate(defaults())


def save(raw):
    global problem
    if problem:
        raise ValueError(problem)
    values=validate(raw)
    base=directory()
    outside_source(base)
    outside_source(location('work',values))
    base.mkdir(exist_ok=True,parents=True)
    location('work',values).mkdir(exist_ok=True,parents=True)
    payload=crypt(json.dumps(dict(values,version=1,formChoice='fill-only-1',orderChoice='topo-online-1'),ensure_ascii=False,allow_nan=False).encode())
    with tempfile.NamedTemporaryFile(dir=base,delete=False) as stream:
        tmp=Path(stream.name)
        stream.write(payload)
    try:
        os.replace(tmp,base/NAME)
    finally:
        tmp.unlink(missing_ok=True)
    activate(values)
    return values


def reset():
    global problem
    outside_source(directory())
    (directory()/NAME).unlink(missing_ok=True)
    problem=''
    activate(defaults())


def _hide_path(text,path,label):
    if not path:
        return text
    # Both native paths and JSON-escaped paths can be printed by workers.
    parts=re.split(r'[\\/]',path)
    rx=r'[\\/]{1,2}'.join(map(re.escape,parts))
    return re.sub(rx,label,text,flags=re.IGNORECASE)


def safe_message(message,*,paths=True):
    text=str(message)
    key=current()['key']
    if key:
        text=text.replace(key,'[숨김]')
    for v in (current()['birth'],current()['purpose']):
        if v:
            text=text.replace(v,'[숨김]')
    if paths:
        for name in (*PATHS,'template','logo',*outputs.PROGRAMS):
            path=current()[name]
            if path:
                text=_hide_path(text,path,'[개인 경로]')
        text=_hide_path(text,str(directory()),'[개인 폴더]')
        text=_hide_path(text,str(Path.home()),'[사용자 홈]')
    return re.sub(r'(?i)((?:api_?key|key|token|brthdy|purpose|domain)=)[^&\s]+',r'\1[숨김]',text)


def test_vworld(key,domain):
    key,domain=check_access(key,domain)
    if not key:
        raise ValueError('브이월드 인증키를 입력하세요.')
    from .vworld import API
    query=urlencode(dict(service='data',request='GetFeature',format='json',version='2.0',
                         data='LT_C_UQ111',key=key,domain=domain,size=1,page=1,
                         crs='EPSG:5186',geomFilter='BOX(198000,551000,198050,551050)'))
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args):
            return None
    try:
        request=urllib.request.Request(API+'?'+query,headers={'Referer':domain})
        with urllib.request.build_opener(NoRedirect()).open(request,timeout=12) as r:
            status=json.loads(r.read(1024*1024))['response']['status']
    except Exception:
        raise ValueError('응답을 확인할 수 없습니다. 네트워크와 서비스 상태를 확인하세요.') from None
    if status not in ('OK','NOT_FOUND'):
        raise ValueError('2D 데이터 조회가 거절됐습니다. 키·서비스 URL·사용 API를 확인하세요.')
    return '브이월드 2D 조회 응답 정상'+(' · 시험 범위에 자료 없음' if status=='NOT_FOUND' else '')

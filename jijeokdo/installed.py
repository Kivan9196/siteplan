"""Local Windows application discovery. No command from the registry is executed."""
from __future__ import annotations
import ctypes
from ctypes import wintypes as wt
import os
from pathlib import Path
import re
from functools import lru_cache
from contextvars import ContextVar
from contextlib import contextmanager

LABELS={'sketchup':'SketchUp','rhino':'Rhino','cad':'CAD','oda':'ODA File Converter'}


def _path(raw):
    if not raw:
        return None
    text=os.path.expandvars(str(raw).strip())
    if text.startswith('"'):
        text=text[1:].split('"')[0]
    else:
        text=re.sub(r',\s*-?\d+$','',text)
    if text.startswith(('\\\\','//')) or '\0' in text:
        return None
    p=Path(text)
    return p if p.is_absolute() and '..' not in p.parts else None


def _unique(files,names):
    allowed={n.casefold() for n in names}
    found={}
    for source in files:
        p=_path(source)
        if not p or p.name.casefold() not in allowed:
            continue
        try:
            if p.is_file():
                p=p.resolve(strict=True)
                if p.name.casefold() in allowed and _path(p):
                    found.setdefault(os.path.normcase(str(p)),p)
        except (OSError,ValueError,RuntimeError):
            continue
    return list(found.values())


_draft=ContextVar('version_preview', default=None)


@contextmanager
def preview(values):
    # The settings window must not leak an unconfirmed choice to a worker.
    token=_draft.set(values)
    try:
        yield
    finally:
        _draft.reset(token)


def explicit(key,exe_names):
    draft=_draft.get()
    path=draft.get(key) if draft is not None else os.environ.get('SITEPLAN_'+key.upper())
    return _unique([path],exe_names)


def _registry(exe_names,words):
    if os.name!='nt':
        return
    import winreg as w
    def read(where,label):
        try:
            s,kind=w.QueryValueEx(where,label)
            if kind in (w.REG_SZ,w.REG_EXPAND_SZ):
                return s
        except OSError:
            pass
        return ''
    base='SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\'
    for hive in (w.HKEY_LOCAL_MACHINE,w.HKEY_CURRENT_USER):
        for view in (w.KEY_WOW64_64KEY,w.KEY_WOW64_32KEY):
            for name in exe_names:
                try:
                    with w.OpenKey(hive,base+'App Paths\\'+name,0,w.KEY_READ|view) as k:
                        yield _path(read(k,'')),None
                except OSError:
                    pass
            try:
                with w.OpenKey(hive,base+'Uninstall',0,w.KEY_READ|view) as top:
                    for i in range(w.QueryInfoKey(top)[0]):
                        try:
                            with w.OpenKey(top,w.EnumKey(top,i),0,w.KEY_READ|view) as sub:
                                title=read(sub,'DisplayName').casefold()
                                if any(word.casefold() in title for word in words):
                                    yield _path(read(sub,'DisplayIcon')),_path(read(sub,'InstallLocation'))
                        except OSError:
                            pass
            except OSError:
                pass


def candidates(exe_names,patterns,words):
    """Return matching files only, using both registry views and product folders."""
    names=tuple(exe_names)
    files=[]
    roots={_path(os.environ.get(k)) for k in ('ProgramW6432','ProgramFiles','ProgramFiles(x86)')}
    local=_path(os.environ.get('LOCALAPPDATA'))
    if local:
        roots.add(local/'Programs')
    for base in sorted(roots-{None},key=str):
        for pattern in patterns:
            try:
                if not pattern.startswith('**'):
                    files.extend(base.glob(pattern))
            except (OSError,ValueError):
                continue
    for app,folder in _registry(names,words):
        if app:
            files.append(app)
        if folder and len(folder.parts)>1:
            for parent in (folder,folder/'System',folder/'SketchUp',folder/'bin'):
                files.extend(parent/n for n in names)
    return _unique(files,names)


@lru_cache(maxsize=256)
def _version(path,stamp,size):
    lib=ctypes.WinDLL('version',use_last_error=True)
    size_fn=lib.GetFileVersionInfoSizeW
    size_fn.argtypes=[wt.LPCWSTR,ctypes.POINTER(wt.DWORD)]
    size_fn.restype=wt.DWORD
    read=lib.GetFileVersionInfoW
    read.argtypes=[wt.LPCWSTR,wt.DWORD,wt.DWORD,ctypes.c_void_p]
    read.restype=wt.BOOL
    query=lib.VerQueryValueW
    query.argtypes=[ctypes.c_void_p,wt.LPCWSTR,ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(wt.UINT)]
    query.restype=wt.BOOL
    n=size_fn(path,None)
    if not 0<n<16*1024*1024:
        return ()
    buf=ctypes.create_string_buffer(n)
    ptr=ctypes.c_void_p()
    length=wt.UINT()
    if not read(path,0,n,buf) or not query(buf,'\\',ctypes.byref(ptr),ctypes.byref(length)):
        return ()
    if not ptr.value or length.value<16:
        return ()
    signature,_,hi,lo=ctypes.cast(ptr,ctypes.POINTER(wt.DWORD*4)).contents
    if signature!=0xFEEF04BD:
        return ()
    return hi>>16,hi&65535,lo>>16,lo&65535


def version(path):
    if os.name!='nt':
        return ()
    try:
        stat=Path(path).stat()
        return _version(str(path),stat.st_mtime_ns,stat.st_size)
    except (OSError,ValueError,TypeError):
        return ()


def preferred(rows,key):
    return choose(rows,key,os.environ.get('SITEPLAN_'+key.upper(),''))


def choose(rows,key,selection):
    """Rows are ordered by each application's own compatibility policy."""
    label=LABELS[key]
    if selection:
        for row in rows:
            if os.path.normcase(str(row['path']))==os.path.normcase(str(selection)):
                if row['supported']:
                    return row
                raise ValueError(row.get('note') or f'{label} 버전을 지원하지 않습니다.')
        raise ValueError(f'선택한 {label} 실행 파일을 찾을 수 없습니다. 데이터 설정 → 출력 버전에서 다시 선택하세요.')
    return next((row for row in rows if row['supported']),None)

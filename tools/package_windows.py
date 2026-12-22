"""Package first-party application files only. No Python distribution or wheels."""
from __future__ import annotations
import argparse
import hashlib
import json
from urllib.parse import unquote, urlsplit
from pathlib import Path
import os
import sys
import zipfile
import subprocess
import re

TITLE='지적도 및 대지 생성'
ROOT=Path(__file__).resolve().parents[1]
DEPS=set('affine aiohappyeyeballs aiohttp aiosignal attrs certifi charset-normalizer click dracopy '
         'ezdxf fonttools frozenlist fsspec idna multidict numpy pillow propcache pyparsing pyproj '
         'pyshp pyyaml rasterio reportlab requests rhino3dm scipy shapely typing-extensions urllib3 '
         'websocket-client yarl'.split())

def lock():
    parts=json.loads((ROOT/'dependencies.json').read_text('utf8'))
    versions={}
    for i,part in enumerate(parts):
        u=urlsplit(part['url'])
        host='files.pythonhosted.org' if i else 'github.com'
        key=part['name'].lower().replace('_','-')
        if (u.scheme!='https' or u.netloc!=host or u.query or u.fragment
                or not u.path.startswith('/packages/' if i else '/astral-sh/python-build-standalone/releases/download/')
                or unquote(u.path.split('/')[-1])!=part['file']
                or not re.fullmatch(r'[a-zA-Z0-9.+_-]+',part['file'])
                or not part['file'].endswith('.whl' if i else '.tar.gz')
                or not re.fullmatch('[a-f0-9]{64}',part['sha256']) or part['size']<=0
                or part['kind']!=('wheel' if i else 'runtime') or key in versions):
            raise ValueError(key)
        versions[key]=part['version']
    if set(versions)!=DEPS|{'cpython'} or parts[0]['name']!='CPython' or not versions['cpython'].startswith('3.12.'):
        raise ValueError('Unexpected runtime or packages')
    for row in (ROOT/'requirements.txt').read_text('utf8').splitlines():
        mod,ver=row.split('==')
        if versions[mod.lower().replace('_','-')]!=ver:
            raise ValueError(mod)
    return parts

def payload():
    lock()
    for f in ('LICENSE','PRIVACY.md','THIRD_PARTY_NOTICES.md','dependencies.json'):
        yield f,(ROOT/f).read_bytes()
    yield 'python312._pth',b'.\nDLLs\nLib\nLib\\site-packages\njijeokdo\\site3d\n'
    for row in sorted((ROOT/'.gitignore').read_text('utf8').splitlines()):
        if row.startswith(('!/jijeokdo/','!/config/')) and not row.endswith('/'):
            target=row[2:]
            path=ROOT/target
            if path.resolve()!=path or path.suffix not in ('.py','.rb','.html','.ps1','.ico','.png','.yaml'):
                raise ValueError(target)
            yield target,path.read_bytes()

def pack(out):
    if sys.version_info[:2]!=(3,12) or sys.maxsize<2**32:
        raise RuntimeError('Python 3.12 x64 is required')
    seen=set()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for key,data in payload():
            if key.casefold() in seen or '..' in Path(key).parts or ':' in key:
                raise ValueError(key)
            seen.add(key.casefold())
            z.writestr(zipfile.ZipInfo(key,(2026,1,1,0,0,0)),data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=6)
    print(len(seen),'files',out.stat().st_size,'bytes')

def compile_exe(out,archive):
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    script=(ROOT/'tools/Desktop.cs').read_text('utf8').replace('__PAYLOAD__',digest).replace('__SIZE__',str(sum(p['size'] for p in lock())//1048576))
    source=archive.with_suffix('.cs')
    source.write_text(script,encoding='utf-8-sig')
    compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    subprocess.run([str(compiler),'/nologo','/target:winexe','/platform:x64','/optimize+','/debug-',
                    '/r:System.Web.Extensions.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:System.IO.Compression.dll',
                    '/r:System.IO.Compression.FileSystem.dll','/win32icon:'+str(ROOT/'jijeokdo/icon.ico'),
                    '/resource:'+str(archive)+',runtime.zip','/out:'+str(out),str(source)],check=True)
    print(out.name,out.stat().st_size,digest)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True,help='Local scratch folder outside the source')
    p.add_argument('--step',choices=['pack','compile','all'],default='all')
    a=p.parse_args()
    out=a.out.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError('Choose an external output directory')
    out.mkdir(parents=True,exist_ok=True)
    z=out/'runtime.zip'
    if a.step!='compile':
        pack(z)
    if a.step!='pack':
        compile_exe(out/(TITLE+'.exe'),z)

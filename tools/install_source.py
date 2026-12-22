"""Prepare a private Python from the verified archive. Never installs system-wide."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROBE = ('import tkinter, ezdxf, shapely, pyproj, yaml, scipy, shapefile, PIL, '
         'requests, rhino3dm, websocket, reportlab, rasterio, DracoPy, aiohttp')


def lock(parts):
    if len(parts) != 33 or parts[0]['kind'] != 'runtime':
        raise ValueError('설치 목록 수 또는 Python 항목을 확인하세요.')
    lines = []
    for row in parts[1:]:
        url, digest = row['url'], row['sha256']
        u = urlsplit(url)
        if not (u.scheme == 'https' and u.netloc == 'files.pythonhosted.org'
                and u.path.startswith('/packages/') and u.path.endswith('/'+row['file'])
                and row['file'].endswith('.whl') and not u.query and not u.fragment
                and not any(ch.isspace() for ch in url) and len(digest) == 64
                and all(c in '0123456789abcdef' for c in digest)):
            raise ValueError('설치 경로 또는 해시를 확인하세요.')
        lines.append(f'{url} --hash=sha256:{digest}')
    return '\n'.join(lines)+'\n'


def inventory(root):
    result = {}
    for path in root.rglob('*'):
        if path.name == '.ready' or path.suffix in ('.pyc','.log') or not path.is_file():
            continue
        info = path.stat()
        result[path.relative_to(root).as_posix()] = [info.st_size, info.st_mtime_ns]
    return result


def main():
    root = Path(sys.executable).resolve().parent
    base = Path(os.environ['LOCALAPPDATA'])/'지적도 및 대지 생성'
    if root.parent != base.resolve() or root.name != 'source-119rc10' or sys.version_info[:3] != (3,12,16):
        raise RuntimeError('이 스크립트는 setup.bat에서 전용 Python으로만 실행하세요.')
    manifest = (ROOT/'dependencies.json').read_bytes()
    key = hashlib.sha256(manifest).hexdigest()
    ready = root/'.ready'
    if sys.argv[1:] == ['check']:
        try:
            saved = json.loads(ready.read_text('utf8'))
            return 0 if saved.get('lock') == key and saved.get('files') == inventory(root) else 1
        except (OSError, ValueError, AttributeError):
            return 1
    if sys.argv[1:] != ['install'] or ready.exists():
        return 1
    parts = json.loads(manifest)
    requirements = root/'pinned-wheels.txt'
    requirements.write_text(lock(parts),encoding='ascii')
    # Direct, hash-locked wheel URLs only. Do not load user pip settings.
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('PIP_', 'PYTHON'))}
    env['PIP_CONFIG_FILE'] = os.devnull
    py = [sys.executable,'-I','-B','-X','utf8']
    pip = py+['-m','pip','--isolated','--disable-pip-version-check','--no-cache-dir']
    subprocess.run(pip+['install','--no-index','--no-deps','--only-binary=:all:',
                        '--require-hashes','--no-warn-script-location','--no-compile','--progress-bar','off','-r',str(requirements)],
                   env=env,cwd=root,check=True)
    subprocess.run(pip+['check'],env=env,cwd=root,check=True)
    subprocess.run(py+['-c',PROBE],env=env,cwd=root,check=True)
    for row in parts[1:]:
        if importlib.metadata.version(row['name']) != row['version']:
            raise ValueError(row['name']+' 버전 불일치')
    ready.write_text(json.dumps(dict(lock=key,files=inventory(root))),encoding='utf8')
    return 0


if __name__ == '__main__':
    sys.exit(main())

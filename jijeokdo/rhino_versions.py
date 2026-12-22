"""Choose local Rhino and the independent archive version for 3DM output."""
from collections import Counter
import os

from . import installed

SUPPORTED = (6, 7, 8)
DEFAULT = 8
_EXE = ('Rhino.exe',)


def _mcneel():
    """McNeel advertises the installation root in the 64-bit registry view."""
    if os.name != 'nt':
        return
    import winreg
    for major in SUPPORTED:
        key = fr'SOFTWARE\McNeel\Rhinoceros\{major}.0\Install'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
                value, kind = winreg.QueryValueEx(handle, 'InstallPath')
            root = installed._path(value) if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else None
            if root:
                yield root / 'System' / 'Rhino.exe'
        except OSError:
            continue


def discover():
    files = installed.candidates(_EXE, ('Rhino */System/Rhino.exe',), ('Rhino ', 'Rhinoceros'))
    files = installed._unique([*_mcneel(), *files, *installed.explicit('rhino', _EXE)], _EXE)
    rows = []
    for path in files:
        build = installed.version(path)
        major = build[0] if build else 0
        supported = major in SUPPORTED
        label = f'Rhino {major}' if major else 'Rhino (버전 미확인)'
        note = f'3DM {major} 자동 저장' if supported else f'{label} · Rhino 6·7·8을 지원합니다.'
        rows.append(dict(path=str(path), label=label, version=major, supported=supported,
                         note=note, build=build))
    rows.sort(key=lambda row: row['path'].casefold())
    rows.sort(key=lambda row: (row['supported'], row['build']), reverse=True)
    seen = Counter()
    for row in rows:
        del row['build']
        label = row['label']
        seen[label] += 1
        if seen[label] > 1:
            row['label'] = f'{label} ({seen[label]})'
    return rows


def resolve():
    return installed.preferred(discover(), 'rhino')


def format_for(row, requested=''):
    """A fixed output format also works on a machine without Rhino."""
    if row is not None and (row.get('version') not in SUPPORTED or not row.get('supported', True)):
        raise ValueError(row.get('note') or 'Rhino 6·7·8을 지원합니다.')
    if requested:
        if requested not in {str(n) for n in SUPPORTED}:
            raise ValueError('3DM 저장 버전은 자동 또는 6·7·8 중 선택하세요.')
        if row and int(requested) > row['version']:
            raise ValueError(f"Rhino {row['version']}에서 3DM {requested} 파일을 열 수 없습니다. 자동 또는 더 낮은 저장 버전을 선택하세요.")
        return int(requested)
    return row['version'] if row else DEFAULT


def target():
    return format_for(resolve(), os.environ.get('SITEPLAN_3DM', ''))


def archive(path):
    """Read just the on-disk archive header, without loading all geometry."""
    import rhino3dm as rh
    version = rh.File3dm.ReadArchiveVersion(str(path))
    if version not in {10 * n for n in SUPPORTED}:
        raise ValueError('3DM 저장 버전을 확인할 수 없습니다.')
    return version // 10


def check(doc, version):
    import rhino3dm as rh
    if (not doc or version not in SUPPORTED or doc.ArchiveVersion != 10 * version
            or doc.Settings.ModelUnitSystem != rh.UnitSystem.Millimeters):
        raise ValueError(f'Rhino {version} 저장 형식 또는 mm 단위 불일치')

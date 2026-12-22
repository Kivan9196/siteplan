"""Windows CAD discovery and the DWG/DXF file generation shared by each release."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

from . import installed


# The keys are ODA File Converter arguments. Values are DWG magic / DXF $ACADVER.
FORMATS = {'ACAD2010': 'AC1024', 'ACAD2013': 'AC1027', 'ACAD2018': 'AC1032'}
_PRODUCTS = {
    'acad.exe': 'AutoCAD', 'acadlt.exe': 'AutoCAD LT', 'gcad.exe': 'GstarCAD',
    'zwcad.exe': 'ZWCAD', 'bricscad.exe': 'BricsCAD',
}
_PATTERNS = (
    'Autodesk/AutoCAD*/acad.exe', 'Autodesk/AutoCAD*/acadlt.exe',
    'Gstarsoft/GstarCAD*/gcad.exe', 'GstarCAD*/gcad.exe',
    'ZWSOFT/ZWCAD*/ZWCAD.exe', 'ZWCAD*/ZWCAD.exe', 'Bricsys/BricsCAD*/bricscad.exe',
)
_AUTOCAD = {
    (18, 0): 2010, (18, 1): 2011, (18, 2): 2012,
    (19, 0): 2013, (19, 1): 2014, (20, 0): 2015, (20, 1): 2016,
    (21, 0): 2017, (22, 0): 2018, (23, 0): 2019, (23, 1): 2020,
    (24, 0): 2021, (24, 1): 2022, (24, 2): 2023, (24, 3): 2024,
    (25, 0): 2025, (25, 1): 2026, (26, 0): 2027,
}


def _release(path: Path, product: str) -> int:
    parts = installed.version(path)
    if product == 'BricsCAD':
        match = re.search(r'\bBricsCAD\s*V(\d\d)\b', str(path.parent), re.I)
        if match:
            return int(match[1])
        return parts[0] if parts and 10 <= parts[0] <= 99 else 0
    # Match the product folder, never a year from an unrelated parent or username.
    family = 'AutoCAD' if product.startswith('AutoCAD') else product
    for folder in reversed(path.parent.parts[-2:]):
        match = re.match(family + r'(?:\s*LT)?[\s_+-]*(20\d\d)(?!\d)', folder, re.I)
        if match:
            return int(match[1])
    if parts and 2000 <= parts[0] <= 2099:
        return parts[0]
    if product.startswith('AutoCAD'):
        return _AUTOCAD.get(parts[:2], 0)
    if product == 'GstarCAD' and parts[:2] == (20, 2):
        return 2020
    return 0


def _format(product: str, release: int) -> str:
    # ZWCAD 2018 gained 2018 DWG support in SP2. Without build proof use 2013.
    # BricsCAD V18 defaults to 2013. Do not guess older third-party versions.
    if product == 'BricsCAD':
        return 'ACAD2018' if release >= 19 else 'ACAD2013' if release == 18 else ''
    if product == 'ZWCAD':
        return 'ACAD2018' if release >= 2019 else 'ACAD2013' if release == 2018 else ''
    if release >= 2018:
        return 'ACAD2018'
    if product.startswith('AutoCAD') and release >= 2010:
        return 'ACAD2013' if release >= 2013 else 'ACAD2010'
    return ''


def _paths(key, names, patterns, words):
    found = installed.candidates(names, patterns, words) + installed.explicit(key, names)
    return sorted(set(found), key=lambda path: str(path).casefold())


def _unique_labels(rows):
    counts = {}
    for row in rows:
        label = row['label']
        counts[label] = counts.get(label, 0) + 1
        if counts[label] > 1:
            row['label'] = f'{label} ({counts[label]})'
    return rows


def discover() -> list[dict]:
    rows = []
    for path in _paths('cad', tuple(_PRODUCTS), _PATTERNS, tuple(_PRODUCTS.values())):
        product = _PRODUCTS[path.name.casefold()]
        number = _release(path, product)
        fmt = _format(product, number)
        version = f'V{number}' if product == 'BricsCAD' else str(number)
        label = f'{product} {version}' if number else f'{product} (버전 미확인)'
        note = (f'DWG·DXF {fmt[4:]} ({FORMATS[fmt]})' if fmt else
                f'{label}의 호환 형식을 확인할 수 없습니다. 다른 CAD를 선택하세요.')
        rows.append(dict(path=str(path), label=label, version=number, product=product,
                         supported=bool(fmt), format=fmt, note=note))

    def priority(row):
        year = row['version'] + (2000 if row['product'] == 'BricsCAD' else 0)
        return -int(row['format'][4:] or 0), -year, row['product']

    return _unique_labels(sorted(rows, key=priority))


def resolve() -> dict | None:
    return installed.preferred(discover(), 'cad')


def format_for(row, requested=''):
    """Validate the same selection in the settings dialog and in the generator."""
    auto = row['format'] if row else 'ACAD2013'
    if requested and requested not in FORMATS:
        raise ValueError('도면 형식은 자동, 2010, 2013, 2018 중에서 선택하세요.')
    if row and requested and requested > auto:
        raise ValueError(f"{row['label']}에서 열 수 있도록 도면 형식을 {auto[4:]} 이하로 선택하세요.")
    return requested or auto


def target() -> str:
    return format_for(resolve(), os.environ.get('SITEPLAN_DWG', ''))


def dxf_version() -> str:
    return FORMATS[target()]


def discover_oda() -> list[dict]:
    names = ('ODAFileConverter.exe',)
    paths = _paths('oda', names, ('ODA/**/ODAFileConverter.exe', 'ODAFileConverter*/ODAFileConverter.exe'),
                   ('ODA File Converter', 'ODAFileConverter'))
    rows = []
    for path in paths:
        parts = installed.version(path)
        if not parts:
            match = re.search(r'(\d+(?:\.\d+)+)', path.parent.name)
            parts = tuple(map(int, match[1].split('.'))) if match else ()
        text = '.'.join(map(str, parts)) if parts else '버전 미확인'
        rows.append(dict(path=str(path), label='ODA File Converter ' + text,
                         version=parts[0] if parts else 0, parts=parts, supported=True,
                         note='변환된 파일의 도면 버전을 검사합니다.'))
    return _unique_labels(sorted(rows, key=lambda r: r['parts'], reverse=True))


def oda() -> str | None:
    row = installed.preferred(discover_oda(), 'oda')
    return row['path'] if row else None


def open_file(path):
    rows = discover()
    row = installed.preferred(rows, 'cad')
    filename = str(Path(path).resolve())
    if row:
        from .preferences import public_env
        subprocess.Popen([row['path'], filename], env=public_env())
    elif not rows:
        os.startfile(filename)
    else:
        raise ValueError('설치된 CAD의 버전을 확인할 수 없습니다. 호환되는 프로그램에서 도면을 열어 주세요.')

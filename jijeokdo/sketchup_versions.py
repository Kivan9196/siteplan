"""Select one installed SketchUp, its own stock template and its own reader."""
from collections import Counter
from pathlib import Path
import re

from . import installed

_EXE = ('SketchUp.exe',)
_PATTERNS = ('SketchUp/SketchUp*/SketchUp/SketchUp.exe',
             'SketchUp/SketchUp*/SketchUp.exe', 'SketchUp*/SketchUp/SketchUp.exe',
             'SketchUp*/SketchUp.exe')
# SketchUp 2021 introduced the modern model container and Ruby 2.7.
MIN_YEAR = 2021


def _year(major):
    if 1 <= major < 100:
        return 2000 + major
    return major if 2000 <= major < 2100 else 0


def _template(directory):
    """Only accept factory Simple templates, including localized names."""
    resources = directory/'Resources'
    if not resources.is_dir():
        resources = directory/'resources'
    try:
        options = [p for p in resources.glob('*/Templates/*.skp')
                   if re.match(r'^Temp01[ab](?:\s|-|$)',p.stem,re.I) and p.is_file()]
    except OSError:
        return None
    return min(options, key=lambda p: (not p.name.lower().startswith('temp01b'),
                                       p.parents[1].name.lower() != 'en-us',
                                       str(p).casefold()), default=None)


def _describe(exe):
    release = installed.version(exe)
    year = _year(release[0]) if release else 0
    template = _template(exe.parent)
    library = exe.with_name('SketchUpAPI.dll')
    problems = []
    if not year:
        problems.append('SketchUp 실행 파일의 버전을 확인할 수 없습니다.')
    elif year < MIN_YEAR:
        problems.append(f'지형·계획고 생성에는 SketchUp {MIN_YEAR} 이상이 필요합니다.')
    if template is None:
        problems.append('설치 폴더의 기본 Simple 템플릿을 찾지 못했습니다.')
    notes = []
    if year == 2021:
        notes.append('구버전의 개별 면 작성 방식으로 대형 모델 생성이 느릴 수 있습니다.')
    if MIN_YEAR <= year < 2023:
        notes.append('실시간 항공영상은 2023 이상에서 표시됩니다.')
    api = installed.version(library) if library.is_file() else ()
    reader = bool(api and _year(api[0]) == year)
    if not reader:
        notes.append('같은 버전의 SketchUpAPI.dll이 없어 SKP 직접 읽기가 제한됩니다.')
    return dict(path=str(exe), version=year, release=release, supported=not problems,
                label=f'SketchUp {year}' if year else 'SketchUp (버전 미확인)',
                template=str(template) if template else '', api=str(library) if reader else '',
                note=' '.join(problems or notes) or '설치된 버전으로 SKP 저장·재열기')


def discover():
    paths = installed.candidates(_EXE, _PATTERNS, ('SketchUp',))
    paths = paths + installed.explicit('sketchup', _EXE)
    # Uninstall entries can point at an InstallShield cache named SketchUp.exe.
    paths = [p for p in paths if not any(part.casefold() == 'installshield installation information'
                                        for part in p.parts)]
    rows = [_describe(p) for p in sorted(set(paths), key=lambda path: str(path).casefold())]
    rows.sort(key=lambda r: (r['version'],r['supported'],r['release'],bool(r['api'])), reverse=True)
    labels = Counter()
    for row in rows:
        name = row['label']
        labels[name] += 1
        if labels[name] > 1:
            row['label'] = f'{name} ({labels[name]})'
    return rows


def resolve():
    return installed.preferred(discover(), 'sketchup')


def require():
    row = resolve()
    if row is None:
        raise ValueError(f'SketchUp {MIN_YEAR} 이상 설치와 기본 Simple 템플릿을 확인하세요. '
                         '데이터 설정 → 출력 버전에서 실행 파일을 선택할 수 있습니다.')
    return row


def verify_runtime(exe, version):
    """Refuse a successful build/reopen report from a different installation year."""
    release = installed.version(Path(exe))
    major = str(version).split('.')[0]
    if not release or not major.isdecimal() or _year(int(major)) != _year(release[0]):
        raise ValueError('선택한 SketchUp과 실제 SKP 생성·재열기 버전이 다릅니다.')

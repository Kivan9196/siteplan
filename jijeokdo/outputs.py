"""Output policy shared by the setup dialog and command line."""
from __future__ import annotations
import os
from . import installed

PROGRAMS = tuple(installed.LABELS)
KEYS = (*PROGRAMS, '3dm', 'dwg')
TITLES = {'sketchup':'SketchUp', 'rhino':'Rhino', 'cad':'CAD', 'oda':'DWG 변환기'}
FALLBACK = {'sketchup':'SKP 생성 불가', 'rhino':'3DM 파일만 저장', 'cad':'기본 형식 사용', 'oda':'DXF만 저장'}


def activate(profile):
    for key in KEYS:
        name = 'SITEPLAN_' + key.upper()
        if profile.get(key):
            os.environ[name] = profile[key]
        else:
            os.environ.pop(name, None)


def discover(profile):
    from . import sketchup_versions as sk, rhino_versions as rh, cad_versions as cad
    with installed.preview(profile):
        return {'sketchup':sk.discover(), 'rhino':rh.discover(),
                'cad':cad.discover(), 'oda':cad.discover_oda()}


def describe(profile, rows):
    """Resolve draft settings without mutating the applied profile or worker environment."""
    from . import rhino_versions as rh, cad_versions as cad
    selected, errors, labels, formats = {}, {}, {}, {}
    for key, found in rows.items():
        try:
            row = installed.choose(found, key, profile.get(key))
            selected[key] = row
            labels[key] = row['label'] if row else FALLBACK[key]
        except ValueError as exc:
            selected[key] = None
            labels[key] = '다시 선택'
            errors[key] = str(exc)
    for key, program, fn in (('3dm','rhino',rh.format_for), ('dwg','cad',cad.format_for)):
        if program not in errors:
            try:
                formats[key] = fn(selected[program], profile.get(key, ''))
            except ValueError as exc:
                errors[key] = str(exc)
    skp = labels['sketchup']
    model = '3DM ' + str(formats.get('3dm','확인 필요'))
    drawing = 'DWG·DXF' if selected['oda'] else 'DXF'
    drawing += ' ' + formats['dwg'][4:] if 'dwg' in formats else ' 확인 필요'
    return selected, labels, errors, '  ·  '.join((skp, model, drawing))


def validate(profile):
    if any(not isinstance(profile.get(k,''),str) or '\0' in profile.get(k,'') for k in KEYS):
        raise ValueError('출력 버전 설정을 확인하세요.')
    if any(profile.get(k) for k in KEYS):
        errors = describe(profile,discover(profile))[2]
        if errors:
            raise ValueError(next(iter(errors.values())))

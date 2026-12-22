"""Site elements the user can leave out of the SketchUp model (④ 대지요소 체크박스).

The keys travel as ``model --off a,b`` → input.json ``off`` → model.json ``elements`` (the
keys left on). Everything is on by default, so a run without the option, or an older
input.json, builds as before. A key added later is on unless the user turns it off.
Terrain, the site, cadastral lines and buildings are not elements: they are the model.
"""
# UI default is opt-in. The CLI keeps the original all-on behaviour.
MARKS = (
    ('centre', '중앙선'),
    ('lane_lines', '차선'),
    ('edge', '길가장자리선'),
    ('stop', '정지선'),
    ('crosswalk', '횡단보도'),
    ('guide', '교차로 유도선'),
    ('no_change', '진로변경 제한선'),
    ('no_parking', '주정차 금지선'),
    ('safety', '안전지대'),
    ('bumps', '과속방지턱'),
    ('uturn', '유턴구역선'),
    ('exclusive', '전용차로선'),
    ('other_lines', '기타 노면선'),
)
MARK_KEYS = tuple(k for k, _ in MARKS)
LINE_KEYS = tuple(k for k in MARK_KEYS if k not in ('crosswalk','bumps'))
LINE_KIND = {'501':'centre', '502':'uturn', '503':'lane_lines', '504':'exclusive',
             '505':'edge', '506':'no_change', '515':'no_parking', '516':'no_parking',
             '525':'guide', '530':'stop', '531':'safety'}
REVIEW_CODES = ('501','503','515')

def line_key(kind):
    return LINE_KIND.get(str(kind), 'other_lines')

ELEMENTS = (
    *((k, label, '노면표시') for k, label in MARKS),
    ('walk', '보도', '도로'),
    ('guards', '가드레일', '도로'),
    ('median', '중앙분리대', '도로'),
    ('lights', '가로등', '도로'),
    ('street_trees', '가로수', '도로'),
    ('park_trees', '공원 수목', '주변'),
    ('underpass', '지하차도 진입부 추정', '도로'),
    ('decks', '고가·교량 상판', '주변'),
    ('water_surface', '수면', '수계'),
    ('water_shore', '물가 경계', '수계'),
    ('water_candidate', '위성 물 후보 검토선', '수계'),
    ('skirts', '건물 하부 접합부', '주변'),
    ('review', '검토용 선·점 (숨김 태그)', '주변'),
)
KEYS = tuple(k for k, _, _ in ELEMENTS)
LABELS = {k: label for k, label, _ in ELEMENTS}
GROUPS = ('노면표시', '도로', '수계', '주변')
WATER_KEYS = tuple(k for k, _, group in ELEMENTS if group == '수계')


def expand(off):
    keys = set(off or ())
    for alias, group in [('lanes', LINE_KEYS), ('markings', MARK_KEYS)]:
        if alias in keys:
            keys.remove(alias)
            keys.update(group)
    return keys


def parse(text):
    """'a, b' → sorted keys to leave out. An unknown key raises ValueError."""
    off = sorted(expand(t.strip() for t in (text or '').split(',') if t.strip()))
    bad = [k for k in off if k not in KEYS]
    if bad:
        raise ValueError('알 수 없는 대지요소 ' + ', '.join(bad) + ' · 가능한 값 ' + ', '.join(KEYS))
    return off


def enabled(off=()):
    """Keys left on, in window order."""
    off = expand(off)
    return [k for k in KEYS if k not in off]

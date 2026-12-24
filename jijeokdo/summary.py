"""도곽 옆 개요. 상세 항목은 보고서에서 원래 순서대로 보존한다."""
import re
from .vworld import ROAD_FACIL


def fields(lines):
    """한 줄 TEXT용으로 잘라 두었던 연속 행을 복원한다."""
    rows = []
    for line in lines:
        if line.startswith('    ') and rows:
            rows[-1][1] += ' / ' + line.strip()
            continue
        name, sep, value = line.strip().partition(' : ')
        if sep:
            rows.append([name, value])
        elif not line.startswith('['):
            rows.append(['', line.strip()])
    return rows


def sections(lines):
    rows = fields(lines)
    d = dict(rows)
    site, plan, rules, notes = [], [], [], []
    source = d.get('※ 출처', '')
    failed = re.search(r'(\d+)필지 조회 실패', source)
    count = re.search(r'(?:대지 안 |조회 성공 )(\d+)필지', source)
    if count:
        ok = int(count[1])
        miss = int(failed[1]) if failed else 0
        site.append(('필지 조회', f'{ok} / {ok + miss}필지   미조회 {miss}필지' if miss else f'{ok}필지'))
    designations = [x for k, v in rows if k in ('「국토계획법」 지역·지구등', '다른 법령 지역·지구등')
                    for x in v.split(' / ') if '지구단위계획' in x]
    for key, value in rows:
        if key == '소재지':
            site.insert(0, (key, re.sub(r' \(대지 안 \d+필지\)$', '', value)))
        elif '면적' in key:
            label = key.replace('사업대상지 면적', '대지면적').replace('도로 확폭 면적', '도로 확폭')
            site.append((label, value.replace(' (CAD 실측)', '')))
        elif key in ('지목', '근거', '건폐율', '용적률', '※ 출처', '토지특성'):
            continue
        elif not key:
            if value.startswith('※'):
                notes.append(value)
            continue
        elif key == '「국토계획법」 지역·지구등':
            entries = value.split(' / ')
            roads = [x for x in entries if ROAD_FACIL.search(x)]
            rest = [x for x in entries if x not in roads and '지구단위계획' not in x]
            if rest:
                plan.append(('지역·지구', ' · '.join(rest)))
            if roads:
                # 도로 등급과 저촉 여부를 남기고 폭 구간은 상세표에서 확인한다.
                plan.append(('계획도로', ' · '.join(re.sub(r'\(폭 [^)]*\)', '', x) for x in roads)))
        elif key == '지구단위계획':
            if failed and value == '해당없음':
                value = '확인 필요'
            plan.append((key, ' · '.join(dict.fromkeys(designations)) if designations else value))
        elif key == '다른 법령 지역·지구등':
            restrictions = [x for x in value.split(' / ') if x not in designations]
            if restrictions:
                extra = f' 외 {len(restrictions)-3}건 (보고서)' if len(restrictions) > 3 else ''
                plan.append(('기타 규제', ' · '.join(restrictions[:3]) + extra))
        elif key in ('공지 기준','대지안의 공지'):
            continue
        else:
            label = {'도시계획시설 저촉': '시설 저촉'}.get(key, key)
            plan.append((label, value.replace(' / ', ' · ')))

    # 조례가 미등록이면 시행령 범위를 승인 수치처럼 싣지 않는다.
    def rates(label):
        return [re.sub(r' +\(.*$', '', x) for x in d.get(label, '미입력').split(' / ')]

    b, f = rates('건폐율'), rates('용적률')
    if all('조례 확인 필요' in x for x in b + f):
        rules.append(('건폐율·용적률', '조례 확인 필요'))
    elif len(b) == len(f) == 1:
        rules.append(('건폐율·용적률', b[0] + ' / ' + f[0]))
    else:
        for label, rates_ in [('건폐율', b), ('용적률', f)]:
            rules.append((label, ' · '.join(rates_)))
    offsets = [v.replace('으로부터 대지안의 공지', '') for k, v in rows
               if not k and '으로부터 대지안의 공지' in v]
    if offsets:
        rules.append(('대지안의 공지', ' · '.join(offsets)))
    elif d.get('대지안의 공지'):
        rules.append(('대지안의 공지',d['대지안의 공지']))
    if d.get('공지 기준'):
        rules.append(('공지 기준',d['공지 기준']))
    if source:
        origin = source.split(', 조회')[0].split('(대지 안')[0].split('(조회 성공')[0].replace('국토교통부 토지이용계획 API', '국토부 토지이용계획')
        date = re.search(r'\d{4}-\d{2}-\d{2}', source)
        notes.append('  |  '.join([origin] + ([date[0]] if date else []) + ['검토용']))
    order = ['용도지역', '지역·지구', '지구단위계획', '계획도로']
    plan.sort(key=lambda row: order.index(row[0]) if row[0] in order else len(order))
    return [('대지 개요', site), ('토지이용계획', plan), ('건축 기준', rules)], notes


def wrap(value, width, measure):
    while value:
        if measure(value) <= width:
            yield value
            return
        lo, hi = 1, len(value)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if measure(value[:mid]) <= width:
                lo = mid
            else:
                hi = mid
        cut = value.rfind(' · ', 0, lo + 1)
        if cut < 1:
            cut = value.rfind(' ', 0, lo + 1)
        cut = cut if cut > 0 else lo
        yield value[:cut].rstrip(' ·')
        value = value[cut:].lstrip(' ·')

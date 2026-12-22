"""Compare level pads on the stored, clipped site TIN. All lengths in metres."""
import csv
import math
from . import rhino_grade as g

TITLES={'earth':'최소 토공','balance':'절성토 균형','wall':'최소 옹벽','access':'최소 진입 단차','cost':'최소 입력 비용'}
COLUMNS={'level':'계획 EL(m)','cut':'절토(㎥)','fill':'성토(㎥)','earth':'합계(㎥)','balance':'불균형(㎥)',
         'wall':'옹벽 1면(㎡)','high':'최대 단차(m)','access':'차량 단차(m)','walk':'보행(%)','cost':'비용(원)'}


def entries(data,kinds):
    return [(i,row) for i,row in enumerate(data.get('grading',{}).get('edges',[])) if row[6] in kinds]


def entrances(data):
    vehicle=entries(data,('도로','차도'))
    walk=entries(data,('보도',)) or vehicle
    return vehicle,walk


def _access(rows,index):
    if index is not None:
        for i,row in rows:
            if index==i:
                return i,row
        raise ValueError('선택한 접도 구간이 없습니다.')
    if not rows:
        return None,None
    # Closest frontage sample to the site origin, independent of candidate level.
    return min(rows,key=lambda item:math.hypot(item[1][0]+item[1][2],item[1][1]+item[1][3]))


def _wall(edges,z):
    area=high=0.
    for a,b in edges:
        u,v=z-a[2],z-b[2]
        dz=(abs(u)+abs(v))/2 if u*v>=0 else (u*u+v*v)/(2*(abs(u)+abs(v)))
        area+=dz*math.dist(a[:2],b[:2])
        high=max(high,abs(u),abs(v))
    return area,high


def compare(data,*,center=None,step=.1,count=5,vehicle=None,walk=None,run=None,rates=None,priority='earth'):
    base=g.plan(data)
    balance=base['balance']
    center=balance if center is None else g._finite(center)
    step=g._finite(step)
    if not .001<=step<=10 or type(count)!=int or not 1<=count<=50:
        raise ValueError('한쪽 단계 1~50개와 간격 0.001~10m를 입력하세요.')
    if priority not in TITLES:
        raise ValueError('비교 기준을 선택하세요.')
    if run is not None and g._finite(run)<=0:
        raise ValueError('보행 유효 수평거리는 양수여야 합니다.')
    if rates is not None:
        rates=list(map(g._finite,rates))
        if len(rates)!=3 or min(rates)<0 or not any(rates):
            raise ValueError('절토·성토·옹벽 단가를 모두 입력하세요. 미포함 항목은 0으로 입력합니다.')
    vehicle_rows,walk_rows=entrances(data)
    vi,vr=_access(vehicle_rows,vehicle)
    wi,wr=_access(walk_rows,walk)
    z0=data['origin'][2]
    tris=data['grading']['inside']
    border=list(g._boundary(tris))
    levels={round(center+i*step,3) for i in range(-count,count+1)}
    levels.add(round(balance,3))
    rows=[]
    areas=[(abs(g._signed_area(t)),[x[2] for x in t]) for t in tris]
    for level in sorted(levels):
        z=level-z0
        cut=fill=0.
        for a,heights in areas:
            cut+=g._positive(a,(h-z for h in heights))
            fill+=g._positive(a,(z-h for h in heights))
        wall,high=_wall(border,z)
        cost=None if rates is None else g._finite(cut*rates[0]+fill*rates[1]+wall*rates[2])
        rows.append(dict(level=level,cut=cut,fill=fill,earth=cut+fill,balance=abs(cut-fill),
                         wall=wall,high=high,access=z-vr[5] if vr else None,
                         walk=100*(z-wr[5])/float(run) if wr and run is not None else None,cost=cost))
    if rows[0][priority] is None:
        raise ValueError('비용은 단가 3개, 차량 단차는 도로 접점이 있어야 비교할 수 있습니다.')
    best=min(rows,key=lambda r:(abs(r[priority]),r['earth'],r['balance'],r['wall']))
    return dict(rows=rows,recommended=best['level'],balanceEl=balance,priority=priority,
                vehicle=vi,walk=wi,run=run,rates=rates,
                vehicleEl=vr[5]+z0 if vr else None,walkEl=wr[5]+z0 if wr else None)


NOTES=('대지 안 수직 경계와 평탄한 계획면을 기준으로 비교합니다. 옹벽은 대지 외곽·중정의 지형 대비 수직 투영 1면입니다.',
       '접도 구간 바깥 0.5m에서 구한 지형과 계획고 차이입니다. 보행은 그 차이를 입력한 수평거리로 나눈 평균 기울기입니다.',
       '자동은 원점에서 가까운 접도 구간입니다. 실제 출입구·경사로와 다를 수 있으며 인허가 판정에 사용할 수 없습니다.',
       '비용은 입력한 단가만 반영한 개략값입니다. 토량 변화율·운반·기초·배수 등은 포함하지 않습니다.')


def save(result,path):
    from .auto_history import store
    store(path,'계획고비교.json',result)
    with (path/'계획고비교.csv').open('x',encoding='utf-8-sig',newline='') as stream:
        w=csv.writer(stream)
        w.writerow(['추천',*COLUMNS.values()])
        for r in result['rows']:
            w.writerow([TITLES[result['priority']] if r['level']==result['recommended'] else '',
                        *['' if r[k] is None else round(r[k],4) for k in COLUMNS]])
        w.writerow(['차량 구간 번호',result['vehicle'],'보행 구간 번호',result['walk'],'보행 거리(m)',result['run']])
        w.writerow(['절토 원/㎥','성토 원/㎥','옹벽 원/㎡'])
        w.writerow(result['rates'] or [])
        for note in NOTES:
            w.writerow([note])

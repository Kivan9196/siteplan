"""Vector section sheets. DXF geometry is 1:1 mm, PDF uses independent view scales."""
from pathlib import Path
import os
from jijeokdo.cad_versions import dxf_version

COLORS={'building':'BACAD4','cut':'E17552','fill':'5A9FE0','terrain':'334D47','water':'32A5CE',
        'road':'916739','wall':'B84B3C','plan':'007E67'}
NAMES=dict(building='기존 건물',cut='절토',fill='성토',terrain='현황 지형',water='수면',road='지표 도로',wall='경계 단차',plan='계획면')


def shapes(s):
    for key in COLORS:
        for obj in s[key]:
            yield key,obj['xy'] if key=='building' else obj


def dxf(rows,path):
    import ezdxf
    doc=ezdxf.new(dxf_version(),units=4)
    m=doc.modelspace()
    for key,color in COLORS.items():
        layer=doc.layers.add('SITEPLAN_'+key.upper())
        layer.rgb=tuple(bytes.fromhex(color))
    doc.layers.add('SITEPLAN_NOTE')
    doc.styles.add('SITEPLAN',font='malgun.ttf')
    shift=0.
    for s in rows:
        def note(x,y,text):
            m.add_text(text,height=max(35,s['length']*2.4),dxfattribs={'layer':'SITEPLAN_NOTE','style':'SITEPLAN'}).set_placement(((shift+x)*1000,y*1000))
        top=max(y for _,pts in shapes(s) for x,y in pts)
        note(0,top+max(1,s['length']*.013),f"{s['name']}   L={s['length']:.2f}m    "+('현황' if s['level'] is None else f"EL {s['level']:.3f}m"))
        for key,pts in shapes(s):
            xy=[((shift+x)*1000,y*1000) for x,y in pts]
            attrs=dict(layer='SITEPLAN_'+key.upper())
            if key in ('cut','fill'):
                hatch=m.add_hatch(color=256,dxfattribs=attrs)
                hatch.paths.add_polyline_path(list(dict.fromkeys(xy)),is_closed=True)
                hatch.rgb=tuple(bytes.fromhex(COLORS[key]))
            else:
                m.add_lwpolyline(xy,close=key=='building',dxfattribs=attrs)
        for i,((x,z),(_,el)) in enumerate(s['wall']):
            note(x,max(z,el)+(i%2+1)*max(.12,s['length']*.005),f'H {abs(el-z):.3f} m')
        shift+=s['length']+max(10,s['length']*.22)
    doc.saveas(path)
    check=ezdxf.readfile(path)
    if check.units!=4 or check.audit().has_errors:
        raise ValueError('단면 DXF 재열기 검사에 실패했습니다.')


def pdf(rows,path,data):
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.colors import HexColor
    for font,name in [('K','malgun.ttf'),('KB','malgunbd.ttf')]:
        pdfmetrics.registerFont(TTFont(font,str(Path(os.environ['WINDIR'])/'Fonts'/name)))
    c=canvas.Canvas(str(path),pagesize=(1190,842))
    c.setAuthor('')
    c.setCreator('지적도 및 대지 생성')
    c.setTitle('지적도 및 대지 생성 · 대지 종횡단면')
    def text(x,y,value,size=11,ink='203F49',bold=False):
        c.setFillColor(HexColor('#'+ink))
        c.setFont('KB' if bold else 'K',size)
        c.drawString(x,y,str(value))
    def line(x,y,u,v,color='D6E1E4',w=.6):
        c.setStrokeColor(HexColor('#'+color))
        c.setLineWidth(w)
        c.line(x,y,u,v)
    def view(s,lo,hi,y,h,detail):
        left,right=95,1132
        terrain=[p for k,pts in shapes(s) if k not in ('building','fill','cut') for p in pts if lo<=p[0]<=hi]
        pts=terrain if detail and terrain else [p for k,pts in shapes(s) for p in pts]
        lower,upper=min(p[1] for p in pts),max(p[1] for p in pts)
        gap=max(.45,(upper-lower)*.10)
        lower-=gap
        upper+=gap
        X=lambda x:left+(x-lo)/(hi-lo)*(right-left)
        Y=lambda z:y+(z-lower)/(upper-lower)*h
        for i in range(5):
            z=lower+i*(upper-lower)/4
            line(left,Y(z),right,Y(z))
            text(45,Y(z)-3,f'{z:.2f}',9,'506879')
        for i in range(11):
            x=lo+(hi-lo)*i/10
            line(X(x),y,X(x),y+h,'E1E9ED')
            text(X(x)-10,y-16,f'{x:.1f}',9,'506879')
        c.saveState()
        crop=c.beginPath()
        crop.rect(left,y,right-left,h)
        c.clipPath(crop,stroke=0)
        for k,coords in shapes(s):
            if detail and k=='building':
                continue
            if min(p[0] for p in coords)>hi or max(p[0] for p in coords)<lo:
                continue
            color=HexColor('#'+COLORS[k])
            c.setLineWidth(3.0 if k=='road' else 1.8 if k in ('wall','plan') else 1.25)
            c.setFillColor(color)
            c.setStrokeColor(color)
            p=c.beginPath()
            p.moveTo(X(coords[0][0]),Y(coords[0][1]))
            for x,z in coords[1:]:
                p.lineTo(X(x),Y(z))
            solid=k in ('cut','fill','building')
            if solid:
                p.close()
            c.drawPath(p,fill=int(solid),stroke=int(not solid))
        c.restoreState()
        for i,((x,z),(_,el)) in enumerate(s['wall'][:8]):
            if not detail or not lo<=x<=hi:
                continue
            xx=left+i*(right-left)/min(len(s['wall']),8)
            line(X(x),Y(max(el,z)),X(x),y+h+6,'B84B3C',.7)
            line(X(x),y+h+6,xx+10,y+h+17,'B84B3C',.7)
            text(xx,y+h+20,f'{i+1}   H {abs(el-z):.3f} m',10,'9E342C',True)
    for page,s in enumerate(rows,1):
        el=s['level']
        level='현황 단면' if el is None else f'계획 EL {el:.3f} m'
        text(46,797,f"지적도 및 대지 생성  |  대지 단면     {s['name']} — {s['name']}′",22,'153D49',True)
        text(800,800,str(data.get('address',''))[:30],13)
        text(1093,800,f'{page:02} / {len(rows):02}',11,'137B69',True)
        text(47,770,f"{level}      길이 {s['length']:.2f} m      로컬 XY   ({s['ends'][0][0]:.2f}, {s['ends'][0][1]:.2f})   →   ({s['ends'][1][0]:.2f}, {s['ends'][1][1]:.2f})",12)
        line(46,753,1143,753,'137B69',1.3)
        text(46,725,'01    주변 현황과 계획면',14,'137B69',True)
        text(913,725,'세로  EL(m)     /     가로  시작점 거리(m)',10)
        view(s,0,s['length'],452,245,False)
        detail=bool(s['site'])
        text(46,396,'02    대지 경계 확대' if detail else '02    지표와 도로',14,'137B69',True)
        if detail:
            lo=min(a for a,b in s['site'])
            hi=max(b for a,b in s['site'])
            pad=max(2,(hi-lo)*.35)
            lo,hi=max(0,lo-pad),min(s['length'],hi+pad)
        else:
            lo,hi=0,s['length']
        view(s,lo,hi,148,194,True)
        for i,k in enumerate(COLORS):
            x=48+i*139
            line(x,92,x+20,92,COLORS[k],5)
            text(x+26,88,NAMES[k],10)
        text(47,55,'수평·수직 배율은 각 뷰에 맞춰 독립 조정했습니다. 도로는 지표면 기준입니다. 건물은 원본 매스 높이로 표시하며 층수 추정을 포함할 수 있습니다.',10)
        note='정밀 지형이 없어 계획 단면을 생략했습니다.' if data.get('flat') or data.get('regional') else '계획은 수직 경계 기준입니다. H는 지형과 계획면의 높이 차이며 구조물 설계 높이와 다를 수 있습니다.'
        text(47,35,note+'  상세 좌표와 전체 단차는 단면.json에 있습니다.',10,'486572')
        c.showPage()
    c.save()

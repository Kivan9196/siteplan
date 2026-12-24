"""A separate, unshifted pair of CAD blocks for coordinate comparison."""
import math
from collections import Counter

from shapely.geometry import LineString, Point, box
from . import draw, topo

MAP = 'JIJEOK_COMPARE_CADASTRE'
TOPO = 'JIJEOK_COMPARE_TOPO'
FRAME = '비교_안내'
PARCEL = '비교_지적선'
NUMBER = '비교_지번'
SITE = '비교_대지경계'
SURVEY = '비교_수치지형도'
CATEGORIES = {
    'A': ('비교_수치_교통', 30), 'B': ('비교_수치_건물', 3),
    'C': ('비교_수치_시설', 253), 'D': ('비교_수치_식생', 94),
    'E': ('비교_수치_수계', 151), 'F': ('비교_수치_지형', 252),
}
SPOT = '비교_수치_표고'
COLORS = {'비교_지적도':4, FRAME:7, PARCEL:4, NUMBER:4, SITE:1, SURVEY:7, SPOT:8, **dict(CATEGORIES.values())}


def paths(doc):
    """Only cartographic linework. Never import foreign blocks, text styles or frames."""
    from ezdxf.path import make_path
    for entity in doc.modelspace():
        code = entity.dxf.layer.upper()
        if code[:1] not in CATEGORIES or not code[1:4].isdigit():
            continue
        kind = entity.dxftype()
        if kind not in ('LINE','POLYLINE','LWPOLYLINE','ARC','CIRCLE','ELLIPSE','SPLINE'):
            continue
        try:
            if kind == 'LINE':
                pts = [entity.dxf.start,entity.dxf.end]
            else:
                pts = make_path(entity).flattening(.02)
            xy = [(p.x,p.y) for p in pts if math.isfinite(p.x) and math.isfinite(p.y)]
            if len(xy) >= 2:
                yield code[0],xy
        except (ArithmeticError,ValueError,TypeError,AttributeError):
            continue


def pieces(geom):
    if geom.is_empty:
        return
    if geom.geom_type == 'LineString':
        if geom.length > .1:
            yield geom
    else:
        for g in getattr(geom,'geoms',()):
            yield from pieces(g)


class Comparison:
    def __init__(self,org,center,bounds):
        self.org,self.center,self.frame = org,center,box(*bounds)
        self.lines,self.spots = [],set()
        self.errors = self.sheets = 0

    def capture(self,doc,lines,spots):
        """Use the source coordinates of each sheet, even without elevation entities."""
        try:
            self._capture(doc,lines,spots)
        except Exception:
            # A malformed optional layer must not suppress the normal elevation map.
            self.errors += 1

    def _capture(self,doc,lines,spots):
        raw = list(paths(doc))
        if not raw and not spots:
            return
        samples = lines or [(pts,0,kind) for kind,pts in raw]
        choice = topo.pick_crs(dict(lines=samples,spots=spots),self.center)
        if choice is None:
            return
        _,convert,_ = choice

        def cad(x,y):
            x,y = convert(x,y)
            return ((x-self.org[0])*topo.S, (y-self.org[1])*topo.S)

        before = len(self.lines)+len(self.spots)
        for kind,points in raw:
            projected = [cad(*point) for point in points]
            if not all(math.isfinite(x) and math.isfinite(y) for x,y in projected):
                continue
            line = LineString(projected)
            if not self.frame.intersects(line):
                continue
            clipped = line if self.frame.covers(line) else line.intersection(self.frame)
            for part in pieces(clipped):
                self.lines.append((kind,list(part.coords)))
        for x,y,z in spots:
            xy = cad(x,y)
            if self.frame.contains(Point(xy)):
                self.spots.add((*xy,z))
        if before < len(self.lines)+len(self.spots):
            self.sheets += 1

    def place(self,doc,parcels,site,cfg,top,gap):
        if not self.lines and not self.spots:
            print('비교도 생략 · 작업 범위 안에 수치지형도 선 또는 표고점이 없습니다. 도엽과 좌표를 확인하세요.')
            return top
        if not parcels:
            print('비교도 생략 · 범위 내 지적 필지가 없습니다.')
            return top
        for layer,color in COLORS.items():
            draw._ensure_layer(doc,layer,color)
        x0,y0,x1,y1 = self.frame.bounds
        w,h = x1-x0,y1-y0
        style = cfg['text']['style']
        m = doc.modelspace()
        title = '지적도 + 수치지형도 비교  |  북쪽 위 · 원본과 같은 축척'
        used = draw.add_title(m,title,x0+w/2,top,w*.013,w*.94,FRAME,style)
        legend_y = top-used-w*.011
        legend = [('지적선',4),('대지경계',1),('건물',3),('도로·교통',30),('지형·시설',252),('수계',151)]
        for i,(name,color) in enumerate(legend):
            x = x0+w*(.070+i*.149)
            m.add_lwpolyline([(x,legend_y),(x+w*.034,legend_y)],
                dxfattribs={'layer':FRAME,'color':color,'const_width':w*.0017})
            draw.add_label(m,name,x+w*.076,legend_y,w*.0087,FRAME,style)
        note = f'국토지리정보원 수치지형도 {self.sheets}장  ·  좌표 기준 중첩  ·  항공사진 이동 보정 제외  ·  도엽 밖은 미표시'
        if self.errors:
            note += f'  ·  읽기 오류 {self.errors}장'
        note_y = legend_y-w*.015
        used = draw.add_title(m,note,x0+w/2,note_y,w*.0075,w*.96,FRAME,style,8)
        map_top = note_y-used-w*.010
        insert = (x0,map_top-h)
        # The two inserts have identical origins, rotation and scale. Both are 2D.
        ground = doc.blocks.new(TOPO,base_point=(x0,y0))
        boundary = doc.blocks.new(MAP,base_point=(x0,y0))
        counts = Counter()
        for kind,points in self.lines:
            closed = len(points)>3 and points[0]==points[-1]
            layer = CATEGORIES[kind][0]
            ground.add_lwpolyline(points[:-1] if closed else points,close=closed,dxfattribs={'layer':layer})
            counts[kind] += 1
        draw.add_spot_heights(ground,sorted(self.spots),min(w*.005,1000),SPOT,style)
        for row,g in parcels:
            for poly in (g.geoms if g.geom_type=='MultiPolygon' else (g,)):
                if poly.geom_type=='Polygon' and not poly.is_empty:
                    draw.draw_poly(boundary,poly,PARCEL)
            if row.get('JIBUN') and not g.is_empty:
                p = g.representative_point()
                draw.add_label(boundary,row['JIBUN'],p.x,p.y,min(cfg['text']['jibun_h'],w*.005),NUMBER,style)
        m.add_blockref(TOPO,insert,dxfattribs={'layer':SURVEY})
        m.add_blockref(MAP,insert,dxfattribs={'layer':'비교_지적도'})
        from shapely.affinity import translate
        draw.draw_poly(m,translate(site,yoff=map_top-y1),SITE,width=w*.00085)
        m.add_lwpolyline([insert,(x1,map_top-h),(x1,map_top),(x0,map_top)],close=True,
                         dxfattribs={'layer':FRAME,'color':8})
        print(f"비교도 생성 · 도엽 {self.sheets}장 · 필지 {len(parcels)}개 · 건물선 {counts['B']}개 · "
              f"교통선 {counts['A']}개 · 수치 선형 {len(self.lines)}개 · 표고 {len(self.spots)}개 · 오류 {self.errors}장")
        return map_top-h-gap

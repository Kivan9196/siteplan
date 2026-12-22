"""지적도 및 대지 생성  |  Land use map for the SketchUp terrain and survey outlines."""
from PIL import Image, ImageDraw
from shapely import get_parts, segmentize
from shapely.ops import unary_union
from jijeokdo.site3d import hydro, hydro_data

LAYERS = {'water':'LT_C_WKMSTRM','parks':'LT_C_UPISUQ153','plans':'LT_C_UPISUQ151'}
COLORS = {0:'#e6e5e1',1:'#87909a',2:'#3d73a8',3:'#649166',4:'#88a774',
          5:'#bad09a',6:'#c8c6bb',7:'#e1b17b',8:'#a2aaab',9:'#d4cbb9',10:'#a76d60',11:'#7d9560'}


def land_code(jibun):
    return {'천':5,'제':11,'공':4,'임':3,'전':5,'답':5,'과':5,'목':5,'체':4,
            '학':6,'철':8,'주':6,'차':6,'도':1}.get((jibun or '').strip()[-1:],0)


def _context(query, area, layers):
    result, warnings = {}, []
    for kind,layer in layers.items():
        parts = []
        try:
            for _,p,g in query(layer):
                if kind=='parks' and not any(k in (p.get('lcl_nam') or '') for k in ('공원','녹지','유원지')):
                    continue
                clipped = g.intersection(area)
                parts.extend(v for v in get_parts(clipped) if v.geom_type=='Polygon' and v.area>.05)
            result[kind] = [g for g in get_parts(unary_union(parts)) if g.geom_type=='Polygon']
        except Exception as exc:
            warnings.append(f'{layer} 조회 미완료 · {type(exc).__name__}')
            result[kind] = []
    return result,warnings


def context(query, area):
    return _context(query, area, LAYERS)


def context_with_hydro(query, area, *, coastline, controls_path=None, satellite=hydro_data.worldcover):
    """Return display/exclusion layers, source warnings and hydrography evidence."""
    hydrography = hydro.resolve(area, query, coastline=coastline, controls_path=controls_path, satellite=satellite)
    layers, warnings = _context(query, area, {k: v for k, v in LAYERS.items() if k != 'water'})
    layers['water'] = [face.polygon for face in hydrography.faces]
    warnings.extend(hydrography.warnings)
    return layers, warnings, hydrography


class LandMap:
    def __init__(self, size, uv):
        self.uv = uv
        self.size = size
        self.raster = Image.new('L',(size,size),0)
        self.pen = ImageDraw.Draw(self.raster)

    def points(self, line):
        return [(round(u*self.size),round(v*self.size)) for u,v in
                (self.uv(x,y) for x,y in line.coords)]

    def polygon(self, poly, code):
        if not code:
            return
        pts = self.points(poly.exterior)
        if not poly.interiors:
            self.pen.polygon(pts,code)
            return
        left,top,right,bottom = (min(x for x,y in pts),min(y for x,y in pts),
                                 max(x for x,y in pts)+1,max(y for x,y in pts)+1)
        mask = Image.new('1',(right-left,bottom-top))
        draw = ImageDraw.Draw(mask)
        draw.polygon([(x-left,y-top) for x,y in pts],1)
        for hole in poly.interiors:
            draw.polygon([(x-left,y-top) for x,y in self.points(hole)],0)
        self.raster.paste(code,(left,top,right,bottom),mask)

    def finish(self, layers, site, contours, center, folder):
        for poly in layers['water']:
            self.polygon(poly,2)
        for poly in get_parts(site):
            if poly.geom_type=='Polygon':
                self.polygon(poly,7)
        self.raster.save(folder/'land.png')
        raster = self.raster.convert('P')
        palette = [0]*768
        for i,color in COLORS.items():
            palette[3*i:3*i+3] = bytes.fromhex(color[1:])
        raster.putpalette(palette)
        rgb = raster.convert('RGB')
        lines = Image.new('L',rgb.size,0)
        draw = ImageDraw.Draw(lines)
        for line in contours:
            pts = [(round(u*self.size),round(v*self.size)) for u,v in
                   (self.uv(x+center[0],y+center[1]) for x,y,z in line)]
            if len(pts)>1:
                draw.line(pts,fill=100,width=1)
        from PIL import ImageChops
        vegetation = self.raster.point([255 if x in (3,4,5) else 0 for x in range(256)])
        rgb.paste('#f2f5ec',(0,0,self.size,self.size),ImageChops.multiply(lines,vegetation))
        rgb.save(folder/'ground.png')


def linework(layers, local):
    return {kind:[[local(x,y) for x,y in segmentize(line.simplify(.25),10).coords]
                  for poly in polys for line in [poly.exterior,*poly.interiors] if line.length>.3]
            for kind,polys in layers.items()}

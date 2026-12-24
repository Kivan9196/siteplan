"""Native Rhino writer for the local site model. No SketchUp dependencies."""
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import zlib

import numpy as np
import rhino3dm as rh

from .rhino_document import Document, ZERO, extrusion
from .rhino_geometry import detail_mesh, fixture, point, slab_mesh, surfaces
from . import bodies, confidence


class Site(Document):
    scene_mode = 'legacy'
    forest_plan = None

    def material(self, key):
        if key not in self.materials:
            mat = rh.Material()
            if isinstance(key, Path):
                raw = key.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                filename = f'siteplan_{digest[:20]}{key.suffix}'
                if filename not in self.textures:
                    Path(filename).write_bytes(raw)
                    if not self.doc.EmbeddedFiles.Add(filename):
                        raise ValueError('지형 이미지 저장 실패')
                    self.textures[filename] = digest
                bitmap = filename
                if self.scene_mode == 'projection':
                    bitmap = rh.Texture()
                    bitmap.FileName = filename
                    bitmap.WrapU = bitmap.WrapV = rh.TextureUvwWrapping.Clamp
                if not mat.SetBitmapTexture(bitmap):
                    raise ValueError('지형 이미지 재질 실패')
                color = (255,255,255,255)
                mat.Name = '대지 지도 ' + digest[:8]
            else:
                color = (*bytes.fromhex(key),255)
                mat.Name = '재질_' + key
            mat.DiffuseColor = color
            index = len(self.doc.Materials)
            self.doc.Materials.Add(mat)
            self.materials[key] = index,color,isinstance(key,Path)
        return self.materials[key]

    def add(self, layer, geo, color, name='', visible=True, fid=None, metadata=None):
        attr = self.attributes(self.layer(layer,visible),str(name or layer),color)
        # Shaded mode needs a flat fallback when the ground uses a bitmap.
        # Geometry mode uses the same solid palette in both display modes.
        if layer in bodies.GROUND and self.scene_mode != 'geometry':
            attr.ObjectColor = {bodies.ROAD:(135,144,154,255),bodies.BLOCK:(230,229,225,255),
                                bodies.SITE:(225,177,123,255)}.get(layer,(144,175,132,255))
        if layer.startswith(('12_계획용','31_계획','32_계획','33_계획','34_계획')):
            attr.SetUserString('siteplan.plan','outer' if layer.startswith('12_') else 'surface')
        if fid is not None:
            attr.SetUserString('siteplan.id',str(fid))
        for key, value in (metadata or {}).items():
            attr.SetUserString('siteplan.'+key,str(value))
        if geo is None or not geo.IsValid or not self.doc.Objects.Add(geo,attr).int:
            raise ValueError(f'Rhino 개체 오류 · {layer} {name}')
        self.stats[type(geo).__name__] += 1
        if isinstance(geo,rh.Mesh):
            self.stats['triangles'] += len(geo.Faces)

    def line(self, layer, pts, lift=0, name='', visible=False):
        pts = list(pts)
        vertices = [point(p,lift) for i,p in enumerate(pts) if not i or p[:3]!=pts[i-1][:3]]
        # A clipped planning line may retrace A-B-A exactly. Rhino rejects
        # two-edge closed polylines. Keep the unique 3D segment without snapping.
        if (layer == '11_계획도로' and len(vertices) == 3
                and tuple(vertices[0]) == tuple(vertices[2])):
            vertices.pop()
            self.stats['retracedPlanLines'] += 1
        if len(vertices)>1:
            self.add(layer,rh.PolylineCurve(vertices),'55636F',name,visible)

    def label(self, layer, p, title):
        self.add(layer,rh.Point(point(p)),'575C60',title,False)
        self.add(layer,rh.TextDot(title,point(p)),'575C60',title,False)

    def surface(self, layer, faces, color, name='', visible=True, up=False):
        geo = surfaces(faces,up)
        if geo is not None:
            self.add(layer,geo,color,name,visible)

    def closed(self, body, material=None, uv=None, label=None):
        geo = slab_mesh(body, uv, sharp=self.scene_mode == 'geometry')
        layer = body['layer']
        if not geo.IsSolid:
            raise ValueError('닫힌 입체 검사 실패 · '+layer+' · '+body['name'])
        self.stats['closedBodies'] += 1
        fields = dict(body=layer, sectionM=body['depth'], upperFaces=body['n'], **confidence.metadata(body.get('confidence','derived')))
        if body['support']:
            fields['supportId'] = body['support']
        if 'role' in body:
            fields['role'] = body['role']
        if 'area' in body:
            fields['areaM2'] = body['area']
        self.add(layer,geo,material or body['color'],label or body['name'],
                 visible=layer!=bodies.EXTRACT,metadata=fields)

    def civil(self, d, ground, patches):
        if self.scene_mode != 'legacy' and patches.exists():
            raise ValueError('새 대지 표현에는 기존 항공사진 타일을 덧씌울 수 없습니다. 영상 투영으로 다시 생성하세요.')
        tiles = json.loads(patches.read_bytes()) if patches.exists() else None
        self.doc.Strings.SetString('siteplan','splitGround','1')
        mapped = hashlib.sha256()
        for row in bodies.generate(d,tiles):
            row['confidence']=confidence.civil(row,d)
            if 'ids' not in row:
                self.closed(row)
                continue
            if self.scene_mode == 'geometry':
                self.closed(row)
                self.stats['terrain'] += row['n']
                continue
            if row['tile'] is None:
                image = ground
                uv = [(p[3],1-p[4]) for p in row['p']]
                if self.scene_mode == 'projection':
                    mapped.update(np.asarray(uv,dtype='<f4').tobytes())
            else:
                i = row['tile']
                tile = tiles[i]
                image = patches.with_name(f'{i}.jpg')
                uv = [((p[0]-tile['x'])/tile['span'][0],1+(p[1]-tile['y'])/tile['span'][1])
                      for p in row['p']]
            self.closed(row,image,uv)
            self.stats['terrain'] += row['n']
        if self.scene_mode == 'projection':
            self.stats['terrainUV'] = mapped.hexdigest()

    def buildings(self,d,want):
        from . import landmarks
        special = landmarks.hidden_ids(d)
        glb = d.get('glbBuildings') or {}
        items = glb.get('items',[]) if glb.get('status')=='applied' else []
        details = {item['index']:item for item in items}
        for i,row in enumerate(d['buildings']):
            name,fid = row['name'],row['id']
            loops = row['loops']
            rings = [np.asarray(loop)*1000 for loop in loops]
            solid = extrusion(rings,row['base']*1000,row['height']*1000)
            if solid is None:
                raise ValueError(f'건물 외곽·중정 또는 높이 확인 필요 · {fid}')
            item = details.get(i)
            detail = None
            if item and item.get('id')==fid and not row['target']:
                try:
                    detail = detail_mesh(item)
                    color = bytes(item['rgb']).hex()
                except (IndexError,KeyError,TypeError,ValueError,OverflowError,zlib.error):
                    detail = None
            if detail is not None:
                self.add('29_건물상세_GLB',detail,color,name,True,fid,confidence.metadata('derived'))
                self.stats['detailObjects'] += 1
            layer = '05_주변건물' if detail is None else '30_건물원본_솔리드'
            linked = fid in special
            if linked:
                layer = landmarks.ORIGINAL
            if row['target']:
                layer = '05_대지내 기존건물'
            meta = {k:row[k] for k in ('heightSource','baseSource') if k in row}
            meta.update(confidence.metadata(confidence.building(row),row.get('estimated')))
            if row.get('heightSurvey'):
                meta['heightSurvey'] = json.dumps(row['heightSurvey'],ensure_ascii=False)
            if row.get('heightEvidence'):
                meta['ledgerId'] = row['heightEvidence']['ledgerId']
            band = self.forest_plan['buildings'][i] if self.forest_plan else None
            color = 'C3A078' if row['target'] else 'F4F3F1'
            if band:
                color = band['wall']
                meta.update(lod=band['tier'],distanceM=band['distanceM'])
            self.add(layer,solid,color,name,detail is None and not linked,fid,meta)
            if self.forest_plan:
                if band:
                    from .forest_rhino import outlines
                    outlines(self,row,band,i)
                continue
            if row['target']:
                continue
            if want('review') and row.get('floors',0)>=4 and math.hypot(*loops[0][0])<350:
                h = row['base']+row['height']*2/row['floors']
                self.line('18_저층부 구분선 추정',[(x,y,h) for x,y in loops[0]+loops[0][:1]],name=name)
        self.stats['heldDetails'] = len(items)-self.stats['detailObjects']

    def place(self, layer, kind, p, color, angle=0, scale=1, height=0, metadata=None, light=False, *, tree=None, slot=None):
        diameter = (metadata or {}).get('crownM')
        if tree:
            color = tree['color']
            # Keep a protected or mid-range tree even in a saved light work set.
            light = light and tree['tier']=='far'
        shared = tree['key'] if tree and not light else diameter
        key = kind,color,height,shared,light
        if key not in self.blocks:
            if tree and not light:
                from .rhino_geometry import forest_fixture
                parts = forest_fixture(self.forest_plan['definitions'][shared],color)
            else:
                parts = fixture(kind,color,height,diameter,light=light)
            attrs = [self.attributes(0,kind,c) for _,c in parts]
            index = self.doc.InstanceDefinitions.Add(f'siteplan_{kind}_{height:g}_{color}'+('_LOD' if light else '')+(f'_{shared}' if shared else ''),kind,ZERO,
                                                     [g for g,_ in parts],attrs)
            if index<0:
                raise ValueError('Rhino 블록 작성 오류 · '+kind)
            self.blocks[key] = index
        xf = rh.Transform.Identity
        a = math.radians(angle)
        if diameter:
            scale = diameter/3.4
            layer = '26_가로수 (측정 치수)'
        xf.M00 = xf.M11 = math.cos(a)*scale
        xf.M01,xf.M10 = -math.sin(a)*scale,math.sin(a)*scale
        xf.M22 = metadata['heightM']/6.9 if diameter else scale
        xf.M03,xf.M13,xf.M23 = (x*1000 for x in p[:3])
        attr = self.attributes(self.layer(layer,True),kind,color)
        if light:
            attr.SetUserString('siteplan.lod','far')
        for k,v in confidence.metadata('record' if metadata else 'estimate').items():
            attr.SetUserString('siteplan.'+k,v)
        if metadata:
            for k,v in metadata.items():
                attr.SetUserString('siteplan.'+k,str(v))
            attr.Name = kind+' · '+str(metadata.get('species') or metadata.get('id') or '등록')
        if tree:
            attr.SetUserString('siteplan.lod',tree['tier'])
            attr.SetUserString('siteplan.forest.slot',slot)
            attr.SetUserString('siteplan.forest.shape','illustrative')
            attr.SetUserString('siteplan.forest.reduced',str(bool(light)))
            for k in ('key','form','distanceM','provenance'):
                attr.SetUserString('siteplan.forest.'+k,str(tree[k]))
        if not self.doc.Objects.AddInstanceObject(self.blocks[key],xf,attr).int:
            raise ValueError('Rhino 블록 배치 오류 · '+kind)
        self.stats['instances'] += 1

    def roads(self,d,want):
        lod={k:set(v) for k,v in d.get('viewPlan',{}).get('repetitions',{}).items()}
        info = d.get('detail',{})
        def tree(family,i):
            return self.forest_plan['trees'][family][i] if self.forest_plan else None
        if want('park_trees'):
            for i,p in enumerate(info.get('trees',[])):
                self.place('16_공원 수목 배치안','공원 수목',p,('62835D','74966A','53775D')[i%3],scale=.8+.06*(i%6),light=i in lod.get('park_trees',()),
                           tree=tree('park_trees',i),slot=f'park_trees:{i}')
        street = d.get('streets',{})
        furniture = street.get('furniture',{})
        if want('lights'):
            sources = {r['index']:r for r in street.get('registered_lights',[])}
            for i,p in enumerate(furniture.get('lights',[])):
                meta = sources.get(i)
                layer = '25_가로등 (등록 위치)' if meta else '25_가로등 (규칙 배치)'
                self.place(layer,'가로등',p,'5D6266',p[3],height=p[4],metadata=meta,light=i in lod.get('lights',()))
        if want('street_trees'):
            sources = street.get('registered_trees',[])
            for i,p in enumerate(furniture.get('trees',[])):
                meta = {k:v for k,v in sources[i].items() if k!='xyz'} if i<len(sources) else None
                layer = '26_가로수 (등록 위치·수종)' if meta else '26_가로수 (규칙 배치)'
                self.place(layer,'가로수',p,('5F8A5A','6E9663','557E57')[i%3],i*47,.85+.05*(i%5),metadata=meta,light=i in lod.get('street_trees',()),
                           tree=tree('street_trees',i),slot=f'street_trees:{i}')

    def write(self,source,output,*,level=None,mode='wall'):
        raw = source.read_bytes()
        d = json.loads(raw)
        self.doc.Strings.SetString('siteplan','modelSHA256',hashlib.sha256(raw).hexdigest())
        del raw
        ground = source.with_name('ground.png')
        digest = hashlib.sha256(ground.read_bytes()).hexdigest()
        self.doc.Strings.SetString('siteplan','groundSHA256',digest)
        if not isinstance(d,dict) or not all(k in d for k in ('origin','nodes','triangles','site','buildings')):
            raise ValueError('지적도 및 대지 생성의 model.json을 선택하세요.')
        self.scene_mode = d.get('scene_mode','legacy')
        if self.scene_mode not in ('legacy','geometry','projection'):
            raise ValueError('저장된 대지 표현 방식을 확인하세요.')
        if self.scene_mode != 'legacy':
            self.doc.Strings.SetString('siteplan','sceneMode',self.scene_mode)
            self.stats['sceneMode'] = self.scene_mode
        if self.scene_mode == 'projection':
            from PIL import Image
            expected = d.get('scene',{}).get('groundSHA256')
            if expected is not None and digest != expected:
                raise ValueError('투영 이미지가 생성 당시 파일과 다릅니다. 원래 ground.png를 복원하세요.')
            with Image.open(ground, formats=['PNG']) as raster:
                raster.verify()
            uv = np.asarray(d['nodes'],dtype=float)[:,3:5]
            if (uv.shape[1] != 2 or not np.isfinite(uv).all() or
                    uv.min() < -1e-5 or uv.max() > 1.00001 or np.ptp(uv,axis=0).min() <= 0):
                raise ValueError('투영 이미지의 지형 좌표 범위를 확인하세요.')
        def want(key):
            return d.get('elements') is None or key in d['elements']
        patches = output.with_name('patches.json')
        if level is not None and patches.exists():
            raise ValueError('계획안은 기본 지형 지도로 작성하세요.')
        self.civil(d,ground,patches)
        for pnu,road,ring in d.get('parcels',[]):
            self.line('03_도로경계' if road else '02_지적경계',ring,.08,pnu)
        for i,ring in enumerate(d['site']):
            name = f'대지경계 {i+1:02d}'
            self.line('04_사업대지',ring,name=name,visible=True)
        from . import forest
        self.forest_plan = forest.plan(d)
        self.buildings(d,want)
        from . import facade, landmarks
        landmarks.draw(self,d)
        facade.draw(self,d,output)
        if want('review'):
            if not d.get('flat'):
                for line in d.get('contours',[]):
                    self.line('06_등고선',line)
                for p in d.get('spots',[]):
                    self.label('07_표고점',p,f"EL {p[2]+d['origin'][2]:.2f}")
            for key,layer in [('water','09_하천망'),('parks','10_공원녹지계획'),('plans','11_계획도로'),('levee','13_제방필지')]:
                for line in d.get('linework',{}).get(key,[]):
                    self.line(layer,line,.12)
            info = d.get('detail',{})
            for title,lines in info.get('lines',{}).items():
                for line in lines:
                    self.line(f'13_{title}경계',line,.1)
            for code,line in info.get('markings',[]):
                self.line('15_노면선 검토',line,.12,f'B2_{code}')
            for title,p in info.get('exits',[]):
                self.label('17_지하철 출입구 위치',p,title)
        self.roads(d,want)
        hydro = d.get('hydro',{})
        for row in hydro.get('surfaces',[]):
            if row.get('shoreOutput'):
                for line in row['shore']:
                    self.line('29_물가 경계',[(x,y,row['height']) for x,y in line],name=row['id'],visible=True)
        for row in hydro.get('candidates',[]):
            for line in row.get('reviewLines',[]):
                self.line('30_위성 물 후보 (WorldCover 2021 검토선)',line,name=row['id'])
        self.doc.Strings.SetString('siteplan','origin5186_m',json.dumps(d['origin']))
        self.doc.Strings.SetString('siteplan','terrain',d.get('source',''))
        glb = d.get('glbBuildings') or {}
        if glb.get('credit') and self.stats['detailObjects']:
            self.doc.Strings.SetString('siteplan','buildingCredit',str(glb['credit']))
        credit = source.with_name('광역지형_출처.txt')
        if d.get('regional') and credit.exists():
            self.doc.Strings.SetString('siteplan','credit',credit.read_text('utf-8-sig'))
        if level is not None:
            from .rhino_grade import plan, draw
            result = plan(d,None if level=='balance' else level,mode)
            draw(self,d,result,ground,outside=False)
            for name in ('01_현황지형','04_사업대지','05_대지내 기존건물'):
                if name in self.layers:
                    self.doc.Layers[self.layers[name]].IsVisible = False
            self.stats['grade'] = {k:v for k,v in result.items() if k!='geometry'}
            self.doc.Strings.SetString('siteplan','grade',json.dumps(self.stats['grade'],allow_nan=False))
        stats = self.finish(output,'mm | EPSG:5186 local axes')
        facade.verify(output,d)
        landmarks.verify(output,d)
        if self.forest_plan or d.get('realSources'):
            saved = rh.File3dm.Read(str(output))
            if self.forest_plan:
                from .forest_rhino import verify
                verify(saved,d,self.forest_plan)
                stats['cityLod'] = self.forest_plan['counts']
            if d.get('realSources'):
                verify_actual(saved,d)
        return stats


def verify_actual(doc, data):
    """Check stored source fields against the corresponding native placements."""
    source = data['streets']
    trees = source.get('registered_trees', [])
    lights = source.get('registered_lights', [])
    buildings = {str(b['id']):b for b in data['buildings'] if b.get('baseSource') or b.get('heightSource')}
    def location(xyz):
        return tuple(round(v*1000, 3) for v in xyz[:3])
    expected = {(str(row['sheet']), str(row['row']), row['species']):location(row['xyz']) for row in trees}
    sizes = {(str(t['sheet']),str(t['row']),t['species']):t for t in trees if t.get('heightM')}
    measured = {(r['id'],r['source']):r for r in lights if r.get('measureSource')}
    lamps = {(row['id'],row['source']):location(source['furniture']['lights'][row['index']]) for row in lights}
    matched = set()
    for obj in doc.Objects:
        attr = obj.Attributes.GetUserString
        if attr('siteplan.species') or attr('siteplan.source'):
            xf = obj.Geometry.Xform
            position = tuple(round(v,3) for v in (xf.M03,xf.M13,xf.M23))
            if attr('siteplan.species'):
                key = tuple(attr('siteplan.'+k) for k in ('sheet','row','species'))
                target = expected.pop(key,None)
                if key in sizes:
                    t = sizes[key]
                    if (any(attr('siteplan.'+k) != t[k] for k in ('sizeSource','sizeId','sizeDate'))
                            or abs(math.hypot(xf.M00,xf.M10)*3.4-t['crownM'])>.0001
                            or abs(math.hypot(xf.M01,xf.M11)*3.4-t['crownM'])>.0001
                            or abs(xf.M22*6.9-t['heightM'])>.0001):
                        raise ValueError('Rhino 가로수 측정 치수·출처 불일치')
            else:
                key = attr('siteplan.id'),attr('siteplan.source')
                target = lamps.pop(key,None)
                if key in measured:
                    r = measured[key]
                    angle,height = source['furniture']['lights'][r['index']][3:]
                    block = doc.InstanceDefinitions.FindId(obj.Geometry.ParentIdefId)
                    top = max(doc.Objects.FindId(v).Geometry.GetBoundingBox(True).Max.Z for v in block.GetObjectIds())
                    if (any(attr('siteplan.'+k) != r[k] for k in ('measureSource','measureDate'))
                            or abs(top*xf.M22-height*1000)>.1
                            or abs(xf.M00-math.cos(math.radians(angle)))>1e-6
                            or abs(xf.M10-math.sin(math.radians(angle)))>1e-6):
                        raise ValueError('Rhino 등주 측정 높이·방향 불일치')
            if target != position:
                raise ValueError('Rhino 등록 위치 또는 출처 불일치')
        if attr('siteplan.heightSource') or attr('siteplan.baseSource'):
            fid = attr('siteplan.id')
            row = buildings.get(fid)
            if not row or fid in matched or any(attr('siteplan.'+k)!=row.get(k,'') for k in ('heightSource','baseSource')):
                raise ValueError('Rhino 건물 자료 출처 불일치')
            box = obj.Geometry.GetBoundingBox(True)
            if abs(box.Max.Z-box.Min.Z-row['height']*1000)>.1 or abs(box.Min.Z-row['base']*1000)>.1:
                raise ValueError('Rhino 기단 또는 건물 높이 불일치')
            matched.add(fid)
    if expected or lamps or matched!=buildings.keys():
        raise ValueError('Rhino 재열기 후 등록자료 누락')


if __name__ == '__main__':
    source,output = map(Path,sys.argv[1:3])
    os.chdir(output.parent)
    options = json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
    print(json.dumps(Site().write(source,output,**options),ensure_ascii=False))

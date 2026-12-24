"""Read back metric shape, pose, stem and closed crowns of per-site blocks."""
import math

import rhino3dm as rh

from .rhino_geometry import point


def outlines(writer,row,band,index):
    for level in band['levels']:
        z = row['base'] + (row['height'] if level=='top' else 0.)
        for ring_index in band['rings']:
            ring = row['loops'][ring_index]
            points = [point((x,y,z)) for x,y in ring]
            if ring[0]!=ring[-1]:
                points.append(points[0])
            writer.add('18_건물 외곽선 (기준 형상)',rh.PolylineCurve(points),'687780',
                       row['name'],visible=False,metadata={'outline':f'{index}:{level}:{ring_index}',
                       'lod':band['tier'],'distanceM':band['distanceM']})


def verify(doc,data,plan):
    positions = {'park_trees':(data.get('detail') or {}).get('trees',[]),
                 'street_trees':((data.get('streets') or {}).get('furniture') or {}).get('trees',[])}
    wanted = {f'{family}:{i}':(tree,positions[family][i])
              for family,items in plan['trees'].items() for i,tree in enumerate(items)}
    lines = {f'{i}:{level}:{ring}' for i,b in enumerate(plan['buildings']) if b
             for level in b['levels'] for ring in b['rings']}
    verified = set()
    for obj in doc.Objects:
        attr = obj.Attributes.GetUserString
        code = attr('siteplan.outline')
        if code:
            if code not in lines:
                raise ValueError('Rhino 건물 외곽선 중복')
            lines.remove(code)
            index,level,ring = code.split(':')
            row = data['buildings'][int(index)]
            path = row['loops'][int(ring)]
            expected = path if path[0]==path[-1] else path+path[:1]
            poly = obj.Geometry
            z = row['base']+(row['height'] if level=='top' else 0.)
            if (not isinstance(poly,rh.PolylineCurve) or poly.PointCount != len(expected) or
                    any(math.dist(tuple(poly.Point(i)),(1000*x,1000*y,1000*z))>.1
                        for i,(x,y) in enumerate(expected))):
                raise ValueError('Rhino 건물 외곽선 위치 불일치')
        slot = attr('siteplan.forest.slot')
        if not slot:
            continue
        if slot not in wanted:
            raise ValueError('Rhino 수목 중복')
        entry,xyz = wanted.pop(slot)
        instance = obj.Geometry
        xf = instance.Xform
        reduced = attr('siteplan.forest.reduced')=='True'
        if (math.dist(tuple(p*1000 for p in xyz[:3]),(xf.M03,xf.M13,xf.M23))>.1 or
                attr('siteplan.lod') != entry['tier'] or (reduced and entry['tier']!='far') or
                any(attr('siteplan.forest.'+k) != str(entry[k]) for k in ('key','form','distanceM','provenance'))):
            raise ValueError('Rhino 수목 수형·거리·배치 불일치')
        check = instance.ParentIdefId,entry['key'],reduced
        if check in verified:
            continue
        block = doc.InstanceDefinitions.FindId(instance.ParentIdefId)
        shapes = [doc.Objects.FindId(i).Geometry for i in block.GetObjectIds()]
        crown = next(m for m in shapes if isinstance(m,rh.Mesh))
        template = plan['definitions'][entry['key']]
        required = 8 if reduced else len(template['faces'])
        if len(shapes)!=2 or not all(m.IsSolid for m in shapes) or len(crown.Faces)!=required:
            raise ValueError('Rhino 수목 입체·면 수 불일치')
        box = crown.GetBoundingBox(True)
        span = [h-l for l,h in zip(box.Min,box.Max)]
        park = slot.startswith('park_trees:')
        d, top = (4600,7000) if park else (3400,6900)
        if max(abs(span[0]-d),abs(span[1]-d),abs(box.Max.Z-top))>.1:
            raise ValueError('Rhino 수목 너비·높이 불일치')
        verified.add(check)
    if wanted or lines:
        raise ValueError('Rhino 재열기 후 외곽선 또는 수목 누락')

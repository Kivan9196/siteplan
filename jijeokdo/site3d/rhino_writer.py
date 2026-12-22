"""Rhino site writer. Run only in the isolated conversion process."""
from collections import Counter, defaultdict
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np
import rhino3dm as rh

from .skp_reader import INCH, Point, Reader, Ref, RGBA, world

from .rhino_document import DEFAULT, P, ZERO, Document, extrusion


def building(s, faces, matrix):
    # Only a vertical prism qualifies. Keep modified or sloped buildings as meshes.
    if len(faces) < 5 or not np.allclose(matrix[[0, 1, 2, 2], [2, 2, 0, 1]], 0):
        return None
    caps = []
    for face in faces:
        z = abs(s.get('FaceGetNormal', face, Point)[2])
        if z > .999999999:
            caps.append(face)
        elif z > 1e-8:
            return None
    if len(caps) != 2:
        return None
    profiles = []
    for cap in caps:
        loops = [s.get('FaceGetOuterLoop', cap)] + s.many(cap, 'InnerLoops', 'Face')
        profiles.append([world([s.vertex(v) for v in s.many(loop, 'Vertices', 'Loop')], matrix)
                         for loop in loops])
    a, b = sorted(profiles, key=lambda rings: rings[0][0, 2])
    def key(rings):
        return sorted(tuple(sorted(map(tuple, np.round(r[:, :2], 5)))) for r in rings)
    if key(a) != key(b) or len(faces) != 2 + sum(map(len, a)):
        return None
    return extrusion(a, a[0][0, 2], b[0][0, 2] - a[0][0, 2])


def chains(segments):
    """Join consecutive standalone SKP edges without crossing a branching junction."""
    edges = list(segments)
    links = defaultdict(list)
    for i, (a, b) in enumerate(edges):
        links[a].append(i)
        links[b].append(i)
    used = set()
    for at in sorted(links, key=lambda p: len(links[p]) == 2):
        for i in links[at]:
            if i in used:
                continue
            line = [at]
            while i not in used:
                used.add(i)
                a, b = edges[i]
                line.append(b if line[-1] == a else a)
                exits = links[line[-1]]
                if len(exits) != 2:
                    break
                i = exits[1] if i == exits[0] else exits[0]
            # Rhino rejects a two-edge A-B-A loop. Retain the two source edges.
            if len(line) == 3 and line[0] == line[-1]:
                yield line[:2]
                yield line[1:]
            else:
                yield line


def block_transform(matrix):
    m = matrix.copy() / matrix[3, 3]
    m[:3, 3] *= INCH
    xf = rh.Transform.Identity
    for i in range(4):
        for j in range(4):
            setattr(xf, f'M{i}{j}', float(m[i, j]))
    return xf


class Writer(Document):
    def material(self, mid):
        if mid not in self.materials:
            mat = rh.Material()
            tex = None
            if mid:
                ref = Ref(mid)
                color = tuple(self.s.get('MaterialGetColor', ref, RGBA))
                name = self.s.string('MaterialGetName', ref)
                tex = self.s.get('MaterialGetTexture', ref, optional=True)
            else:
                color, name = DEFAULT, '기본'
            mat.Name = f'{len(self.materials):03d} {name}'
            mat.DiffuseColor = color
            if tex:
                # The worker's current directory is an empty temporary folder.
                tmp = Path('map.png')
                self.s.call('TextureWriteToFile', tex, b'map.png')
                digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
                filename = f'siteplan_{digest[:20]}.png'
                tmp.replace(filename)
                if ((filename not in self.textures and not self.doc.EmbeddedFiles.Add(filename))
                        or not mat.SetBitmapTexture(filename)):
                    raise ValueError('지형 이미지 내장 실패')
                self.textures[filename] = digest
            index = len(self.doc.Materials)
            self.doc.Materials.Add(mat)
            self.materials[mid] = index, color, bool(tex)
        return self.materials[mid]

    def meshes(self, faces, matrix, inherited, detail):
        chunks = {}
        for face in faces:
            mid = self.s.material(face) or inherited
            _, color, texture = self.material(mid)
            key = None if detail and not texture else mid
            if key not in chunks:
                chunks[key] = ([], [], [], [], Counter())
            xyz, indices, coords, colors, usage = chunks[key]
            points, ids, uv = self.s.triangle_data(face, texture)
            start = len(xyz)
            xyz.extend(points)
            indices.extend(start + i for i in ids)
            if uv:
                coords.extend(uv)
            if detail:
                colors.extend([color] * len(points))
            usage[mid] += len(points)
        for xyz, indices, coords, colors, usage in chunks.values():
            mesh = rh.Mesh()
            mesh.Vertices.UseDoublePrecisionVertices = True
            verts = mesh.Vertices
            # Join equal positions only across faces with the same UV/colour and normal.
            points = world(xyz, matrix)
            tri = np.array(indices).reshape(-1, 3)
            if np.linalg.det(matrix[:3, :3]) < 0:
                tri = tri[:, ::-1]
            normals = np.zeros_like(points)
            if not coords:
                u, v, w = points[tri].transpose(1, 0, 2)
                n = np.cross(v - u, w - u)
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
                normals[tri.ravel()] = np.repeat(np.round(n, 5), 3, axis=0)
            lookup = {}
            remap = []
            for i, pt in enumerate(points.tolist()):
                key = (*pt, *(coords[i] if coords else normals[i]), *(colors[i] if colors else ()))
                if key not in lookup:
                    lookup[key] = verts.Add(P(*pt))
                    if coords:
                        mesh.TextureCoordinates.Add(*coords[i])
                    if colors:
                        mesh.VertexColors.Add(*colors[i][:3])
                remap.append(lookup[key])
            add = mesh.Faces.AddFace
            for a, b, c1 in np.array(remap)[tri].tolist():
                add(a, b, c1)
            mesh.Normals.ComputeNormals()
            mesh.Compact()
            if not mesh.IsValid:
                raise ValueError(f'잘못된 메시 · {mesh.IsValidWithLog()[1][:150]}')
            yield mesh, usage.most_common(1)[0][0]

    def parts(self, e, matrix, layer, name, mid, category=''):
        faces = self.s.many(e, 'Faces')
        if faces:
            solid = building(self.s, faces, matrix) if category == '05' else None
            if solid:
                yield solid, self.attributes(layer, name, mid)
            else:
                if category == '05':
                    self.stats['buildingMesh'] += 1
                for mesh, mat in self.meshes(faces, matrix, mid, category == 'detail'):
                    yield mesh, self.attributes(layer, name, mat)
        for line in chains(self.s.lines(e)):
            curve = rh.PolylineCurve([P(*pt) for pt in world(line, matrix)])
            yield curve, self.attributes(layer, name, mid)
        for item in self.s.many(e, 'GuidePoints'):
            pos = self.s.get('GuidePointGetPosition', item, Point)
            yield rh.Point(P(*world(tuple(pos), matrix))), self.attributes(layer, name, mid)
        for pos, label in self.s.labels(e):
            yield rh.TextDot(label, P(*world(pos, matrix))), self.attributes(layer, name, mid)

    def component(self, instance, matrix, layer, inherited):
        s = self.s
        definition = s.get('ComponentInstanceGetDefinition', instance)
        name = s.string('ComponentDefinitionGetName', definition)
        mid = s.material(instance) or inherited
        key = definition.value, mid
        if key not in self.blocks:
            members = []
            def walk(e, local, material):
                members.extend(self.parts(e, local, 0, name, material))
                for g in s.many(e, 'Groups'):
                    walk(s.get('GroupGetEntities', g), local @ s.transform(g, 'Group'), s.material(g) or material)
                if s.many(e, 'Instances'):
                    raise ValueError('중첩된 사용자 블록은 대지 모델 내보내기에서 지원하지 않습니다.')
            walk(s.get('ComponentDefinitionGetEntities', definition), np.eye(4), mid)
            block = self.doc.InstanceDefinitions.Add(f'siteplan_{len(self.blocks):03d}', name, ZERO,
                                                     [g for g, _ in members], [a for _, a in members])
            if block < 0:
                raise ValueError(f'Rhino 블록 작성 실패 · {name}')
            self.blocks[key] = block
        xf = block_transform(matrix @ s.transform(instance, 'ComponentInstance'))
        uid = self.doc.Objects.AddInstanceObject(self.blocks[key], xf, self.attributes(layer, name, mid))
        if not uid.int:
            raise ValueError('Rhino 블록 배치 실패')
        self.stats['instances'] += 1

    def group(self, g, parent, inherited, layer, category, depth):
        s = self.s
        name = s.string('GroupGetName', g)
        tag, visible = s.layer(g)
        if not depth or tag not in ('Layer0', 'Untagged', '태그 없음'):
            layer = self.layer(tag if tag != 'Layer0' else name, visible)
        if depth == 0:
            category = 'detail' if name.startswith('29_건물상세') else name[:2]
        matrix = parent @ s.transform(g, 'Group')
        mid = s.material(g) or inherited
        entities = s.get('GroupGetEntities', g)
        pid = s.get('EntityGetPersistentID', g, c.c_int64).value
        for geometry, attr in self.parts(entities, matrix, layer, name, mid, category):
            attr.SetUserString('siteplan.SKP.group', str(pid))
            if category in ('05', 'detail'):
                with s.attribute(g, b'id') as ident:
                    if ident:
                        attr.SetUserString('siteplan.id', s.string('TypedValueGetString', ident))
            if not geometry.IsValid or not self.doc.Objects.Add(geometry, attr).int:
                raise ValueError(f'Rhino 개체 작성 실패 · {name}')
            self.stats[type(geometry).__name__] += 1
            if isinstance(geometry, rh.Mesh):
                self.stats['triangles'] += len(geometry.Faces)
            if category == 'detail':
                self.stats['detailObjects'] += 1
        for child in s.many(entities, 'Groups'):
            self.group(child, matrix, mid, layer, category, depth+1)
        for inst in s.many(entities, 'Instances'):
            self.component(inst, matrix, layer, mid)

    def write(self, source, output):
        self.s = Reader()
        with self.s.open(source) as root:
            groups = self.s.many(root, 'Groups')
            if not any(self.s.string('GroupGetName', g) in ('01_현황지형', '29_건물상세_GLB') for g in groups):
                raise ValueError('지적도 및 대지 생성에서 저장한 대지모델.skp를 선택하세요.')
            origin = self.s.origin()
            if origin:
                self.doc.Strings.SetString('siteplan', 'origin5186_m', json.dumps(origin))
            for g in groups:
                self.group(g, np.eye(4), None, 0, '', 0)
        return self.finish(output, 'mm | SketchUp local axes')


if __name__ == '__main__':
    source, output = map(Path, sys.argv[1:3])
    os.chdir(output.parent)
    print(json.dumps(Writer().write(source, output), ensure_ascii=False))

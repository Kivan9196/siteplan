"""Local metre geometry for Rhino. All data enters the document in millimetres."""
import base64
import math
import zlib

import numpy as np
import rhino3dm as rh

from .rhino_document import P, extrusion


def point(p, dz=0):
    return P(p[0]*1000, p[1]*1000, (p[2]+dz)*1000)


def mesh(nodes, faces, uv=None, colors=None):
    m = rh.Mesh()
    verts = m.Vertices
    verts.UseDoublePrecisionVertices = True
    for p in nodes:
        verts.Add(point(p))
    if uv is not None:
        for u, v in uv:
            m.TextureCoordinates.Add(u, v)
    if colors is not None:
        for rgb in colors:
            m.VertexColors.Add(*rgb)
    for indices in faces:
        m.Faces.AddFace(*indices)
    m.Normals.ComputeNormals()
    m.Compact()
    if not m.IsValid:
        raise ValueError('메시 확인 필요 · ' + m.IsValidWithLog()[1][:160])
    return m


def slab_mesh(body, uv=None, *, sharp=False):
    """A slab has two triangulated caps followed by perimeter quads.

    Keep smooth terrain normals within each cap. Share the rim *positions*
    with the wall but not its normals, so side walls don't shade the road
    or footpath as a rounded bevel. Rhino joins coincident topology on read.
    """
    nodes, faces = body['p'], body['f']
    start = 2 * body['n']
    if not sharp or not start or start >= len(faces) or uv is not None:
        return mesh(nodes, faces, uv=uv)
    rim = {}
    walls = [[rim.setdefault(i, len(nodes) + len(rim)) for i in face]
             for face in faces[start:]]
    return mesh(nodes + [nodes[i] for i in rim], faces[:start] + walls)


def surfaces(polys, up=False):
    nodes, faces, lookup = [], [], {}
    for poly in polys:
        ids = []
        for p in poly:
            key = tuple(p[:3])
            if key not in lookup:
                lookup[key] = len(nodes)
                nodes.append(key)
            ids.append(lookup[key])
        for b,c in zip(ids[1:],ids[2:]):
            a = ids[0]
            if len({a,b,c}) < 3:
                continue
            if up:
                p, q, r = nodes[a], nodes[b], nodes[c]
                if (q[0]-p[0])*(r[1]-p[1]) < (q[1]-p[1])*(r[0]-p[0]):
                    b,c = c,b
            faces.append((a,b,c))
    return mesh(nodes, faces) if faces else None


def strip(line, low, high):
    for a,b in zip(line, line[1:]):
        if math.dist(a[:2],b[:2]) >= .001:
            yield [(p[0],p[1],p[2]+z) for p,z in ((a,low),(b,low),(b,high),(a,high))]


def guards(line):
    yield from strip(line,.68,.8)
    for i,(a,b) in enumerate(zip(line,line[1:])):
        length = math.dist(a[:2],b[:2])
        if length < .003:
            continue
        width = min(.06/length,.4)
        for start in ([0,1-width] if i == len(line)-2 else [0]):
            ends = [[x+t*(y-x) for x,y in zip(a,b)] for t in (start,start+width)]
            yield from strip(ends,0,.68)


def _unpack(field, size):
    if not 0 < size <= 128*1024**2:
        raise ValueError('상세 형상 크기 오류')
    decoder = zlib.decompressobj()
    data = decoder.decompress(base64.b64decode(field,validate=True), size+1)
    if not decoder.eof or len(data) != size:
        raise ValueError('상세 형상 크기 불일치')
    return data


def detail_mesh(item):
    n, f = item['vertices'], item['triangles']
    raw = _unpack(item['mesh'],12*(n+f))
    vertices = np.frombuffer(raw,'<f4',count=3*n).reshape(n,3)
    indices = np.frombuffer(raw,'<u4',offset=12*n).reshape(f,3)
    if not n or not f or not np.isfinite(vertices).all() or indices.max() >= n:
        raise ValueError('상세 정점 오류')
    if 'faceColors' not in item:
        return mesh(vertices.tolist(),indices.tolist())
    palette = item['palette']
    swatches = _unpack(item['faceColors'], f)
    # Separate the colour seams so the roof does not bleed onto the walls.
    keys, faces = np.unique(indices.astype('int64')*256 +
                            np.frombuffer(swatches,'u1')[:,None],return_inverse=True)
    return mesh(vertices[keys//256].tolist(),faces.reshape(f,3).tolist(),
                colors=[palette[k%256] for k in keys])


def _post(r, h, sides):
    return extrusion([[(r*math.cos(i*math.tau/sides),r*math.sin(i*math.tau/sides))
                       for i in range(sides)]],0,h)


def _box(x0, y, z, x1, h):
    return extrusion([[(x0,-y),(x1,-y),(x1,y),(x0,y)]],z,h)


def forest_fixture(spec, color):
    """One closed trunk and one smooth, shared, closed crown in local metres."""
    r,h,sides = spec['trunk']
    crown = mesh(spec['nodes'],spec['faces'])
    trunk = _post(1000*r,1000*h,sides)
    if not crown.IsSolid or not trunk or not trunk.IsSolid:
        raise ValueError('Rhino 수목 줄기 또는 수관 입체 확인 실패')
    return [(trunk,'705946'),(crown,color)]


def fixture(kind, color, height, diameter=None, *, light=False):
    if kind == '가로등':
        h = height*1000
        if light:
            return [(_post(90,h,4),'5D6266'),(_box(0,150,h-420,1950,120),'E8E6DC')]
        return [(_post(90,h,8),'5D6266'),(_box(0,40,h-320,1800,80),'5D6266'),
                (_box(1200,150,h-420,1950,120),'E8E6DC')]
    park = kind == '공원 수목'
    r,z,top,bottom = (2.3,4.,7.,1.7) if park else (1.7,4.3,6.9,2.5)
    n=4 if light else 8
    pts = [(r*math.cos(i*math.tau/n),r*math.sin(i*math.tau/n),z) for i in range(n)]
    faces = [tri for i in range(n) for tri in [(i,(i+1)%n,n),((i+1)%n,i,n+1)]]
    crown = mesh(pts+[(0,0,top),(0,0,bottom)],faces)
    return [(_post(160 if park else 120*3.4/(diameter or 3.4),2200 if park else 2600,4 if light else 6),'77644E'),(crown,color)]

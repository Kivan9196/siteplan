import base64
import copy
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import numpy as np
from pyproj import Transformer

from jijeokdo.site3d import glb_buildings


_RINGS = [(0, 0, 11, 7), (25, 0, 13, 8), (50, 0, 8, 12), (75, 0, 8, 7),
          (0, 35, 9, 9), (25, 35, 15, 5), (50, 35, 8, 7), (75, 35, 5, 9),
          (100, 35, 10, 11), (100, 0, 7, 10)]
_FACES = [[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6], [0, 4, 5], [0, 5, 1],
          [1, 5, 6], [1, 6, 2], [2, 6, 7], [2, 7, 3], [3, 7, 4], [3, 4, 0]]


def _vertices(x, y, width, depth):
    local = [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth)]
    return [[a, z, -b] for z in (-.5, 5.5) for a, b in local]


def _glb(path):
    vertices, colors, indices, owners, objects = [], [], [], [], []
    for i, bounds in enumerate(_RINGS):
        offset = len(vertices)
        vertices.extend(_vertices(*bounds))
        if i == 0:
            vertices[-1][1] += 1
        colors.extend([[.12, .12, .12]] * 4 + [[.8, .5, .25]] * 4)
        indices.extend(np.asarray(_FACES) + offset)
        owners.extend([i if i < 9 else -1] * 8)
        objects.extend([i + 100] * 8)
        if i == 4:
            short = len(vertices)
            x, y, _, _ = bounds
            vertices.append([x + .00001, -.5, -y])
            colors.append([.12, .12, .12])
            owners.append(i)
            objects.append(i + 100)
            indices.extend([[offset + 2, offset + 1, offset], [offset, short, offset + 3]])
    terrain = [[-250., 0., -250.], [250., 0., 250.], [250., 0., -250.]]
    views, accessors, content = [], [], bytearray()
    for array, dtype, kind in ((terrain, '<f4', 'VEC3'), (vertices, '<f4', 'VEC3'),
                               (colors, '<f4', 'VEC3'), (indices, '<u4', 'SCALAR')):
        values = np.array(array, dtype=dtype)
        payload = values.tobytes()
        views.append(dict(buffer=0, byteOffset=len(content), byteLength=len(payload)))
        accessors.append(dict(bufferView=len(views) - 1, type=kind, count=values.size if kind == 'SCALAR' else len(values),
                              componentType=5125 if kind == 'SCALAR' else 5126))
        if len(views) == 1:
            accessors[0].update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        content.extend(payload)
    owner = {str(i): n for i, n in enumerate(owners)}
    usage = dict(owner=owner, object=objects, factor={}, base={}, unmatched=1)
    nodes = [dict(name='city-model', children=[1, 2], extras=dict(elevationDatum=dict(
             elevationAtY0_m=17.5, verticalExaggeration=1))), dict(name='terrain', mesh=0),
             dict(name='buildings', mesh=1, extras=dict(usage=usage))]
    meshes = [dict(primitives=[dict(attributes=dict(POSITION=0))]),
              dict(primitives=[dict(attributes=dict(POSITION=1, COLOR_0=2), indices=3, material=0)])]
    doc = dict(asset=dict(version='2.0'), scenes=[dict(nodes=[0])], nodes=nodes, meshes=meshes,
               materials=[dict(pbrMetallicRoughness=dict(metallicFactor=0))], bufferViews=views,
               buffers=[dict(byteLength=len(content))], accessors=accessors)
    payload = json.dumps(doc, separators=(',', ':')).encode()
    payload += b' ' * (-len(payload) % 4)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, 28 + len(payload) + len(content), len(payload), b'JSON')
                     + payload + struct.pack('<I4s', len(content), b'BIN\0') + content)


def _model():
    origin = Transformer.from_crs(4326, 5186, always_xy=True).transform(127.0001, 37.5001)
    rows = []
    for i, (x, y, w, d) in enumerate(_RINGS):
        loops = [[[a * 1.004 + 4.5, b * 1.004 - 2.4] for a, b in ((x, y), (x+w, y), (x+w, y+d), (x, y+d))]]
        rows.append(dict(id=f'B{i}', loops=loops, base=0., height=6., target=i == 2, clipped=i == 6, review=i == 4))
    rows[8]['base'] = 15.
    return dict(origin=[*origin, 17.], radius=145, buildings=rows)


def _decode(item):
    payload = zlib.decompress(base64.b64decode(item['mesh']))
    vertices = np.frombuffer(payload, '<f4', count=item['vertices'] * 3).reshape(-1, 3)
    faces = np.frombuffer(payload, '<u4', offset=item['vertices'] * 12).reshape(-1, 3)
    return vertices, faces


class GLBBuildingsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'city-37.5001_127.0001.glb'
        _glb(self.path)

    def test_alignment_is_independent_and_keeps_protected_height_and_unknown(self):
        model = _model()
        baseline = copy.deepcopy(model)
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        result = glb_buildings.prepare(model, self.path)
        self.assertEqual(model, baseline)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(result['sha256'], digest)
        self.assertEqual(glb_buildings.source_fingerprint(self.path), digest)
        self.assertAlmostEqual(result['alignment']['scale'], 1.004, places=5)
        np.testing.assert_allclose(result['alignment']['shiftM'], [4.5, -2.4], atol=.0002)
        items = {x['index']: x for x in result['items']}
        self.assertEqual(set(items), {0, 1, 3, 4, 5, 7})
        self.assertTrue(items[4]['addressReview'])
        self.assertEqual(result['addressReviewApplied'], 1)
        self.assertEqual(result['heldCounts']['height'], 1)
        vertices, faces = _decode(items[0])
        self.assertEqual(len(faces), items[0]['triangles'])
        np.testing.assert_allclose(vertices.min(axis=0), [4.5, -2.4, 0], atol=.0002)
        self.assertAlmostEqual(float(vertices[:, 2].max()), 7.)

    def test_standalone_preserves_object_and_color_ids_and_removes_invalid_faces(self):
        result = glb_buildings.standalone(self.path)
        self.assertEqual(result['count'], 10, result)
        self.assertEqual(result['sourceOwners'], 9)
        item = result['items'][4]
        self.assertEqual(item['source'], 104)
        self.assertEqual(item['triangles'], 12)
        self.assertEqual(item['degenerateTriangles'], 1)
        self.assertEqual(item['duplicateTriangles'], 1)
        swatches = zlib.decompress(base64.b64decode(item['faceColors']))
        self.assertEqual(len(swatches), 12)
        self.assertGreater(len(set(swatches)), 1)
        self.assertLess(max(swatches), len(item['palette']))
        self.assertEqual(glb_buildings.standalone(self.path, radius=15)['count'], 1)

    def test_distant_invalid_or_fewer_than_six_controls_held(self):
        model = _model()
        model['origin'][0] += 40_000
        result = glb_buildings.prepare(model, self.path)
        self.assertEqual(result['status'], 'held')
        self.assertFalse(result['items'])
        model = _model()
        model['buildings'] = model['buildings'][:5]
        self.assertEqual(glb_buildings.prepare(model, self.path)['status'], 'held')
        bad = self.path.with_name('broken.glb')
        bad.write_bytes(b'x' * 40)
        self.assertNotIn(str(bad), glb_buildings.standalone(bad)['reason'])
        with self.assertRaises(ValueError):
            glb_buildings.source_fingerprint(bad)


if __name__ == '__main__':
    unittest.main()

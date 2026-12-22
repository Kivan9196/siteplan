import base64
import copy
import json
import struct
import unittest
import zlib

import numpy as np
from pyproj import Transformer

from jijeokdo.site3d import vworld_geometry


def _json(value):
    encoded = json.dumps(value, separators=(',', ':')).encode()
    return encoded + b' ' * (-len(encoded) % 4)


def _tile(points, owners, faces, *, draco=False):
    """Build a synthetic B3DM in a Y-up RTC frame from projected metre coordinates."""
    ecef = np.column_stack(Transformer.from_crs(5186, 4978, always_xy=True).transform(*points.T))
    center = ecef.mean(axis=0)
    xyz = (ecef - center)[:, [0, 2, 1]].astype('<f4')
    xyz[:, 2] *= -1
    ids = np.asarray(owners, '<u4').reshape(-1, 1)
    faces = np.asarray(faces, '<u4')
    prim = dict(attributes=dict(POSITION=0, _BATCHID=1), indices=2)
    accessors = [dict(componentType=5126, count=len(points), type='VEC3'),
                 dict(componentType=5125, count=len(ids), type='SCALAR'),
                 dict(componentType=5125, count=faces.size, type='SCALAR')]
    views, data = [], bytearray()
    if draco:
        import DracoPy
        data.extend(DracoPy.encode(xyz.astype(float), faces, quantization_bits=20,
                                  generic_attributes={3: ids}, preserve_order=True))
        views.append(dict(buffer=0, byteLength=len(data)))
        prim['extensions'] = dict(KHR_draco_mesh_compression=dict(
            bufferView=0, attributes=dict(POSITION=4, _BATCHID=3)))
    else:
        for i, array in enumerate((xyz, ids, faces)):
            accessors[i]['bufferView'] = i
            views.append(dict(buffer=0, byteOffset=len(data), byteLength=array.nbytes))
            data.extend(array.tobytes())
    doc = _json(dict(asset=dict(version='2.0'), scenes=[dict(nodes=[0])],
                     nodes=[dict(mesh=0, matrix=np.eye(4).ravel().tolist())],
                     meshes=[dict(primitives=[prim])], accessors=accessors,
                     buffers=[dict(byteLength=len(data))], bufferViews=views))
    data.extend(b'\x00' * (-len(data) % 4))
    header = struct.pack('<4sIII4s', b'glTF', 2, 28 + len(doc) + len(data), len(doc), b'JSON')
    glb = header + doc + struct.pack('<I4s', len(data), b'BIN\x00') + data
    feature = _json(dict(BATCH_LENGTH=int(ids.max()) + 1, RTC_CENTER=center.tolist()))
    payload = struct.pack('<4s6I', b'b3dm', 1, 28 + len(feature) + len(glb), len(feature), 0, 0, 0)
    return dict(data=payload + feature + glb, transform=np.eye(4).ravel().tolist(), upAxis='Y')


def _sample(*, draco=False):
    origin = np.asarray([203523.42, 541918.97, 16.6026])
    rows, points, owners, faces = [], [], [], []
    for i in range(10):
        x, y = 25 * (i % 5), 35 * (i // 5)
        w, d = 7 + i % 4, 9 + i % 2
        ring = [[x, y], [x + w, y], [x + w, y + d], [x, y + d]]
        rows.append(dict(id=f'B{i}', loops=[ring], target=i == 1, clipped=i == 5,
                         review=i == 7, base=0 if i != 4 else 12, height=6))
        offset = len(points)
        for z in (0, 6):
            points.extend([[a, b, z] for a, b in ring])
            owners.extend([i] * 4)
        if i == 0:
            points[-1][2] += 1
        faces.extend(np.array([[4, 5, 6], [4, 6, 7], [0, 2, 1], [0, 3, 2],
                               [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                               [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]) + offset)
    model = dict(origin=origin.tolist(), buildings=rows, radius=160)
    return model, _tile(origin + points, owners, faces, draco=draco)


class VWorldGeometryTest(unittest.TestCase):
    def test_metric_rtc_with_elevation_and_solid_protection(self):
        model, tile = _sample()
        original = copy.deepcopy(model)
        result = vworld_geometry.prepare(model, [tile])
        self.assertEqual(model, original)
        self.assertEqual(result['status'], 'applied', result['reason'])
        self.assertEqual(result['provider'], 'vworld')
        self.assertEqual(result['sourceObjects'], 10)
        self.assertEqual(result['sourceTriangles'], 120)
        self.assertEqual(result['heldCounts'], {'protected': 2, 'height': 1})
        self.assertEqual({item['id'] for item in result['items']},
                         {'B0', 'B2', 'B3', 'B6', 'B7', 'B8', 'B9'})
        first = result['items'][0]
        self.assertEqual(len(first['palette']), 2)
        self.assertEqual(first['triangles'], 12)
        payload = zlib.decompress(base64.b64decode(first['mesh']))
        vertices = np.frombuffer(payload, '<f4', count=first['vertices'] * 3).reshape(-1, 3)
        np.testing.assert_allclose(vertices.min(axis=0), [0, 0, 0], atol=.0001)
        np.testing.assert_allclose(vertices.max(axis=0), [7, 9, 7], atol=.0001)
        self.assertAlmostEqual(first['sourceGroundM'], model['origin'][2], places=3)
        self.assertEqual(result['addressReviewApplied'], 1)

    def test_no_remote_metadata_or_invalid_tiles_leak(self):
        model, tile = _sample()
        tile['url'] = 'sensitive-name'
        invalid = {**tile, 'data': b'sensitive-name' * 5}
        result = vworld_geometry.prepare(model, [tile, invalid, tile])
        self.assertEqual((result['tilesRead'], result['tilesRejected'], result['tilesRepeated']), (1, 1, 1))
        self.assertNotIn('sensitive-name', json.dumps(result))
        self.assertEqual(result['sha256'], vworld_geometry.prepare(model, [tile])['sha256'])
        for stream in ([], [invalid], [{**tile, 'transform': [0] * 16}],
                       [{**tile, 'upAxis': 'invalid'}], [{**tile, 'data': tile['data'][:-1]}]):
            result = vworld_geometry.prepare(model, stream)
            self.assertEqual(result['status'], 'held')
            self.assertFalse(result['items'])
            self.assertNotIn('sensitive-name', json.dumps(result))

    def test_distant_geometry_and_insufficient_anchors_rejected(self):
        model, tile = _sample()
        model['origin'][0] += 2000
        self.assertFalse(vworld_geometry.prepare(model, [tile])['items'])
        model['origin'][0] -= 2000
        model['buildings'] = model['buildings'][:5]
        self.assertFalse(vworld_geometry.prepare(model, [tile])['items'])

    def test_known_ecef_position_cannot_be_shifted_to_another_building(self):
        model, tile = _sample()
        model['origin'][0] += 8
        result = vworld_geometry.prepare(model, [tile])
        self.assertEqual(result['status'], 'held')
        self.assertAlmostEqual(result['alignment']['maxAdjustmentM'], 8, places=3)
        self.assertFalse(result['items'])

    def test_batch_ids_are_local_to_each_tile_and_order_does_not_matter(self):
        model, tile = _sample()
        second = copy.deepcopy(tile)
        second['transform'][12] = 1000
        a = vworld_geometry.prepare(model, [tile, second])
        b = vworld_geometry.prepare(model, [second, tile])
        self.assertEqual(a, b)
        self.assertEqual(a['sourceObjects'], 20)
        self.assertEqual(a['count'], 7)

    def test_draco_decodes_ids_projected_roof_and_faces(self):
        try:
            import DracoPy
        except ImportError:
            self.skipTest('Optional DracoPy unavailable')
        model, tile = _sample(draco=True)
        result = vworld_geometry.prepare(model, [tile])
        self.assertEqual(result['count'], 7, result['reason'])
        first = result['items'][0]
        self.assertAlmostEqual(first['heightM'], 7, places=3)
        self.assertEqual(first['triangles'], 12)


if __name__ == '__main__':
    unittest.main()

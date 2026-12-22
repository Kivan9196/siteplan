"""Match the visible VWorld building B3DMs to the existing 5186 site solids.

Only geometry and per-vertex batch IDs are decoded. No image, URL, API key
or raw tile is written by this module. Mesh colours are neutral display tones.
"""
from hashlib import sha256
import json
import struct

import numpy as np
from pyproj import Transformer
from pyproj.exceptions import ProjError
from shapely import total_bounds
from shapely.errors import GEOSException

from . import glb_buildings as glb


class _Held(ValueError):
    """Controlled diagnostic safe to show in the UI."""


_CREDIT = 'VWorld(브이월드) · 3D 건물 · 지붕과 벽은 경사별 표시색'
_PROJECTION = Transformer.from_crs(4978, 5186, always_xy=True)
# glTF node coordinates -> Z-up tile frame, prior to adding RTC_CENTER.
_AXES = {'X': np.array([[0., 0., -1.], [0., 1., 0.], [1., 0., 0.]]),
         'Y': np.array([[1., 0., 0.], [0., 0., -1.], [0., 1., 0.]]),
         'Z': np.eye(3)}
_BAD_DATA = (ValueError, TypeError, KeyError, IndexError, OverflowError, struct.error,
             AttributeError, RecursionError, FloatingPointError, ProjError, GEOSException)


def _require(valid):
    if not valid:
        raise ValueError('B3DM')


def _json(chunk):
    _require(0 < len(chunk) <= 4 * 1024**2)
    return json.loads(bytes(chunk).rstrip(b'\x00 \r\n\t'))


def _unpack(data):
    """Read standard B3DM 1.0, feature-table JSON and one embedded GLB 2.0."""
    magic, version, size, fj, fb, bj, bb = struct.unpack_from('<4s6I', data)
    _require((magic, version, size) == (b'b3dm', 1, len(data)))
    buf = memoryview(data)
    offset = 28 + fj + fb + bj + bb
    _require(28 < offset <= len(data) - 28)
    feature = _json(buf[28:28 + fj])
    length = feature['BATCH_LENGTH']
    _require(type(length) is int and 0 < length <= glb._MAX_OBJECTS)
    rtc = np.asarray(feature.get('RTC_CENTER', [0, 0, 0]), dtype=float)
    _require(rtc.shape == (3,) and np.isfinite(rtc).all())
    magic, version, total, size, tag = struct.unpack_from('<4sIII4s', buf, offset)
    _require((magic, version, tag) == (b'glTF', 2, b'JSON') and 0 <= len(buf) - offset - total < 8)
    head = offset + 20
    doc = _json(buf[head:head + size])
    count, tag = struct.unpack_from('<I4s', buf, head + size)
    start = head + size + 8
    _require(tag == b'BIN\x00' and start + count == offset + total)
    _require(doc['asset']['version'] == '2.0' and not doc.get('animations'))
    buffer, = doc['buffers']
    _require('uri' not in buffer and 0 <= count - buffer['byteLength'] < 4)
    return doc, buf[start:start + count], length, rtc


def _get(rows, index):
    _require(type(index) is int and 0 <= index < len(rows))
    return rows[index]


def _matrix(values):
    raw = np.asarray(values, dtype=float)
    _require(raw.shape == (16,) and np.isfinite(raw).all())
    m = raw.reshape(4, 4).T
    _require(np.array_equal(m[3], [0, 0, 0, 1]) and np.linalg.det(m[:3, :3]) > 0)
    return m


def _primitives(doc):
    """Handle the viewer's static matrix nodes. Reject unsupported TRS/skin data."""
    scene = _get(doc['scenes'], doc.get('scene', 0))
    stack = [(i, np.eye(4)) for i in reversed(scene['nodes'])]
    visited = set()
    while stack:
        i, parent = stack.pop()
        node = _get(doc['nodes'], i)
        _require(i not in visited and not any(k in node for k in ('scale', 'translation', 'rotation', 'skin')))
        visited.add(i)
        current = parent @ _matrix(node['matrix']) if 'matrix' in node else parent
        stack.extend((child, current) for child in reversed(node.get('children', [])))
        if 'mesh' in node:
            for prim in _get(doc['meshes'], node['mesh'])['primitives']:
                _require(prim.get('mode', 4) == 4 and 'targets' not in prim)
                yield current, prim


def _draco(doc, buf, extension):
    try:
        import DracoPy
    except (ImportError, OSError):
        raise _Held('브이월드 3D 건물 압축 해제에 DracoPy가 필요합니다.') from None
    view = _get(doc['bufferViews'], extension['bufferView'])
    start = view.get('byteOffset', 0)
    end = start + view['byteLength']
    _require(view['buffer'] == 0 and 0 <= start < end <= len(buf))
    data = bytes(buf[start:end])
    _require(len(data) >= 11 and data.startswith(b'DRACO') and data[7] == 1)
    try:
        mesh = DracoPy.decode(data)
        attrs = extension['attributes']
        position = mesh.get_attribute_by_unique_id(attrs['POSITION'])
        batch = mesh.get_attribute_by_unique_id(attrs['_BATCHID'])
        return position['data'], batch['data'], mesh.faces
    except Exception:
        raise ValueError('Draco') from None


def _arrays(doc, buf, prim, budget, batches):
    pos, owner = (prim['attributes'][k] for k in ('POSITION', '_BATCHID'))
    idx = prim['indices']
    p, b, f = (_get(doc['accessors'], k) for k in (pos, owner, idx))
    _require((p['type'], b['type'], f['type']) == ('VEC3', 'SCALAR', 'SCALAR'))
    _require(all(type(a['count']) is int and 'sparse' not in a for a in (p, b, f)))
    _require(0 < p['count'] == b['count'] <= budget[0]
             and 0 < f['count'] <= 3 * budget[1] and f['count'] % 3 == 0)
    extension = prim.get('extensions', {}).get('KHR_draco_mesh_compression')
    if extension:
        xyz, ids, triangles = _draco(doc, buf, extension)
    else:
        formats = {5121: 'u1', 5123: '<u2', 5125: '<u4'}
        def read(index, kind, types, limit):
            _get(doc['bufferViews'], doc['accessors'][index]['bufferView'])
            return glb._accessor(doc, index, buf, 0, len(buf), kind=kind, formats=types, limit=limit)
        xyz = read(pos, 'VEC3', {5126: '<f4'}, budget[0])
        ids = read(owner, 'SCALAR', {**formats, 5126: '<f4'}, budget[0])
        triangles = read(idx, 'SCALAR', formats, 3 * budget[1]).reshape(-1, 3)
    _require(xyz.shape == (p['count'], 3) and np.isfinite(xyz).all())
    _require(ids.shape == (len(xyz), 1) and np.isfinite(ids).all()
             and ids.min() >= 0 and ids.max() < batches and np.equal(ids, np.rint(ids)).all())
    _require(triangles.shape == (f['count'] // 3, 3) and triangles.size == f['count']
             and triangles.dtype.kind in 'ui' and triangles.min() >= 0 and triangles.max() < len(xyz))
    budget[0] -= len(xyz)
    budget[1] -= len(triangles)
    return xyz, ids.ravel().astype(np.int32), triangles.astype(np.int32)


def _tile(tile, origin, budget):
    doc, buf, batches, rtc = _unpack(tile['data'])
    axis = _AXES[tile.get('upAxis', 'Y')]
    world = _matrix(tile['transform'])
    chunks = []
    for node, prim in _primitives(doc):
        xyz, ids, triangles = _arrays(doc, buf, prim, budget, batches)
        # Compose in double precision, keeping local metres until the final
        # translation. ECEF in float32 would lose sub-metre roof details.
        linear = world[:3, :3] @ axis @ node[:3, :3]
        shift = world[:3, :3] @ (axis @ node[:3, 3] + rtc) + world[:3, 3]
        ecef = xyz @ linear.T + shift
        projected = np.column_stack(_PROJECTION.transform(*ecef.T, errcheck=True))
        projected[:, :2] -= origin[:2]
        _require(np.isfinite(projected).all() and np.abs(projected).max() < 30_000)
        chunks.append((projected, ids, triangles))
    _require(chunks)
    return chunks, batches


def _source(tiles, origin, result):
    _require(len(tiles) <= 1024)
    seen, ordered = set(), []
    size = 0
    for tile in tiles:
        raw = tile['data']
        size += len(raw)
        _require(isinstance(raw, bytes) and 28 <= len(raw) <= 64 * 1024**2 and size <= glb.MAX_BYTES)
        digest = sha256(raw)
        digest.update(_matrix(tile['transform']).astype('<f8').tobytes())
        digest.update(tile.get('upAxis', 'Y').encode('ascii'))
        key = digest.digest()
        if key not in seen:
            ordered.append((key, tile))
            seen.add(key)
    budget = [glb._MAX_VERTICES, glb._MAX_TRIANGLES]
    fingerprint = sha256()
    xyz, ids, faces = [], [], []
    offset = first_id = 0
    result.update(tilesRead=0, tilesRejected=0, tilesRepeated=len(tiles) - len(ordered))
    for key, tile in sorted(ordered):
        try:
            chunks, batches = _tile(tile, origin, budget)
        except _Held:
            raise
        except _BAD_DATA:
            result['tilesRejected'] += 1
            continue
        # Batch IDs are scoped to one tile. Keep multi-primitive buildings
        # together without joining unrelated IDs from neighbouring tiles.
        for positions, batch, triangles in chunks:
            xyz.append(positions)
            ids.append(batch + first_id)
            faces.append(triangles + offset)
            offset += len(positions)
        first_id += batches
        fingerprint.update(key)
        result['tilesRead'] += 1
    if not xyz:
        raise _Held('대조할 수 있는 브이월드 3D 건물 자료가 없습니다.')
    if result['tilesRejected']:
        result['warnings'].append(f"해석할 수 없는 타일 {result['tilesRejected']}개는 제외했습니다.")
    keys = np.concatenate(ids)
    return glb._Source(np.vstack(xyz), None, np.vstack(faces), keys, keys,
                       (-30_000., -30_000., 30_000., 30_000.), 0., 1., fingerprint.hexdigest())


def prepare(model, tiles):
    """Return the 1.8 shell payload, without modifying model or retaining raw tiles."""
    result = glb._new()
    result.update(credit=_CREDIT, provider='vworld')
    try:
        origin = np.asarray(model['origin'][:3], dtype=float)
        _require(origin.shape == (3,) and np.isfinite(origin).all())
        source = _source(tiles, origin, result)
        groups = glb._Groups(source, source.owners)
        result.update(sha256=source.sha256, sourceObjects=len(groups.keys),
                      sourceOwners=len(groups.keys), sourceTriangles=len(source.faces))
        rows = model['buildings']
        footprints = glb._footprints(rows)
        scale, shift, evidence, outlines = glb._adjust(footprints, rows, groups, np.zeros(2))
        result['alignment'] = evidence
        # ECEF already fixes the location. Do not allow a GLB filename-sized
        # correction to silently move the site to a similar block nearby.
        xmin, ymin, xmax, ymax = total_bounds(list(footprints.values()))
        corners = np.array([(x, y) for x in (0, xmin, xmax) for y in (0, ymin, ymax)])
        correction = np.linalg.norm(shift + (scale - 1) * corners, axis=1).max()
        evidence['maxAdjustmentM'] = round(float(correction), 4)
        if correction > 1.25:
            raise _Held('브이월드 원래 좌표에서 1.25m 넘게 이동해야 하므로 적용을 보류했습니다.')
        items, result['heldCounts'] = glb._collect(
            model, groups, footprints, scale, shift, outlines, origin[2])
    except (_Held, glb._Unsupported) as exc:
        result['reason'] = str(exc).replace('GLB', '브이월드')
        return result
    except _BAD_DATA:
        result['reason'] = '브이월드 건물과 대지 모델의 좌표 및 형상을 대조할 수 없습니다.'
        return result
    result.update(status='applied' if items else 'held', items=items, count=len(items),
                  reason=f'브이월드 공통 윤곽 대조를 통과한 주변 건물 {len(items):,}동'
                  if items else '보호 및 정합 조건을 통과한 브이월드 건물이 없습니다.')
    for key in ('omittedTriangles', 'degenerateTriangles', 'duplicateTriangles'):
        result[key] = sum(item[key] for item in items)
    result['addressReviewApplied'] = sum(item['addressReview'] for item in items)
    return result

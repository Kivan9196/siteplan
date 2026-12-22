"""Read the local 3dmap building mesh and match independently surveyed footprints."""
import base64
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from math import isfinite
import mmap
import os
from pathlib import Path
import re
import struct
import zlib

import numpy as np
from pyproj import Transformer
from shapely import polygons, total_bounds, union_all
from shapely.affinity import affine_transform
from shapely.errors import GEOSException
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree


MAX_BYTES = 512 * 1024**2
_MAX_VERTICES = 2_000_000
_MAX_TRIANGLES = 1_200_000
_MAX_OBJECTS = 24_000
_MIN_IOU = .80
_REVIEW_IOU = .88
_MIN_ANCHORS = 6
_MIN_EDGE_M = .000026
_FACE_KEY_SCALE = 10_000
_CHUNK = 1024**2
_CENTER = re.compile(r'city-([+-]?\d{1,2}\.\d+)_([+-]?\d{1,3}\.\d+)\.glb', re.IGNORECASE)
_USAGE = re.compile(rb'"usage"\s*:\s*\{\s*"(?:owner|object|factor|base|unmatched)"\s*:')
_FIELD = re.compile(rb'\s*"(owner|object|factor|base|unmatched)"\s*:\s*')
_PAIR = re.compile(rb'\s*"(\d{1,8})"\s*:\s*(-?\d{1,8})(?:\s*,|\s*(?=\}))')
_VALUE = re.compile(rb'\s*(-?\d{1,8})(?:\s*,|\s*(?=\]))')
_INT = re.compile(rb'-?\d{1,8}')
_SPACE = re.compile(rb'\s*')
_CREDIT = '3dmap.kr GLB · VWorld(브이월드)'


class _Unsupported(ValueError):
    """A controlled diagnostic without external filenames or raw input fields."""


def _size(stream):
    size = os.fstat(stream.fileno()).st_size
    if size < 20 or size > MAX_BYTES:
        raise _Unsupported('GLB 파일 허용 크기는 20바이트~512MiB입니다.')
    return size


def _header(raw, size):
    magic, version, total, json_size, tag = struct.unpack_from('<4sIII4s', raw)
    if (magic, version, total, tag) != (b'glTF', 2, size, b'JSON') or not 4 <= json_size <= size - 28:
        raise _Unsupported('지원하는 glTF 2.0 GLB 헤더를 확인할 수 없습니다.')
    return json_size


def source_fingerprint(path):
    """Return a streaming SHA-256 of a size-checked GLB, or raise ValueError."""
    try:
        with Path(path).open('rb') as stream:
            size = _size(stream)
            header = stream.read(20)
            _header(header, size)
            digest = hashlib.sha256(header)
            remaining = size - len(header)
            while remaining:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise _Unsupported('GLB를 읽는 중 파일 크기가 바뀌었습니다.')
                digest.update(chunk)
                remaining -= len(chunk)
            if stream.read(1):
                raise _Unsupported('GLB를 읽는 중 파일 크기가 바뀌었습니다.')
            return digest.hexdigest()
    except (OSError, struct.error):
        raise _Unsupported('GLB 파일을 읽을 수 없습니다.') from None


def _integer_vector(raw, start, end, count):
    result = np.empty(count, dtype=np.int32)
    keyed = raw[start] == ord('{')
    matcher = _PAIR if keyed else _VALUE
    cursor = start + 1
    for index in range(count):
        item = matcher.match(raw, cursor, end + 1)
        if not item or (keyed and int(item[1]) != index):
            raise _Unsupported('GLB 건물별 정점 식별 정보가 연속되지 않습니다.')
        result[index] = int(item[2] if keyed else item[1])
        cursor = item.end()
    if raw[cursor - 1:cursor] == b',' or _SPACE.match(raw, cursor, end).end() != end or result.min() < -1:
        raise _Unsupported('GLB 건물별 정점 식별 정보가 맞지 않습니다.')
    return result


def _metadata(raw, end):
    """Skip flat exporter dictionaries without allocating their per-element keys."""
    match = _USAGE.search(raw, 20, end)
    if not match:
        raise _Unsupported('3dmap GLB의 건물별 정점 식별 정보가 없습니다.')
    usage_start = raw.find(b'{', match.start(), match.end())
    cursor = usage_start + 1
    ranges = {}
    unmatched = None
    while cursor < end:
        field = _FIELD.match(raw, cursor, end)
        if not field or field[1] in ranges:
            raise _Unsupported('GLB의 건물 식별 자료 구조를 해석할 수 없습니다.')
        name = field[1]
        start = field.end()
        delimiter = raw[start:start + 1]
        if delimiter in (b'{', b'['):
            close = raw.find(b'}' if delimiter == b'{' else b']', start + 1, end)
            if close < 0:
                raise _Unsupported('GLB의 건물 식별 자료가 잘렸습니다.')
            ranges[name] = start, close
            cursor = close + 1
        elif name == b'unmatched' and unmatched is None:
            value = _INT.match(raw, start, end)
            if not value:
                raise _Unsupported('GLB 건물 미연결 수를 읽을 수 없습니다.')
            unmatched = int(value[0])
            cursor = value.end()
        else:
            raise _Unsupported('GLB의 건물 식별 자료 유형을 지원하지 않습니다.')
        while cursor < end and raw[cursor] in b' \t\r\n':
            cursor += 1
        if raw[cursor:cursor + 1] == b'}':
            break
        if raw[cursor:cursor + 1] != b',':
            raise _Unsupported('GLB의 건물 식별 자료 구분 문자가 잘못되었습니다.')
        cursor += 1
    if b'owner' not in ranges or b'object' not in ranges or end - (cursor - usage_start) > 8 * _CHUNK:
        raise _Unsupported('GLB의 필수 건물 정보가 없거나 기타 메타데이터가 너무 큽니다.')
    doc = json.loads(raw[20:usage_start] + b'{}' + raw[cursor + 1:end])
    return doc, ranges


def _accessor(doc, index, raw, offset, size, *, kind, formats, limit):
    accessor = doc['accessors'][index]
    view = doc['bufferViews'][accessor['bufferView']]
    if accessor['type'] != kind or 'sparse' in accessor or view['buffer'] != 0:
        raise _Unsupported('지원하는 건물 메쉬 접근자 형식이 아닙니다.')
    dtype = np.dtype(formats[accessor['componentType']])
    width = 1 if kind == 'SCALAR' else 3
    count = accessor['count']
    stride = view.get('byteStride', width * dtype.itemsize)
    view_start = view.get('byteOffset', 0)
    relative = accessor.get('byteOffset', 0)
    end = relative + (count - 1) * stride + width * dtype.itemsize
    if (type(count) is not int or not 0 < count <= limit or stride < width * dtype.itemsize
            or view_start < 0 or relative < 0 or end > view['byteLength']
            or view_start + view['byteLength'] > size):
        raise _Unsupported('GLB 건물 버퍼의 양 또는 범위가 올바르지 않습니다.')
    result = np.ndarray((count, width), dtype=dtype, buffer=raw,
                        offset=offset + view_start + relative, strides=(stride, dtype.itemsize)).copy()
    if kind != 'SCALAR' and dtype.kind == 'u':
        if accessor.get('normalized') is not True:
            raise _Unsupported('GLB 건물 정점색의 정규화 정보가 없습니다.')
        return result.astype(np.float32) / np.iinfo(dtype).max
    return result


@dataclass
class _Source:
    vertices: np.ndarray
    colors: np.ndarray | None
    faces: np.ndarray
    owners: np.ndarray
    objects: np.ndarray
    bounds: tuple
    elevation: float
    exaggeration: float
    sha256: str


def _source(path):
    with Path(path).open('rb') as stream:
        size = _size(stream)
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            end = 20 + _header(raw, size)
            bin_bytes, tag = struct.unpack_from('<I4s', raw, end)
            if tag != b'BIN\x00' or end + 8 + bin_bytes != size:
                raise _Unsupported('GLB에 단일 BIN 데이터가 필요합니다.')
            doc, ranges = _metadata(raw, end)
            scene = doc['scenes'][doc.get('scene', 0)]
            root_index, = scene['nodes']
            root = doc['nodes'][root_index]
            if root.get('name') != 'city-model':
                raise _Unsupported('3dmap 도시 모델 구조를 찾을 수 없습니다.')
            children = [doc['nodes'][i] for i in root['children']]
            building, = [node for node in children if node.get('name') == 'buildings']
            terrain, = [node for node in children if node.get('name') == 'terrain']
            if (any(k in node for k in ('matrix', 'scale', 'rotation', 'translation', 'skin')
                    for node in (root, building, terrain)) or building['extras']['usage'] != {}):
                raise _Unsupported('GLB 도형의 축 변환 또는 건물 식별 위치를 확인할 수 없습니다.')
            prim, = doc['meshes'][building['mesh']]['primitives']
            if prim.get('mode', 4) != 4 or prim.get('extensions') or prim.get('targets'):
                raise _Unsupported('압축 또는 변형되지 않은 삼각형 건물 메쉬가 필요합니다.')
            attrs = prim['attributes']
            material = doc['materials'][prim['material']]
            pbr = material['pbrMetallicRoughness']
            if ('baseColorTexture' in pbr or pbr.get('baseColorFactor', [1, 1, 1, 1]) != [1, 1, 1, 1]
                    or material.get('alphaMode', 'OPAQUE') != 'OPAQUE' or material.get('extensions')):
                raise _Unsupported('건물 재질이 직접 읽을 수 있는 불투명 정점색 형식이 아닙니다.')
            positions = _accessor(doc, attrs['POSITION'], raw, end + 8, bin_bytes,
                                  kind='VEC3', formats={5126: '<f4'}, limit=_MAX_VERTICES)
            colors = _accessor(doc, attrs['COLOR_0'], raw, end + 8, bin_bytes, kind='VEC3',
                               formats={5126: '<f4', 5121: 'u1', 5123: '<u2'}, limit=_MAX_VERTICES)
            tris = _accessor(doc, prim['indices'], raw, end + 8, bin_bytes, kind='SCALAR',
                             formats={5121: 'u1', 5123: '<u2', 5125: '<u4'},
                             limit=3 * _MAX_TRIANGLES).reshape(-1, 3)
            if (not np.isfinite(positions).all() or np.abs(positions).max() > 30_000
                    or tris.max() >= len(positions) or len(colors) != len(positions)
                    or not np.isfinite(colors).all() or colors.min() < 0 or colors.max() > 1):
                raise _Unsupported('GLB 건물 좌표, 색, 삼각형 인덱스의 범위가 맞지 않습니다.')
            owners = _integer_vector(raw, *ranges[b'owner'], len(positions))
            objects = _integer_vector(raw, *ranges[b'object'], len(positions))
            terrain_prim, = doc['meshes'][terrain['mesh']]['primitives']
            terrain_position = doc['accessors'][terrain_prim['attributes']['POSITION']]
            xmin, _, zmin = map(float, terrain_position['min'])
            xmax, _, zmax = map(float, terrain_position['max'])
            bounds = xmin, -zmax, xmax, -zmin
            datum = root['extras']['elevationDatum']
            elevation, exaggeration = float(datum['elevationAtY0_m']), float(datum['verticalExaggeration'])
            if (not all(map(isfinite, (*bounds, elevation, exaggeration))) or not .1 <= exaggeration <= 10
                    or not xmin < xmax or not zmin < zmax):
                raise _Unsupported('GLB 좌표 범위 또는 표고 기준이 올바르지 않습니다.')
            xyz = positions[:, [0, 2, 1]].copy()
            xyz[:, 1] *= -1
            return _Source(xyz, colors, tris, owners, objects, bounds, elevation, exaggeration,
                           hashlib.sha256(raw).hexdigest())


class _Groups:
    def __init__(self, source, keys):
        self.source = source
        self.keys, groups = np.unique(keys, return_inverse=True)
        if len(self.keys) > _MAX_OBJECTS:
            raise _Unsupported('GLB 건물 객체 수가 처리 한도를 초과합니다.')
        face_groups = groups[source.faces]
        first = face_groups[:, 0]
        mixed = (first != face_groups[:, 1]) | (first != face_groups[:, 2])
        self.mixed = set(face_groups[mixed].ravel().tolist())
        self.order = np.argsort(first, kind='stable')
        self.starts = np.r_[0, np.cumsum(np.bincount(first, minlength=len(self.keys)))]
        self.low = np.full((len(self.keys), 3), np.inf)
        self.high = np.full((len(self.keys), 3), -np.inf)
        np.minimum.at(self.low, groups, source.vertices)
        np.maximum.at(self.high, groups, source.vertices)
        self.boxes = [box(x, y, a, b) for (x, y, _), (a, b, _) in zip(self.low, self.high)]

    def faces(self, group):
        return self.source.faces[self.order[self.starts[group]:self.starts[group + 1]]]

    def outline(self, group):
        faces = self.source.vertices[self.faces(group), :2].astype(np.float64)
        arms = faces[:, 1:] - faces[:, :1]
        area = abs(arms[:, 0, 0] * arms[:, 1, 1] - arms[:, 0, 1] * arms[:, 1, 0])
        good = faces[area > 1e-8]
        return union_all(polygons(good)) if len(good) else Polygon()

    def clipped(self, group):
        x, y, a, b = self.source.bounds
        low, high = self.low[group], self.high[group]
        return low[0] <= x + .08 or low[1] <= y + .08 or high[0] >= a - .08 or high[1] >= b - .08


def _footprints(rows):
    result = {}
    for i, row in enumerate(rows):
        try:
            exterior, *holes = row['loops']
            outline = Polygon(exterior, holes)
            if outline.is_valid and not outline.is_empty and outline.area >= 1:
                result[i] = outline
        except (TypeError, ValueError, KeyError, GEOSException):
            continue
    return result


def _center(path, model):
    match = _CENTER.fullmatch(Path(path).name)
    if not match:
        raise _Unsupported('GLB 파일명에 city-위도_경도 좌표가 필요합니다.')
    lat, lon = map(float, match.groups())
    if not 32 <= lat <= 40 or not 123 <= lon <= 133:
        raise _Unsupported('GLB 파일명의 좌표가 지원 범위 밖입니다.')
    x, y, z = map(float, model['origin'][:3])
    if not all(map(isfinite, (x, y, z))):
        raise _Unsupported('지적도 모델의 좌표 또는 표고 기준이 없습니다.')
    projected = Transformer.from_crs(4326, 5186, always_xy=True).transform(lon, lat)
    return np.asarray(projected) - (x, y), z


def _one_each(raw, shift, tolerance):
    paired, left, right = [], set(), set()
    ranked = sorted(raw, key=lambda p: np.linalg.norm(p[2] - shift))
    for i, j, delta, source in ranked:
        if i not in left and j not in right and np.linalg.norm(delta - shift) <= tolerance:
            paired.append((i, j, delta, source))
            left.add(i)
            right.add(j)
    return paired


def _adjust(footprints, flags, groups, origin):
    tree = STRtree(groups.boxes)
    votes = []
    for i, footprint in footprints.items():
        if flags[i].get('clipped'):
            continue
        xmin, ymin, xmax, ymax = footprint.bounds
        size = np.array([xmax - xmin, ymax - ymin])
        if size.min() < 2:
            continue
        target = np.array([(xmin + xmax) / 2, (ymin + ymax) / 2])
        for j in tree.query(box(xmin - origin[0] - 14, ymin - origin[1] - 14,
                                xmax - origin[0] + 14, ymax - origin[1] + 14)):
            low, high = groups.low[j, :2], groups.high[j, :2]
            center = (low + high) / 2
            delta = target - center - origin
            if (groups.keys[j] >= 0 and j not in groups.mixed and not groups.clipped(j)
                    and np.max(np.abs(delta)) <= 14 and np.max(abs((high - low) / size - 1)) <= .22):
                votes.append((i, j, delta, center))
    peaks = Counter(tuple(np.rint(v[2]).astype(int)) for v in votes)
    if not peaks:
        raise _Unsupported('이 현장에서 GLB와 공통으로 확인되는 건물이 없습니다.')
    peak, top = peaks.most_common(1)[0]
    other = max((n for p, n in peaks.items() if max(abs(a - b) for a, b in zip(p, peak)) > 3), default=0)
    if top < 3 or top < 1.7 * other:
        raise _Unsupported('공통 건물 정합 위치가 하나로 확인되지 않습니다.')
    coarse = _one_each(votes, np.array(peak), 2)
    if len(coarse) < _MIN_ANCHORS:
        raise _Unsupported('정합 검증에 필요한 독립 공통 건물이 6동 미만입니다.')

    # Check projected building shapes before solving the final alignment.
    shifts = np.median([v[2] for v in coarse], axis=0)
    accepted = []
    outlines = {}
    for i, j, _, _ in coarse:
        outline = groups.outline(j)
        outlines[j] = outline
        if not outline.is_valid or outline.is_empty or outline.area < 1:
            continue
        target = footprints[i]
        moved = _map(outline, 1, origin + shifts)
        overlap = moved.intersection(target).area
        if overlap / (moved.area + target.area - overlap) >= .68:
            a, b = np.array(outline.centroid.coords[0]), np.array(target.centroid.coords[0])
            accepted.append((a, b - a - origin))
    if len(accepted) < _MIN_ANCHORS:
        raise _Unsupported('독립된 공통 윤곽 6동에서 좌표 정합을 확인하지 못했습니다.')
    a, difference = (np.array(part) for part in zip(*accepted))
    correction = np.median(difference, axis=0)
    use = np.linalg.norm(difference - correction, axis=1) <= 1.25
    if use.sum() < _MIN_ANCHORS or np.ptp(a[use], axis=0).max() < 25:
        raise _Unsupported('좌표 보정을 검증할 공간 분포가 충분하지 않습니다.')
    anchor = np.mean(a[use], axis=0)
    centered = a[use] - anchor
    # Leave scale at one when controls are too tightly clustered to resolve it.
    slope = 0.
    if np.ptp(a[use], axis=0).max() >= 75:
        slope = float(np.sum(centered * difference[use]) / np.sum(centered**2))
        if abs(slope) > .008:
            raise _Unsupported('공통 건물에서 허용 범위의 축척이 확인되지 않습니다.')
    correction = np.median(difference[use] - slope * (a[use] - anchor), axis=0) - slope * anchor
    residuals = np.linalg.norm(difference[use] - correction - slope * a[use], axis=1)
    if np.median(residuals) > .75 or np.max(np.abs(correction)) > 14:
        raise _Unsupported('공통 윤곽 잔차가 커서 GLB 위치 적용을 보류했습니다.')
    evidence = dict(anchors=int(use.sum()), scale=round(1 + slope, 8),
                    shiftM=correction.round(4).tolist(), residualMedianM=round(float(np.median(residuals)), 4),
                    residualP90M=round(float(np.quantile(residuals, .9)), 4))
    return 1 + slope, origin + correction, evidence, outlines


def _map(outline, scale, shift):
    return affine_transform(outline, [scale, 0, 0, scale, *shift])


def _rgb(linear):
    srgb = np.where(linear <= .0031308, linear * 12.92, 1.055 * linear**(1 / 2.4) - .055)
    return np.rint(srgb * 255).astype(np.uint8)


def _palette(colors, weights):
    rgb = _rgb(colors)
    if np.ptp(rgb.astype(np.int16), axis=0).max() < 4:
        return {}
    swatches, inverse = np.unique(rgb, axis=0, return_inverse=True)
    if len(swatches) > 32:
        weight = np.bincount(inverse, weights=weights)
        favorites = np.argsort(-weight, kind='stable')[:32]
        palette = swatches[favorites]
        difference = swatches[:, None, :].astype(np.int16) - palette[None, :, :]
        inverse = np.argmin(np.sum(difference.astype(np.int32)**2, axis=2), axis=1)[inverse]
    else:
        palette = swatches
    packed = zlib.compress(inverse.astype(np.uint8).tobytes(), 4)
    return dict(palette=palette.tolist(), faceColors=base64.b64encode(packed).decode('ascii'))


def _mesh(group, groups, translate, scale=1., *, base=None, radius=None):
    source = groups.source
    faces = groups.faces(group)
    if not len(faces) or len(faces) > 30_000 or group in groups.mixed:
        return None
    requested, local = np.unique(faces, return_inverse=True)
    xyz = source.vertices[requested].copy()
    if radius is not None and np.max(np.linalg.norm(xyz[:, :2], axis=1)) > radius:
        return None
    original_z = xyz[:, 2].copy()
    xyz[:, :2] = xyz[:, :2].astype(np.float64) * scale + translate
    if base is not None:
        xyz[:, 2] = (original_z - original_z.min()) / source.exaggeration + base
    xyz, remap = np.unique(xyz, axis=0, return_inverse=True)
    welded = len(requested) - len(xyz)
    indices = remap[local].reshape(-1, 3)
    points = xyz[indices].astype(np.float64)
    arms = points[:, 1:] - points[:, :1]
    weights = np.linalg.norm(np.cross(arms[:, 0], arms[:, 1]), axis=1)
    edge = np.linalg.norm(points - points[:, [1, 2, 0]], axis=2).min(axis=1)
    keep = np.flatnonzero((weights > 1e-10) & (edge >= _MIN_EDGE_M))
    degenerate = len(faces) - len(keep)
    # Use the same positional key as SketchUp material verification. Keep the
    # first triangle's original coordinates and winding in every coincident set.
    meters = xyz.astype(np.float64) * _FACE_KEY_SCALE
    quantized = np.copysign(np.floor(np.abs(meters) + .5), meters).astype(np.int32)
    _, keys = np.unique(quantized, axis=0, return_inverse=True)
    _, first = np.unique(np.sort(keys[indices[keep]], axis=1), axis=0, return_index=True)
    keep = keep[np.sort(first)]
    indices = indices[keep]
    if not len(indices):
        return None
    used, indices = np.unique(indices, return_inverse=True)
    xyz = xyz[used]
    if source.colors is None:
        # Viewer geometry has no vertex colours. Use two neutral display tones
        # based on face slope, independent of the provider's photo textures.
        normal_z = np.abs(np.cross(arms[keep, 0], arms[keep, 1])[:, 2])
        face_colors = np.where((normal_z >= weights[keep] * .60)[:, None],
                               [.45, .48, .50], [.73, .72, .69])
    else:
        face_colors = source.colors[faces[keep]].mean(axis=1)
    color = _rgb(np.average(face_colors, weights=weights[keep], axis=0))
    encoded = xyz.astype('<f4', copy=False).tobytes() + indices.astype('<u4', copy=False).tobytes()
    return dict(vertices=len(xyz), triangles=len(keep), rgb=color.tolist(),
                omittedTriangles=len(faces) - len(keep), weldedVertices=welded,
                degenerateTriangles=degenerate, duplicateTriangles=len(faces) - len(keep) - degenerate,
                mesh=base64.b64encode(zlib.compress(encoded, 4)).decode('ascii'),
                **_palette(face_colors, weights[keep]))


def _new():
    return dict(version=1, status='held', reason='', sha256='', credit=_CREDIT, items=[], count=0,
                warnings=[], sourceObjects=0, sourceOwners=0)


def _read_error(result, error):
    result['reason'] = (str(error) if isinstance(error, _Unsupported) else
                        '지원하는 3dmap 건물 GLB와 유효한 지적도 모델을 확인할 수 없습니다.')
    return result


def _model_area(model):
    radius = model.get('radius')
    if radius:
        return Point(0, 0).buffer(float(radius), quad_segs=360)
    if model.get('nodes'):
        xy = np.asarray([point[:2] for point in model['nodes']], dtype=float)
        if xy.shape[1:] == (2,) and np.isfinite(xy).all():
            return box(*xy.min(axis=0), *xy.max(axis=0))
    return None


def _collision(after, before, neighbor, original_neighbor):
    upper = max(.30, min(1., .025 * min(after.area, neighbor.area)))
    return after.intersection(neighbor).area > before.intersection(original_neighbor).area + upper


def _collect(model, groups, footprints, scale, shift, outlines, elevation):
    keys = list(footprints)
    shapes = list(footprints.values())
    model_index = STRtree(shapes)
    candidate_index = STRtree(groups.boxes)
    window = box(*total_bounds(shapes))
    inv_window = _map(window, 1 / scale, -shift / scale)
    available, busy = {}, Counter()
    for j in candidate_index.query(inv_window):
        if groups.keys[j] < 0 or j in groups.mixed or groups.clipped(j):
            continue
        outline = outlines.get(j)
        if outline is None:
            outline = groups.outline(j)
        if not outline.is_valid or outline.is_empty or outline.area < 1:
            continue
        shape = _map(outline, scale, shift)
        for idx in model_index.query(shape):
            match = shapes[idx]
            overlap = shape.intersection(match).area
            if overlap > .02:
                similarity = overlap / (shape.area + match.area - overlap)
                available.setdefault(keys[idx], []).append((similarity, overlap, j, shape))
                busy[j] += similarity >= .48

    source = groups.source
    selected, held = [], Counter()
    extent = _model_area(model)
    for i, row in enumerate(model['buildings']):
        if i not in footprints or not isinstance(row.get('id'), (str, int)):
            held['mesh'] += 1
            continue
        if any(row.get(flag, True) is not False for flag in ('target', 'clipped')):
            held['protected'] += 1
            continue
        address_review = row.get('review', True) is not False
        options = sorted(available.get(i, []), key=lambda pair: (-pair[0], pair[2]))
        if not options or options[0][0] < (_REVIEW_IOU if address_review else _MIN_IOU):
            held['addressOverlap' if address_review else 'overlap'] += 1
            continue
        similarity, _, j, shape = options[0]
        before = footprints[i]
        if (busy[j] > 1 or (len(options) > 1 and options[1][0] >= .46)
                or not .82 <= shape.area / before.area <= 1.20
                or (address_review and (before.centroid.distance(shape.centroid) > .75
                                        or not .9 <= shape.area / before.area <= 1.12))):
            held['ambiguous'] += 1
            continue
        if extent is not None and not extent.covers(shape):
            held['edge'] += 1
            continue
        collisions = (shapes[k] for k in model_index.query(shape) if keys[k] != i)
        if any(_collision(shape, before, other, other) for other in collisions):
            held['collision'] += 1
            continue
        try:
            base, known_height = float(row['base']), float(row['height'])
        except (KeyError, TypeError, ValueError, OverflowError):
            held['height'] += 1
            continue
        source_ground = groups.low[j, 2] / source.exaggeration + source.elevation
        source_height = (groups.high[j, 2] - groups.low[j, 2]) / source.exaggeration
        if (not all(map(isfinite, (base, known_height))) or not 1.25 <= source_height <= 600
                or not .55 * known_height <= source_height <= max(known_height + 5, known_height * 1.65)
                or abs(source_ground - (elevation + base)) > 3):
            held['height'] += 1
            continue
        mesh = _mesh(j, groups, shift, scale, base=base)
        if mesh is None:
            held['mesh'] += 1
            continue
        parts = np.unique(source.objects[groups.faces(j)[:, 0]]).tolist()
        selected.append((shape, dict(index=i, id=str(row['id']), source=int(groups.keys[j]), objects=parts,
                        iou=round(similarity, 4), sourceGroundM=round(float(source_ground), 3),
                        groundShiftM=round(float(elevation + base - source_ground), 3),
                        heightM=round(float(source_height), 3), addressReview=address_review, **mesh)))
    replacement_tree = STRtree([shape for shape, _ in selected])
    unwanted = set()
    for idx, (shape, item) in enumerate(selected):
        for j in replacement_tree.query(shape):
            if j > idx and _collision(shape, footprints[item['index']], selected[j][0],
                                      footprints[selected[j][1]['index']]):
                unwanted.update((idx, j))
    items = [item for idx, (_, item) in enumerate(selected) if idx not in unwanted]
    if unwanted:
        held['collision'] += len(unwanted)
    return items, dict(held)


def prepare(model, path):
    """Prepare high-confidence, local-axis building meshes without mutating model."""
    result = _new()
    try:
        origin, elevation = _center(path, model)
        source = _source(path)
        result['sha256'] = source.sha256
        result['sourceObjects'] = int(np.unique(source.objects[source.objects >= 0]).size)
        groups = _Groups(source, source.owners)
        result['sourceOwners'] = int(np.count_nonzero(groups.keys >= 0))
        rows = model['buildings']
        footprints = _footprints(rows)
        scale, shift, result['alignment'], outlines = _adjust(footprints, rows, groups, origin)
        items, result['heldCounts'] = _collect(model, groups, footprints, scale, shift, outlines, elevation)
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, struct.error,
            RecursionError, GEOSException) as error:
        if not result['sha256']:
            try:
                result['sha256'] = source_fingerprint(path)
            except ValueError:
                pass
        return _read_error(result, error)
    result.update(status='applied' if items else 'held', items=items, count=len(items),
                  addressReviewApplied=sum(item['addressReview'] for item in items),
                  omittedTriangles=sum(item['omittedTriangles'] for item in items),
                  degenerateTriangles=sum(item['degenerateTriangles'] for item in items),
                  duplicateTriangles=sum(item['duplicateTriangles'] for item in items),
                  reason=f'공통 윤곽 대조를 통과한 주변 건물 {len(items):,}동'
                  if items else '보호 및 정합 조건을 통과한 주변 건물이 없습니다.')
    return result


def standalone(path, radius=None):
    """Extract original GLB building objects in their original local metric frame."""
    result = _new()
    try:
        if radius is not None and (not isfinite(radius) or radius <= 0):
            raise _Unsupported('건물 추출 반경은 양의 미터 값이어야 합니다.')
        source = _source(path)
        result['sha256'] = source.sha256
        groups = _Groups(source, source.objects)
        result['sourceObjects'] = int(np.count_nonzero(groups.keys >= 0))
        result['sourceOwners'] = int(np.unique(source.owners[source.owners >= 0]).size)
        items = []
        for group, key in enumerate(groups.keys):
            if key < 0:
                continue
            mesh = _mesh(group, groups, (0., 0.), radius=radius)
            if mesh is not None:
                items.append(dict(index=len(items), source=int(key), iou=0., **mesh))
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, struct.error,
            RecursionError, GEOSException) as error:
        return _read_error(result, error)
    result.update(status='applied' if items else 'held', items=items, count=len(items),
                  elevationAtY0M=source.elevation, verticalExaggeration=source.exaggeration,
                  omittedTriangles=sum(item['omittedTriangles'] for item in items),
                  degenerateTriangles=sum(item['degenerateTriangles'] for item in items),
                  duplicateTriangles=sum(item['duplicateTriangles'] for item in items),
                  weldedVertices=sum(item['weldedVertices'] for item in items),
                  reason=f'원래 GLB 좌표의 건물 객체 {len(items):,}개' if items else '추출할 건물 객체가 없습니다.')
    return result

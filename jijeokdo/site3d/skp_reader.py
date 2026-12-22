"""Read-only, process-scoped subset of the 64-bit SketchUp C API for site results."""
import ctypes as c
from contextlib import contextmanager
import os
from pathlib import Path

import numpy as np

Ref, Size, ptr = c.c_void_p, c.c_size_t, c.byref
Point = c.c_double * 3
Matrix = c.c_double * 16
RGBA = c.c_ubyte * 4
INCH = 25.4


class Reader:
    def __init__(self):
        from ..sketchup_versions import require
        selected = require()
        if not selected['api'] or c.sizeof(Ref) != 8:
            raise ValueError(f"SKP 읽기에 {selected['label']}의 SketchUpAPI.dll과 64비트 실행 환경이 필요합니다.")
        lib = Path(selected['api'])
        try:
            with os.add_dll_directory(str(lib.parent)):
                self.api = c.CDLL(str(lib))
        except OSError as exc:
            raise ValueError(f"{selected['label']}의 SketchUpAPI.dll을 불러오지 못했습니다.") from exc
        self.label = selected['label']
        self.api.SUInitialize.restype = self.api.SUTerminate.restype = None

    def call(self, method, *args, optional=False):
        code = getattr(self.api, 'SU' + method)(*args)
        if code and not (optional and code == 9):  # SU_ERROR_NO_DATA
            raise ValueError(f'SKP 읽기 중 {method} 오류 {code}')
        return not code

    @contextmanager
    def open(self, source):
        self.api.SUInitialize()
        model = Ref()
        try:
            # An older SDK may open a newer SKP with data omitted. Do not convert
            # that partial load into a seemingly complete Rhino model.
            status = c.c_int(-1)
            code = self.api.SUModelCreateFromFileWithStatus(ptr(model), str(source).encode('utf8'), ptr(status))
            if code in (12,13) or (not code and status.value):
                raise ValueError(f'{self.label}에서 SKP를 온전히 읽지 못했습니다. '
                                 '원본 파일을 확인하고 저장에 사용한 버전이나 더 최신 SketchUp을 선택하세요.')
            if code:
                raise ValueError(f'{self.label} SKP 읽기 오류 {code}')
            self.model = model
            yield self.get('ModelGetEntities', model)
        finally:
            if model:
                self.api.SUModelRelease(ptr(model))
            self.api.SUTerminate()

    @contextmanager
    def attribute(self, ref, field, *, model=False):
        dictionary, value = Ref(), Ref()
        method = 'ModelGetAttributeDictionary' if model else 'EntityGetAttributeDictionary'
        if not self.call(method, ref, b'siteplan', ptr(dictionary), optional=True):
            yield None
            return
        self.call('TypedValueCreate', ptr(value))
        try:
            found = self.call('AttributeDictionaryGetValue', dictionary, field, ptr(value), optional=True)
            yield value if found else None
        finally:
            self.api.SUTypedValueRelease(ptr(value))

    def origin(self):
        with self.attribute(self.model, b'origin5186', model=True) as value:
            n = self.get('TypedValueGetNumArrayItems', value, Size, True) if value else None
            if not n or n.value != 3:
                return None
            values = [Ref() for _ in range(3)]
            try:
                for item in values:
                    self.call('TypedValueCreate', ptr(item))
                arr, size = (Ref * 3)(*values), Size()
                self.call('TypedValueGetArrayItems', value, Size(3), arr, ptr(size))
                result = []
                for addr in arr:
                    scalar = self.get('TypedValueGetDouble', Ref(addr), c.c_double, True)
                    if scalar is None:
                        scalar = self.get('TypedValueGetInt32', Ref(addr), c.c_int32, True)
                    if scalar is None:
                        return None
                    result.append(scalar.value)
                return result
            finally:
                for item in values:
                    if item:
                        self.api.SUTypedValueRelease(ptr(item))

    def get(self, method, ref, kind=Ref, optional=False):
        value = kind()
        if self.call(method, ref, ptr(value), optional=optional):
            return value
        return None

    def string(self, method, ref):
        handle = Ref()
        self.call('StringCreate', ptr(handle))
        try:
            if not self.call(method, ref, ptr(handle), optional=True):
                return ''
            length = self.get('StringGetUTF8Length', handle, Size)
            raw = c.create_string_buffer(length.value + 1)
            self.call('StringGetUTF8', handle, Size(len(raw)), raw, ptr(length))
            return raw.value.decode('utf8')
        finally:
            self.api.SUStringRelease(ptr(handle))

    def many(self, ref, kind, prefix='Entities'):
        args = (ref, c.c_bool(True)) if kind == 'Edges' else (ref,)
        n = Size()
        self.call(prefix + 'GetNum' + kind, *args, ptr(n))
        if not n.value:
            return []
        items = (Ref * n.value)()
        self.call(prefix + 'Get' + kind, *args, n, items, ptr(n))
        return [Ref(items[i]) for i in range(n.value)]

    def transform(self, ref, prefix):
        mat = self.get(prefix + 'GetTransform', ref, Matrix)
        return np.array(mat).reshape(4, 4).T

    def layer(self, ref):
        tag = self.get('DrawingElementGetLayer', ref)
        return self.string('LayerGetName', tag), self.get('LayerGetVisibility', tag, c.c_bool).value

    def material(self, ref):
        mat = self.get('DrawingElementGetMaterial', ref, optional=True)
        return mat.value if mat else None

    def vertex(self, v):
        return tuple(self.get('VertexGetPosition', v, Point))

    def lines(self, entities):
        for edge in self.many(entities, 'Edges'):
            yield tuple(self.vertex(self.get('EdgeGet' + side + 'Vertex', edge)) for side in ('Start', 'End'))

    def labels(self, entities):
        for text in self.many(entities, 'Texts'):
            pos, path = Point(), Ref()
            try:
                if self.call('TextGetPoint', text, ptr(pos), ptr(path), optional=True):
                    yield tuple(pos), self.string('TextGetString', text)
            finally:
                if path:
                    self.api.SUInstancePathRelease(ptr(path))

    def triangle_data(self, face, textured):
        helper = Ref()
        self.call('MeshHelperCreate', ptr(helper), face)
        try:
            nv = self.get('MeshHelperGetNumVertices', helper, Size)
            nt = self.get('MeshHelperGetNumTriangles', helper, Size)
            count = Size()
            points = (Point * nv.value)()
            indices = (Size * (nt.value * 3))()
            self.call('MeshHelperGetVertices', helper, nv, points, ptr(count))
            self.call('MeshHelperGetVertexIndices', helper, Size(len(indices)), indices, ptr(count))
            uv = None
            if textured:
                stq = (Point * nv.value)()
                self.call('MeshHelperGetFrontSTQCoords', helper, nv, stq, ptr(count))
                uv = [(s/q, t/q) for s, t, q in stq]
            return [tuple(p) for p in points], list(indices), uv
        finally:
            self.api.SUMeshHelperRelease(ptr(helper))


def world(points, matrix):
    xyz = np.asarray(points, dtype=np.float64)
    return (xyz @ matrix[:3, :3].T + matrix[:3, 3]) * (INCH / matrix[3, 3])

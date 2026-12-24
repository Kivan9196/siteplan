"""Shared Rhino document settings, solid profiles and read-back checks."""
from collections import Counter
import json
import hashlib
from pathlib import Path
import uuid

import numpy as np
import rhino3dm as rh
from .. import rhino_versions

P = rh.Point3d
ZERO = P(0, 0, 0)
DEFAULT = (206, 211, 216, 255)


def extrusion(rings, base, height):
    """Use a world-XY profile frame so a courtyard stays at its original XY."""
    if height <= 0 or not rings:
        return None
    result = None
    for i, loop in enumerate(rings):
        xy = np.asarray(loop, dtype=float)[:, :2]
        area = np.sum(xy[:, 0] * np.roll(xy[:, 1], -1) - xy[:, 1] * np.roll(xy[:, 0], -1))
        if not area:
            return None
        if (area < 0) == (i == 0):
            xy = xy[::-1]
        points = [P(x, y, 0) for x, y in xy]
        curve = rh.PolylineCurve(points + [points[0]])
        if not curve.IsValid:
            return None
        if i == 0:
            result = rh.Extrusion.Create(curve, rh.Plane.WorldXY, height, True)
            if not result:
                return None
        elif not result.AddInnerProfile(curve):
            return None
    if (result.ProfileCount != len(rings) or not result.IsSolid or not result.IsValid
            or not result.Transform(rh.Transform.Translation(0, 0, float(base)))):
        return None
    return result


class Document:
    def __init__(self):
        self.doc = rh.File3dm()
        self.doc.ApplicationName = '지적도 및 대지 생성'
        self.doc.Settings.ModelUnitSystem = rh.UnitSystem.Millimeters
        self.doc.Settings.ModelAbsoluteTolerance = .01
        self.doc.Settings.SaveTextureBitmapsInFile = True
        self.layers = {}
        self.materials = {}
        self.blocks = {}
        self.textures = {}
        self.stats = Counter()
        self.layer('00_기본', True)

    def layer(self, name, visible):
        if name not in self.layers:
            layer = rh.Layer()
            layer.Name = name.replace('::', '·')
            layer.IsVisible = visible
            layer.Color = (92, 107, 121, 255)
            index = len(self.doc.Layers)
            self.doc.Layers.Add(layer)
            if len(self.doc.Layers) != index + 1:
                raise ValueError(f'Rhino 레이어 등록 실패 · {name}')
            self.layers[name] = index
        return self.layers[name]

    def attributes(self, layer, name, mid):
        a = rh.ObjectAttributes()
        a.LayerIndex = layer
        a.Name = name
        index, color, _ = self.material(mid)
        a.MaterialIndex = index
        a.MaterialSource = rh.ObjectMaterialSource.MaterialFromObject
        a.ObjectColor = color
        a.ColorSource = rh.ObjectColorSource.ColorFromObject
        a.WireDensity = -1
        return a

    def view(self):
        bbox = self.doc.Objects.GetBoundingBox()
        view = rh.ViewInfo()
        view.Name = '조감'
        view.DisplayModeId = uuid.UUID('cae60bae-2d51-4299-abf7-a339fca86f3b')  # Rhino 8 Rendered
        view.ShowConstructionGrid = False
        view.ShowWorldAxes = False
        vp = view.Viewport
        vp.SetCameraLocation(P(105000, -330000, 246000))
        vp.SetCameraDirection(rh.Vector3d(-105, 330, -246))
        vp.SetCameraUp(rh.Vector3d(0, 0, 1))
        vp.SetScreenPort(0, 1400, 990, 0, 0, 65535)
        vp.SetFrustum(-1.414, 1.414, -1, 1, 1, 5000000)
        vp.TargetPoint = bbox.Center
        if not vp.Extents(.47, bbox) or not vp.IsValid:
            raise ValueError('Rhino 조감 범위 계산 실패')
        # Project the actual terrain/roof bounds onto the view plane. Keep the
        # clip planes from Extents but avoid its large diagonal-sphere margins.
        span = np.asarray(tuple(bbox.Max)) - np.asarray(tuple(bbox.Min))
        height = max(np.abs(tuple(vp.CameraY)) @ span,
                     np.abs(tuple(vp.CameraX)) @ span / 1.414) * .55
        if height > 0:
            vp.SetFrustum(-1.414*height, 1.414*height, -height, height, vp.FrustumNear, vp.FrustumFar)
        self.doc.Views.Add(view)

    def finish(self, output, axes):
        self.view()
        self.doc.Strings.SetString('siteplan', 'units', axes)
        self.doc.Strings.SetString('siteplan', 'source', '지적도 및 대지 생성 · 브이월드 기반 대지 모델')
        self.stats.update(objects=len(self.doc.Objects), layers=len(self.doc.Layers),
                          definitions=len(self.blocks), textures=len(self.textures))
        self.stats['format'] = version = rhino_versions.target()
        # openNURBS fills a new archive's revision history with the desktop
        # account on its first write. A file-backed archive also serializes
        # its absolute path. Start a blank history and serialize without a
        # filename. Release the one temporary byte buffer before read-back.
        self.doc.Revision = 1
        options = rh.File3dmWriteOptions()
        options.Version = version
        if not Path(output).write_bytes(self.doc.ToByteArray(options)):
            raise ValueError(f'Rhino {version} 파일 저장 실패')
        validate(output, self.stats, self.textures)
        return dict(self.stats)


def validate(path, stats, textures):
    saved = rh.File3dm.Read(str(path))
    rhino_versions.check(saved, stats['format'])
    if saved.CreatedBy or saved.LastEditedBy:
        raise ValueError('Rhino 작성자 메타데이터 확인 실패')
    if 'grade' in stats:
        from .rhino_grade import OUTSIDE, LAYERS
        names = {layer.Name:layer.IsVisible for layer in saved.Layers}
        split = saved.Strings.GetValue('siteplan','splitGround') == '1'
        if ((not split and not names.get(OUTSIDE)) or not names.get(LAYERS['pad'])
                or any(names.get(k) for k in ('01_현황지형','04_사업대지','05_대지내 기존건물'))
                or json.loads(saved.Strings.GetValue('siteplan','grade')) != json.loads(json.dumps(stats['grade']))):
            raise ValueError('계획안 재열기 후 표시 상태 또는 계획고 기록 불일치')
    if (len(saved.Objects) != stats['objects'] or len(saved.Layers) != stats['layers']
            or len(saved.InstanceDefinitions) != stats['definitions']
            or not len(saved.Views) or not saved.Views[0].Viewport.IsValid):
        raise ValueError('Rhino 저장 후 개체 수, 레이어, 블록 또는 조감 불일치')
    if {f.Filename: hashlib.sha256(bytes(f.ToByteArray())).hexdigest()
            for f in saved.EmbeddedFiles} != textures:
        raise ValueError('Rhino 저장 후 내장 이미지 불일치')
    scene = stats.get('sceneMode')
    if scene:
        from .bodies import GROUND, PALETTE
        if saved.Strings.GetValue('siteplan','sceneMode') != scene:
            raise ValueError('Rhino 재열기 후 대지 표현 방식 불일치')
        if scene == 'geometry':
            if textures or any(m.GetBitmapTexture() for m in saved.Materials):
                raise ValueError('입체 모델에 불필요한 이미지 재질이 있습니다.')
        else:
            digest = saved.Strings.GetValue('siteplan','groundSHA256')
            expected_images = dict(stats.get('facadeTextures',{}))
            expected_images[f'siteplan_{digest[:20]}.png'] = digest
            if textures != expected_images or len(saved.EmbeddedFiles) != len(expected_images):
                raise ValueError('투영 지도 내장 검증 실패 · 3DM 형식과 원본 지도를 확인하세요.')
            mapped = hashlib.sha256()
    counts = Counter()
    for item in saved.Objects:
        g, attr = item.Geometry, item.Attributes
        if not g.IsValid or not 0 <= attr.LayerIndex < len(saved.Layers):
            raise ValueError(f'Rhino 개체 재열기 실패 · {attr.Name}')
        if attr.IsInstanceDefinitionObject:
            continue
        if isinstance(g, rh.InstanceReferenceGeometry):
            if not saved.InstanceDefinitions.FindId(g.ParentIdefId):
                raise ValueError('Rhino 블록 참조 누락')
            counts['instances'] += 1
        else:
            counts[type(g).__name__] += 1
        if isinstance(g, rh.Extrusion) and not g.IsSolid:
            raise ValueError('Rhino 건물 솔리드 재열기 실패')
        if isinstance(g, rh.Mesh):
            if scene == 'geometry' and len(g.TextureCoordinates):
                raise ValueError('입체 모델에 불필요한 이미지 좌표가 있습니다.')
            if scene and attr.GetUserString('siteplan.body') in GROUND:
                counts['terrain'] += int(attr.GetUserString('siteplan.upperFaces'))
                if (not 0 <= attr.MaterialIndex < len(saved.Materials) or
                        attr.MaterialSource != rh.ObjectMaterialSource.MaterialFromObject):
                    raise ValueError('Rhino 지형 재질 누락')
                material = saved.Materials[attr.MaterialIndex]
                if scene == 'geometry':
                    expected = (*bytes.fromhex(PALETTE[attr.GetUserString('siteplan.body')]),255)
                    if material.DiffuseColor != expected or attr.ObjectColor != expected:
                        raise ValueError('Rhino 지형 종류별 재질 불일치')
                else:
                    texture = material.GetBitmapTexture()
                    if not texture or not texture.Enabled or textures.get(texture.FileName) != digest:
                        raise ValueError('투영 지도 내장 재질과 지형 메시 연결 누락')
                    mapped.update(np.asarray(g.TextureCoordinates.ToFloatArray(),dtype='<f4').tobytes())
            if attr.GetUserString('siteplan.body'):
                if not g.IsSolid or saved.Layers[attr.LayerIndex].Name!=attr.GetUserString('siteplan.body'):
                    raise ValueError('Rhino 재열기 후 입체 또는 분류 오류 · '+attr.Name)
                counts['closedBodies'] += 1
            if attr.MaterialIndex >= 0 and saved.Materials[attr.MaterialIndex].GetBitmapTexture():
                if len(g.TextureCoordinates) != len(g.Vertices):
                    raise ValueError('지형 이미지 좌표 재열기 실패')
            counts['triangles'] += len(g.Faces)
    if scene and (not counts['terrain'] or counts['terrain'] != stats['terrain']):
        raise ValueError('Rhino 지형 상단 면 수 불일치')
    if scene == 'projection' and mapped.hexdigest() != stats['terrainUV']:
        raise ValueError('Rhino 저장 후 지형 정점별 투영 좌표 불일치')
    for key in ('closedBodies', 'Extrusion', 'instances', 'Mesh', 'triangles', 'PolylineCurve', 'Point', 'TextDot'):
        if counts[key] != stats.get(key, 0):
            raise ValueError(f'Rhino 재열기 {key} 수량 불일치 · {counts[key]}/{stats.get(key, 0)}')

"""Hydrography footprints, evidence and unresolved shoreline topology."""

import hashlib
import json
import math
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from shapely import (GeometryCollection, Polygon, STRtree, force_2d, get_parts,
                     make_valid, normalize, set_precision, union_all)
from shapely.errors import GEOSException
from shapely.geometry import shape
from shapely.ops import polygonize_full

from .hydro_data import COAST, RIVER, WORLDCOVER, WORLDCOVER_CREDIT


CONTROL = '수계확정.geojson'
GRID = .01
MIN_AREA = .05
LAKE_GAP = 30
LAKE_MARGIN = 1100


def _parts(geom, kinds):
    for part in get_parts(geom):
        if part.is_empty:
            continue
        if part.geom_type in kinds:
            yield part
        elif part.geom_type.startswith('Multi') or part.geom_type == 'GeometryCollection':
            yield from _parts(part, kinds)


def _key(kind, geometry):
    canonical = normalize(set_precision(geometry, GRID))
    return kind + '-' + hashlib.sha256(canonical.wkb).hexdigest()[:20]


def _number(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass
class WaterFace:
    id: str
    kind: str
    polygon: Polygon
    source: str
    source_ids: tuple
    shore: object
    clip: object
    height_el: float | None = None
    status: str = 'accepted'
    evidence: tuple = ()

    def model_data(self, local, level):
        def line(ring):
            return [list(local(x, y)[:2]) for x, y in ring.coords]

        level = level or {}
        return dict(id=self.id, sourceKey=self.source_key, kind=self.kind, status=self.status, source=self.source,
                    sourceIds=list(self.source_ids), area=round(self.polygon.area, 4),
                    loops=[line(ring) for ring in (self.polygon.exterior, *self.polygon.interiors)],
                    shore=[line(part) for part in _parts(self.shore, {'LineString', 'LinearRing'})],
                    clip=[line(part) for part in _parts(self.clip, {'LineString', 'LinearRing'})],
                    heightEl=level.get('heightEl', self.height_el), height=level.get('height'),
                    heightBasis=level.get('heightBasis', '사용자 확인 모델 표고' if self.height_el is not None else '미확인'),
                    evidence=list(self.evidence))

    @property
    def source_key(self):
        source = '\0'.join((self.source, *self.source_ids)).encode()
        return self.kind + '-src-' + hashlib.sha256(source).hexdigest()[:20]


@dataclass
class Hydrology:
    faces: list = field(default_factory=list)
    candidates: list = field(default_factory=list)
    review: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def terrain_polygons(self):
        return [face.polygon for face in self.faces if face.kind == 'river']

    @property
    def terrain_ids(self):
        return [face.id for face in self.faces if face.kind == 'river']

    def note(self, source, ident, status, reason, geometry=None):
        item = dict(source=source, id=ident, status=status, reason=reason)
        if geometry is not None:
            item['_geometry'] = geometry
        self.review.append(item)

    def model_data(self, local, levels=None):
        levels = levels or {}
        review = []
        for source in self.review:
            item = {key: value for key, value in source.items() if key != '_geometry'}
            geo = source.get('_geometry')
            if geo is not None:
                item['paths'] = [[list(local(x, y)[:2]) for x, y in part.coords]
                                 for part in _parts(geo, {'LineString', 'LinearRing', 'Point'})]
            review.append(item)
        return dict(surfaces=[face.model_data(local, levels.get(face.id)) for face in self.faces],
                    candidates=[face.model_data(local, None) for face in self.candidates],
                    review=review, sources=self.sources,
                    identity='sourceKey는 같은 출처·ID 목록에서 유지됩니다. 물가가 잘리는 범위에 따라 표면 id가 달라집니다.')


def _read_controls(path, coverage, hydro):
    lakes, points = [], []
    if path is None or not Path(path).is_file():
        hydro.sources.append(dict(source=CONTROL, status='missing', count=0))
        return lakes, points
    try:
        with Path(path).open('rb') as file:
            raw = file.read(6 * 1024 * 1024 + 1)
        if len(raw) > 6 * 1024 * 1024:
            raise ValueError('수계확정 파일 6MiB 초과')
        data = json.loads(raw)
        crs = data.get('crs')
        if isinstance(crs, dict):
            crs = (crs.get('properties') or {}).get('name')
        if data.get('type') != 'FeatureCollection' or crs != 'EPSG:5186' or not isinstance(data.get('features'), list):
            raise ValueError('수계확정 FeatureCollection 또는 EPSG:5186 표기 누락')
    except (OSError, ValueError, AttributeError, RecursionError):
        hydro.warnings.append('수계확정.geojson을 읽을 수 없습니다. EPSG:5186 FeatureCollection 형식과 파일 크기를 확인하세요.')
        hydro.sources.append(dict(source=CONTROL, status='failed', count=0))
        return lakes, points
    seen = set()
    invalid = 0
    for index, feature in enumerate(data['features'], 1):
        ident = f'행 {index}'
        try:
            geom = force_2d(shape(feature['geometry']))
            props = feature['properties']
            kind = props['kind']
            allowed = {'lake': ('Polygon', 'MultiPolygon'), 'sea': ('Point',), 'land': ('Point',)}
            if geom.geom_type not in allowed.get(kind, ()) or geom.is_empty or not geom.is_valid:
                raise ValueError('수계확정 폴리곤 또는 해상·육지점 형식 오류')
            ident = str(feature.get('id') or props.get('id') or _key(kind, geom))
            if ident in seen:
                raise ValueError('수계확정 원본 ID 중복')
            seen.add(ident)
            if not geom.intersects(coverage):
                continue
            height = props.get('heightEl')
            if kind == 'lake':
                if height is not None and (not _number(height) or props.get('verticalDatum') != 'model-el'):
                    hydro.note(CONTROL, ident, 'held', '수위 보류 · model-el 수직기준과 숫자 높이 필요')
                    height = None
                lakes.append((ident, geom, height))
            else:
                points.append((ident, geom, kind == 'sea'))
        except (TypeError, ValueError, KeyError, AttributeError, GEOSException):
            invalid += 1
            hydro.note(CONTROL, ident, 'held', '잘못되거나 중복된 수계확정 입력')
    hydro.sources.append(dict(source=CONTROL, status='partial' if invalid else 'ok', count=len(lakes) + len(points)))
    return lakes, points


def _read_vector(reader, source, hydro):
    try:
        items = list(reader())
    except (OSError, ValueError, RuntimeError, KeyError, GEOSException) as error:
        hydro.sources.append(dict(source=source, status='failed', count=0, reason=type(error).__name__))
        hydro.note(source, '', 'missing', '조회 실패 · 다른 출처의 근거를 별도로 사용')
        hydro.warnings.append(f'{source} 조회 미완료 · {type(error).__name__}')
        return None
    hydro.sources.append(dict(source=source, status='ok' if items else 'empty', count=len(items)))
    return items


def _append_faces(output, kind, geometry, shore, area, source, ids, *, height=None, status='accepted', evidence=()):
    clip_zone = area.boundary.buffer(.002)
    source_zone = shore.buffer(.002)
    for part in _parts(geometry, {'Polygon'}):
        clipped = sorted(_parts(part.intersection(area), {'Polygon'}), key=lambda geo: geo.bounds)
        root = kind + '-' + hashlib.sha256(('\0'.join(ids) + '\0' + _key(kind, part)).encode()).hexdigest()[:16]
        for index, polygon in enumerate(clipped, 1):
            if polygon.area <= MIN_AREA:
                continue
            edge = polygon.boundary
            # GIS overlay can shorten a clip-edge by a few numerical units at an intersection.
            clip_edge = edge.intersection(clip_zone)
            shore_edge = edge.difference(clip_zone).intersection(source_zone)
            ident = root if len(clipped) == 1 else f'{root}-{index}'
            output.append(WaterFace(ident, kind, polygon, source, ids, shore_edge, clip_edge,
                                    height_el=height, status=status, evidence=evidence))


def _coastal_topology(items, extent):
    lines, invalid = [], []
    for ident, _, geom in items:
        if geom.geom_type not in ('LineString', 'MultiLineString') or geom.is_empty or not geom.is_valid:
            invalid.append(ident)
            continue
        clipped = geom.intersection(extent)
        if not clipped.is_empty:
            lines.append((ident, clipped))
    if not lines:
        return [], GeometryCollection(), GeometryCollection(), invalid, lines
    coast = union_all([line for _, line in lines], grid_size=GRID)
    network = union_all([set_precision(extent.boundary, GRID), coast], grid_size=GRID)
    polygons, cuts, dangles, invalid_rings = polygonize_full(list(_parts(network, {'LineString', 'LinearRing'})))
    unresolved = union_all([cuts, dangles, invalid_rings])
    return list(_parts(polygons, {'Polygon'})), coast, unresolved, invalid, lines


def _sea_faces(polygons, coast, manual_points, satellite, hydro):
    tree = STRtree(polygons)
    links = [[] for _ in polygons]
    for left, polygon in enumerate(polygons):
        for right in tree.query(polygon, predicate='touches'):
            if right > left and polygon.boundary.intersection(polygons[right].boundary).intersection(coast).length > GRID:
                links[left].append(right)
                links[right].append(left)
    if not any(links):
        hydro.note(COAST, '', 'held', '해안선을 경계로 공유하는 양쪽 면을 확인할 수 없음', coast)
        return []
    seeds = [[] for _ in polygons]
    for ident, point, wet in manual_points:
        matches = tree.query(point, predicate='within')
        if len(matches) != 1 or point.distance(coast) <= .02:
            hydro.note(CONTROL, ident, 'held', '해상·육지점이 유효한 해안 위상면 안에 없음', point)
            continue
        seeds[matches[0]].append((wet, f'{CONTROL} {ident}', True))
    if satellite:
        land_tree, wet_tree = STRtree(satellite['land']), STRtree(satellite['wet'])
        for idx, polygon in enumerate(polygons):
            safe = polygon.buffer(-15)
            if safe.is_empty:
                continue
            dry = len(land_tree.query(safe, predicate='contains'))
            wet = len(wet_tree.query(safe, predicate='contains'))
            if dry + wet >= 3 and max(dry, wet) / (dry + wet) >= .9:
                seeds[idx].append((wet > dry, f'{WORLDCOVER} · 육지 {dry}점 / 수역 {wet}점', False))
    seen, result = set(), []
    for root in range(len(polygons)):
        if root in seen or not links[root]:
            continue
        parity, queue, conflict = {root: False}, deque([root]), False
        while queue:
            idx = queue.popleft()
            for other in links[idx]:
                if other not in parity:
                    parity[other] = not parity[idx]
                    queue.append(other)
                elif parity[idx] == parity[other]:
                    conflict = True
        seen.update(parity)
        evidence = [(wet != parity[idx], description, manual, idx, wet)
                    for idx in parity for wet, description, manual in seeds[idx]]
        manual = [item for item in evidence if item[2]]
        selected = manual or evidence
        labels = {item[0] for item in selected}
        if conflict or len(labels) != 1 or (not manual and {item[4] for item in selected} != {True, False}):
            hydro.note(COAST, '', 'held', '해안 양쪽 방향 근거 부족 또는 충돌', coast)
            continue
        reference = next(iter(labels))
        if manual and any(item[0] != reference for item in evidence):
            hydro.note(COAST, '', 'substituted', '위성 분류와 다른 면에 사용자 확인점을 우선 적용', coast)
        descriptions = tuple(item[1] for item in selected)
        result.extend((polygons[idx], descriptions) for idx, inverted in parity.items() if reference != inverted)
    return result


def _satellite_read(reader, extent, hydro):
    if reader is None:
        return None
    try:
        evidence = reader(extent)
    except Exception as error:
        hydro.sources.append(dict(WORLDCOVER_CREDIT, status='failed', count=0, reason=type(error).__name__))
        hydro.note(WORLDCOVER, '', 'missing', '위성 보조 자료 미확보 · 공식·사용자 경계로 계속')
        return None
    hydro.sources.append(dict(WORLDCOVER_CREDIT, status='ok', count=len(evidence['water']),
                              tiles=evidence.get('tiles', []), pixels=evidence.get('pixels')))
    return evidence


def _river_polygon(geom, extent, ident, hydro):
    geom = force_2d(geom)
    if geom.geom_type in ('Polygon', 'MultiPolygon') and not geom.is_empty:
        if geom.is_valid:
            return geom.intersection(extent)
        if geom.area > 0:
            # Distinct topology repairs must agree in the area being modeled.
            repairs = [union_all(list(_parts(make_valid(geom, method=method), {'Polygon'}))).intersection(extent)
                       for method in ('linework', 'structure')]
            if not repairs[1].is_empty and repairs[0].symmetric_difference(repairs[1]).area <= MIN_AREA:
                hydro.note(RIVER, ident, 'substituted', '원본 고리 오류 · 두 위상 복구의 면이 조회 범위 내에서 일치')
                return repairs[1]
    hydro.note(RIVER, ident, 'held', '유효하지 않은 하천 면 · 보수 결과 불일치 또는 면 근거 없음')
    return None


def resolve(area, query, *, coastline=None, controls_path=None, satellite=None):
    hydro = Hydrology()
    extent = area.buffer(50).envelope
    coverage = area.buffer(LAKE_MARGIN).envelope
    lakes, manual = _read_controls(controls_path, coverage, hydro)
    raw_rivers = _read_vector(lambda: query(RIVER, area=extent), RIVER, hydro)
    raw_sea = _read_vector(lambda: coastline(extent), COAST, hydro) if coastline is not None else None
    evidence = _satellite_read(satellite, coverage, hydro)
    river_geoms, river_ids = [], []
    unchecked_river = False
    for ident, _, geom in raw_rivers or ():
        polygon = _river_polygon(geom, extent, str(ident), hydro)
        if polygon is None:
            unchecked_river = True
        elif not polygon.is_empty:
            river_geoms.append(polygon)
            river_ids.append(str(ident))
    rivers = union_all(river_geoms)
    lake_mask = GeometryCollection()
    for ident, geometry, height in lakes:
        # A verified shoreline also reserves any dry island holes against lower-priority sources.
        if geometry.intersection(lake_mask).area > MIN_AREA:
            hydro.note(CONTROL, ident, 'held', '앞선 확정 경계와 중첩 · 중복 수면 생성 보류')
            continue
        _append_faces(hydro.faces, 'lake', geometry, geometry.boundary, area, CONTROL, (ident,), height=height)
        lake_mask = union_all([lake_mask, *(Polygon(p.exterior) for p in _parts(geometry, {'Polygon'}))])
    sea_geoms, coast = [], GeometryCollection()
    if raw_sea:
        polygons, coast, unresolved, invalid, lines = _coastal_topology(raw_sea, extent)
        if not unresolved.is_empty and not invalid:
            larger = area.buffer(150).envelope
            expanded = _read_vector(lambda: coastline(larger), COAST, hydro)
            if expanded is not None:
                polygons, coast, unresolved, invalid, lines = _coastal_topology(expanded, larger)
                hydro.note(COAST, '', 'retried', '열린 끝 대조를 위해 조회 여유 50m에서 150m로 확장')
        for ident in invalid:
            hydro.note(COAST, ident, 'held', '유효하지 않은 해안선')
        if invalid or not unresolved.is_empty or not polygons:
            hydro.note(COAST, '', 'held', '해안선 열린 끝 또는 닫힌 위상면 부족 · 임의 연결 보류',
                       unresolved if not unresolved.is_empty else coast)
        else:
            for polygon, proofs in _sea_faces(polygons, coast, manual, evidence, hydro):
                ids = tuple(sorted({ident for ident, line in lines if polygon.boundary.distance(line) <= GRID * 2}))
                included = polygon.difference(lake_mask)
                sea_geoms.append(included)
                _append_faces(hydro.faces, 'sea', included, coast, area, COAST, ids, evidence=proofs)
    elif manual:
        hydro.note(COAST, '', 'held', '해상·육지점이 있으나 교차 확인할 해안선 없음')
    seas = union_all(sea_geoms)
    taken = union_all([lake_mask, seas])
    index = STRtree(river_geoms)
    for river in _parts(rivers, {'Polygon'}):
        ids = tuple(sorted({river_ids[i] for i in index.query(river, predicate='intersects')}))
        included = river.difference(taken)
        if river.area - included.area > MIN_AREA:
            hydro.note(RIVER, ', '.join(ids), 'substituted', '사용자 확정 또는 공식 해안과 겹쳐 하천 면을 나눔')
        _append_faces(hydro.faces, 'river', included, river.boundary, area, RIVER, ids,
                      evidence=('브이월드 하천망 평면 자료',))
    if evidence and raw_sea == [] and raw_rivers is not None and not unchecked_river:
        protected = union_all([rivers, lake_mask])
        for body in evidence['water']:
            if not body.is_valid or body.area < 1500 or not body.intersects(area):
                continue
            if body.distance(evidence['coverage'].boundary) < 15 or (not protected.is_empty and body.distance(protected) < LAKE_GAP):
                hydro.note(WORLDCOVER, _key('lake', body), 'held', '조회 절단 또는 하천·확정 수계 30m 이내의 위성 수역')
                continue
            _append_faces(hydro.candidates, 'lake', body, body.boundary, area, WORLDCOVER,
                          tuple(evidence.get('tiles', ())), status='candidate', evidence=('10m 격자 분류 80의 닫힌 수역',))
    hydro.faces.sort(key=lambda face: (face.kind, face.id))
    hydro.candidates.sort(key=lambda face: face.id)
    return hydro

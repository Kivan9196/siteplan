"""Assign surveyed objects to one height-supported surface in EPSG:5186."""
from collections import Counter, defaultdict
import math

import numpy as np
import shapely as sh

GROUND = 'ground'
HEIGHT_TOLERANCE = 1.25
DECK_CLEARANCE = 1.5


def water_id(records, index):
    return records[index].id if index < len(records) else f'water:{index + 1}'


def polygons(shape, minimum=1.e-6):
    if not shape.is_empty and shape.geom_type == 'Polygon':
        if shape.area >= minimum:
            yield shape
    elif shape.geom_type in ('MultiPolygon', 'GeometryCollection'):
        for piece in shape.geoms:
            yield from polygons(piece, minimum)


def samples(geometry):
    """Include segment interiors so matching endpoints alone cannot assign a deck."""
    points = sh.get_coordinates(geometry, include_z=True)
    if not len(points) or not geometry.has_z or not np.isfinite(points).all() or np.any(np.abs(points[:, 2]) > 2000):
        return None
    pieces = sh.get_parts(geometry)
    sampled = []
    for part in pieces:
        sequences = [part.exterior, *part.interiors] if part.geom_type == 'Polygon' else [part]
        for sequence in sequences:
            coordinates = sh.get_coordinates(sequence, include_z=True)
            if not len(coordinates):
                continue
            for a, b in zip(coordinates, coordinates[1:]):
                count = max(1, math.ceil(math.hypot(*(b[:2] - a[:2])) / 5.))
                sampled.extend(a + np.arange(count)[:, np.newaxis] / count * (b - a))
            sampled.append(coordinates[-1])
    return np.array(sampled) if sampled else None


class Deck:
    def __init__(self, faces, origin):
        self.origin = np.asarray(origin[:2])
        self.triangles = np.asarray(faces, float)
        self.shapes = sh.polygons(self.triangles[:, :, :2] + self.origin)
        self.footprint = sh.union_all(self.shapes)
        self.tree = sh.STRtree(self.shapes)
        base = self.triangles[:, 0]
        edges = self.triangles[:, 1:] - base[:, np.newaxis]
        self.base = base
        self.gradient = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]

    def height(self, xy, ids):
        local = xy - self.origin
        base = self.base[ids]
        return base[..., 2] + ((local - base[..., :2]) * self.gradient[ids]).sum(axis=-1)

    def matches(self, xyz, datum):
        points = sh.points(xyz[:, :2])
        point_ids, faces = self.tree.query(points, predicate='dwithin', distance=.025)
        candidate = self.height(xyz[point_ids, :2], faces)
        within = np.abs(xyz[point_ids, 2] - datum - candidate) <= HEIGHT_TOLERANCE
        return len(np.unique(point_ids[within])) == len(points)

    def mesh(self, polygons_to_place, lift):
        """Clip marks or a sidewalk to triangles before interpolating their Z."""
        if not polygons_to_place:
            return []
        shapes = np.asarray(polygons_to_place, dtype=object)
        source, target = self.tree.query(shapes, predicate='intersects')
        pieces = sh.intersection(shapes[source], self.shapes[target])
        result = []
        for piece, face in zip(pieces, target):
            for polygon in polygons(piece):
                for tri in sh.get_parts(sh.constrained_delaunay_triangles(polygon)):
                    if tri.area < 1.e-6:
                        continue
                    xy = sh.get_coordinates(tri)[:3]
                    z = self.height(xy, face) + lift
                    result.append(np.column_stack((xy - self.origin, z)).round(6).tolist())
        return result

    def path(self, line, step=2.):
        """Split a line at deck creases. Every segment remains on its own face."""
        result = []
        for face in self.tree.query(line, predicate='intersects'):
            for part in sh.get_parts(line.intersection(self.shapes[face])):
                if part.geom_type != 'LineString' or part.length <= .01:
                    continue
                xy = sh.get_coordinates(sh.segmentize(part, step))
                z = self.height(xy, face)
                result.append(np.column_stack((xy - self.origin, z)).round(6).tolist())
        return result


class Model:
    def __init__(self, data, waters, roads, area, water_records=()):
        self.data = data
        self.origin = data['origin']
        self.area = area
        self.water = sh.union_all(waters)
        sh.prepare(self.water)
        self.water_rows = []
        self.water_levels = []
        self.decisions = {}
        self.decks = {}
        self.lower = {}
        self._ground_height = None
        info = data['detail']
        enabled = data.get('elements')
        self.decks_enabled = enabled is None or 'decks' in enabled
        for index, polygon in enumerate(waters):
            ident = water_id(water_records, index)
            height = info.get('water_sources', {}).get(ident, {})
            el = height.get('heightEl')
            source = water_records[index].source if index < len(water_records) else ident
            self.water_rows.append(dict(id=ident, kind='water', source=source,
                                        status='represented' if el is not None else 'held',
                                        heightEl=el, reason=height.get('reason', '수위 근거 없음')))
            if el is not None:
                self.water_levels.append((polygon, el))
        faces = defaultdict(list)
        deck_reasons = defaultdict(list)
        for row in info.get('deck_sources', []):
            start, count = row['start'], row['count']
            faces[row['id']].extend(info['decks'][start:start + count])
            if row.get('reason') and row['reason'] not in deck_reasons[row['id']]:
                deck_reasons[row['id']].append(row['reason'])
        self.decks = {ident: Deck(triangles, self.origin) for ident, triangles in faces.items() if triangles}
        self.deck_rows = {}
        candidates = defaultdict(list)
        for kind, fid, polygon, code in roads:
            if kind == '차도' and str(code) == '3':
                candidates[f'deck:{fid}'].append(sh.force_2d(polygon))
        self.deck_masks = {ident: sh.union_all(parts) for ident, parts in candidates.items()}
        self.deck_ids = list(self.deck_masks)
        self.deck_tree = sh.STRtree(list(self.deck_masks.values()))
        for ident in self.deck_ids:
            deck = self.decks.get(ident)
            source = ident.removeprefix('deck:')
            status = 'held' if deck is None else ('represented' if self.decks_enabled else 'disabled')
            reason = {'held': info.get('deck_holds',{}).get(source,'상판 표고·이격 근거 부족'),
                      'represented': ' · '.join(deck_reasons[ident]) or '차도 원본 Z로 상판 분리',
                      'disabled': '상판 생성 꺼짐'}[status]
            self.deck_rows[ident] = dict(id=ident, kind='deck', source=source,status=status,reason=reason)
            if deck is not None:
                z = deck.triangles[:, :, 2] + self.origin[2]
                self.deck_rows[ident].update(minEl=round(float(z.min()), 3), maxEl=round(float(z.max()), 3))

    def ground_height(self, xy):
        if self._ground_height is None:
            nodes = np.asarray(self.data.get('nodes', []), dtype=float)
            if len(nodes) >= 3:
                from scipy.interpolate import LinearNDInterpolator
                self._ground_height = LinearNDInterpolator(nodes[:, :2], nodes[:, 2])
            else:
                return np.full(len(xy), np.nan)
        return self._ground_height(xy - self.origin[:2]) + self.origin[2]

    def register_underpasses(self, links, ramps, enabled):
        linked = {row['key'] for row in ramps if row.get('key')}
        for link in sorted(links):
            ident = f'underpass:{link}'
            status = 'represented' if link in linked else ('held' if enabled else 'disabled')
            reason = {'represented': 'A2·C3·표고가 일치한 진입부', 'held': '진입부·높이 근거 부족',
                      'disabled': '지하차도 생성 꺼짐'}[status]
            self.lower[ident] = dict(id=ident, kind='underpass', source=link, status=status, reason=reason)

    def add_approach(self, ident, triangles, shape, rails, nodes, quality):
        info = self.data['detail']
        source = self.deck_rows[ident]['source']
        info['deck_sources'].append(dict(id=ident,source=source,start=len(info['decks']),count=len(triangles),
                                         railIds=rails,nodeIds=nodes,transition=quality,
                                         reason='A2 노드와 양측 C3 경계를 사용한 건조 접속부 · 끝 단면을 기존 도로 표고로 보간'))
        info['decks'].extend(triangles)
        self.decks[ident] = Deck([*self.decks[ident].triangles,*triangles],self.origin)
        self.deck_masks[ident] = self.deck_masks[ident].union(shape)
        self.deck_tree = sh.STRtree(list(self.deck_masks.values()))
        self.record(source,'교량 육지 접속부',ident,'assigned',
                    f'양측 측량선 {", ".join(rails)} · 공통 A2 노드 {", ".join(nodes)} · 지상과 끝 단차 '
                    f'{quality["endGap"]:.4f}m · 접속부 최대 보정 {quality["maxAdjustment"]:.4f}m · '
                    f'최대 종단경사 {quality["maxGradePct"]:.2f}%')

    def record(self, ident, role, support, status, reason):
        ident = str(ident)
        self.decisions[(ident, role, support, status, reason)] = dict(id=ident, role=role, support=support,
                                                                     status=status, reason=reason)

    def over_water(self, geometry):
        if self.water.is_empty or not self.water.intersects(geometry):
            return False
        dimension = sh.get_dimensions(geometry)
        if dimension == 0:
            return True
        overlap = geometry.intersection(self.water)
        return (overlap.area if dimension == 2 else overlap.length) > 1.e-8

    def ground_clip(self, geometry):
        if self.water.is_empty or not self.water.intersects(geometry):
            return geometry
        return geometry.difference(self.water)

    def furniture_clear(self, rows, reach, role):
        """Conservatively withhold inferred fixtures beside an unresolved upper level."""
        if not rows or (self.water.is_empty and not len(self.deck_ids)):
            return rows
        pts = sh.points(np.asarray([row[:2] for row in rows]))
        wet = sh.dwithin(self.water, pts, reach)
        elevated = set(self.deck_tree.query(pts,predicate='dwithin',distance=reach)[0])
        result = []
        for i,row in enumerate(rows):
            if wet[i] or i in elevated:
                x,y = row[:2]
                reason = '수면에 닿는 배치 후보' if wet[i] else '상판 하부 시설물 여유 높이 미확인'
                self.record(f'{x:.3f},{y:.3f}',role,GROUND,'held',reason)
            else:
                result.append(row)
        return result

    def resolves(self, geometry, heights=None):
        """Return support and reason, preserving verified ground beneath decks."""
        xy = sh.force_2d(geometry)
        candidates = [self.deck_ids[i] for i in self.deck_tree.query(xy, predicate='intersects')]
        wet = self.over_water(xy)
        if not candidates:
            return (None, '수면과 중첩하며 지지면 근거 없음') if wet else (GROUND, '지면')
        xyz = samples(geometry)
        if xyz is None or self.data.get('flat') or self.data.get('regional'):
            return None, '복층 중첩의 원본 표고 근거 부족'
        base = self.ground_height(xyz[:, :2]) if heights is None else heights(xyz[:, :2]) + self.origin[2]
        ground = not wet and np.isfinite(base).all() and np.max(np.abs(xyz[:, 2] - base)) <= HEIGHT_TOLERANCE
        matches = [ident for ident in candidates if ident in self.decks
                   and self.decks[ident].footprint.buffer(.025).covers(xy)
                   and self.decks[ident].matches(xyz, self.origin[2])]
        if len(matches) + ground > 1:
            return None, '원본 표고가 여러 지지면에 맞아 구분 보류'
        if ground:
            return GROUND, '상판 아래 지면 표고 일치'
        if matches:
            if self.decks_enabled:
                return matches[0], '상판 범위와 원본 표고 일치'
            return None, '해당 상판 생성 꺼짐'
        return None, '상판·지면 중 하나를 고를 표고 근거 부족'

    def ground_parts(self, kind, fid, polygon, code):
        if str(code) == '4' or (kind == '차도' and str(code) == '3'):
            return []
        geometry = sh.force_2d(polygon)
        if self.deck_tree.query(geometry, predicate='intersects').size:
            support, reason = self.resolves(polygon)
            if support != GROUND:
                self.record(fid, kind, support, 'held' if support is None else 'assigned', reason)
                return []
        result = self.ground_clip(geometry)
        if not result.equals(geometry):
            self.record(fid, kind, GROUND, 'clipped', '수면과 중첩된 지상 부분 제외')
        return list(polygons(result))

    def report(self):
        surface_rows = [dict(id=GROUND, kind=GROUND, source='terrain', status='represented', reason='모델 지형 TIN'),
                        *self.water_rows, *self.deck_rows.values(), *self.lower.values()]
        decisions = list(self.decisions.values())
        return dict(surfaces=surface_rows, decisions=decisions,
                    counts=dict(Counter(row['status'] for row in decisions)))

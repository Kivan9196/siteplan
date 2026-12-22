"""Prepare the same water faces and shore lines for SketchUp and DXF."""

from collections import Counter, defaultdict
from math import floor, hypot
import numpy as np
from shapely import STRtree, constrained_delaunay_triangles, get_parts
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon

TOLERANCE_M = .0001


def _usable(points):
    a, b, c = np.asarray(points)[:, :3]
    longest = max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b))
    return longest > 0 and np.linalg.norm(np.cross(b - a, c - a)) >= longest * TOLERANCE_M


class _WeldedGround:
    """Canonicalize vertices within export precision while preserving original TIN nodes."""

    def __init__(self, points, uv):
        self.points = points
        self.uv = uv
        self.index = defaultdict(list)
        for i, p in enumerate(points):
            self.index[self.bucket(*p[:2])].append(i)

    @staticmethod
    def bucket(x, y):
        return floor(x / TOLERANCE_M), floor(y / TOLERANCE_M)

    def weld(self, x, y, z):
        cell_x, cell_y = self.bucket(x, y)
        nearby = []
        for a in range(cell_x - 1, cell_x + 2):
            for b in range(cell_y - 1, cell_y + 2):
                for i in self.index.get((a, b), []):
                    dx, dy = self.points[i][0] - x, self.points[i][1] - y
                    distance = hypot(dx, dy)
                    if distance <= TOLERANCE_M:
                        nearby.append((distance, i))
        if nearby:
            return min(nearby)[1]
        key = (round(x, 8), round(y, 8))
        i = len(self.points)
        self.points.append([*key, round(z, 6), *self.uv(*key)])
        self.index[cell_x, cell_y].append(i)
        return i


def prepare(data, hydro, site, local):
    """Preserve the design site and let water and shore output be selected independently."""
    ox, oy, _ = data['origin']
    local_site = translate(site, -ox, -oy)
    selected = data['elements']
    water = []
    for row in hydro['surfaces']:
        polygon = Polygon(row['loops'][0], row['loops'][1:])
        height = row['height']
        accepted = height is not None and row['status'] == 'accepted' and polygon.is_valid
        if not polygon.is_valid:
            hydro['review'].append(dict(id=row['id'], source=row['source'], status='held',
                                        reason='모델 좌표의 수면 경계가 유효하지 않아 출력을 보류했습니다.'))
        if accepted and polygon.intersection(local_site).area > .000001:
            hydro['review'].append(dict(id=row['id'], source=row['source'], status='held',
                                        reason='사업대지와 수면이 겹쳐 형상 출력을 보류했습니다.'))
            accepted = False
        row['surfaceOutput'] = accepted and 'water_surface' in selected
        row['shoreOutput'] = accepted and 'water_shore' in selected and bool(row['shore'])
        if row['surfaceOutput']:
            triangles = [
                [[float(x), float(y), height] for x, y in tri.exterior.coords[:-1]]
                for tri in get_parts(constrained_delaunay_triangles(polygon))
            ]
            triangles = [triangle for triangle in triangles if _usable(triangle)]
            if not triangles:
                row['surfaceOutput'] = False
                hydro['review'].append(dict(id=row['id'], source=row['source'], status='held',
                                            reason='수면을 삼각면으로 구성할 수 없습니다.'))
                continue
            row['triangles'] = triangles
            row['outputArea'] = polygon.area
            water.append(polygon)
    for row in hydro.get('candidates', []):
        row['reviewLines'] = [
            [[x, y, local(x + ox, y + oy)[2] + .02] for x, y in ring] for ring in row['loops']
        ] if 'water_candidate' in selected else []
    data['hydro'] = hydro
    return water


def _land_pieces(points, water, tree):
    triangle = Polygon([p[:2] for p in points])
    hits = tree.query(triangle, predicate='intersects')
    if not len(hits):
        return None
    land = triangle
    for index in hits:
        land = land.difference(water[index])
    if land.equals(triangle):
        return None
    if land.is_empty:
        return []
    plane = np.linalg.solve([[x, y, 1] for x, y, _ in points], [z for _, _, z in points])
    return [
        [[x, y, float(plane[0] * x + plane[1] * y + plane[2])] for x, y in tri.exterior.coords[:-1]]
        for tri in get_parts(constrained_delaunay_triangles(land)) if tri.area >= 1e-8
    ]


def separate_terrain(data, water, uv):
    """Remove the rendered ground under active water, without inventing a submerged bed."""
    if not water:
        return
    tree = STRtree(water)
    nodes = data['nodes']
    node_index = _WeldedGround(nodes, uv)
    faces = []
    changed = False
    skipped = 0
    original = data['triangles']
    if data.get('radius'):
        _verify_original_rim(original, nodes, data['radius'])
    _bank_joins(data, original)
    for face in original:
        points = [nodes[i][:3] for i in face]
        pieces = _land_pieces(points, water, tree)
        if pieces is None:
            faces.append(face)
            continue
        changed = True
        for piece in pieces:
            indices = [node_index.weld(*point) for point in piece]
            if len(set(indices)) == 3 and _usable([nodes[i] for i in indices]):
                faces.append(indices)
            else:
                skipped += 1
    data['hydro']['terrainCut'] = changed
    data['hydro']['groundDegenerateRemoved'] = skipped
    if changed:
        if not faces:
            raise ValueError('수면 출력 후 지상 지형이 남지 않습니다. 수계와 대지 경계를 확인하세요.')
        ground_area = sum(_xy_area([nodes[i] for i in face]) for face in faces)
        if not data.get('underpasses'):
            original_area = sum(_xy_area([nodes[i] for i in face]) for face in original)
            water_area = sum(polygon.area for polygon in water)
            tolerance = .02 + sum(polygon.length for polygon in water) * TOLERANCE_M
            if abs(ground_area + water_area - original_area) > tolerance:
                raise ValueError('수면과 지상 지형의 결합 면적이 현황 범위와 다릅니다.')
        data['hydro']['groundArea'] = ground_area
        data['triangles'] = faces
        outside = []
        for triangle in data['grading']['outside']:
            pieces = _land_pieces([p[:3] for p in triangle], water, tree)
            if pieces is None:
                outside.append(triangle)
            else:
                for piece in pieces:
                    indices = [node_index.weld(*point) for point in piece]
                    if len(set(indices)) == 3 and _usable([nodes[i] for i in indices]):
                        outside.append([nodes[i] for i in indices])
        data['grading']['outside'] = outside


def _xy_area(points):
    a, b, c = points
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2


def _verify_original_rim(faces, nodes, radius):
    edges = Counter(tuple(sorted((face[i - 1], point))) for face in faces for i, point in enumerate(face))
    rim = [edge for edge, count in edges.items() if count == 1 and
           all(abs(hypot(*nodes[i][:2]) - radius) < .001 for i in edge)]
    if len(rim) != 1440:
        raise ValueError('수면을 분리하기 전 지형의 원형 모델 경계를 확인하세요.')


def _bank_joins(data, original):
    # Model the visible closure between each known shoreline and the existing terrain.
    # Clipping arcs and box limits are open and never receive a bank closure.
    nodes = data['nodes']
    triangles = [Polygon([nodes[i][:2] for i in indices]) for indices in original]
    tree = STRtree(triangles)
    for row in data['hydro']['surfaces']:
        if row['surfaceOutput']:
            row['bankFaces'] = [face for face in _bank_faces(row, original, nodes, triangles, tree) if _usable(face)]


def _bank_faces(row, original, nodes, triangles, tree):
    water_z = row['height']
    output = []
    seen = set()
    for shore in row['shore']:
        line = LineString(shore)
        for index in tree.query(line, predicate='intersects'):
            vertices = [nodes[i][:3] for i in original[index]]
            plane = None
            for piece in get_parts(line.intersection(triangles[index])):
                if piece.geom_type != 'LineString':
                    continue
                if plane is None:
                    plane = np.linalg.solve([[x, y, 1] for x, y, _ in vertices],
                                            [z for _, _, z in vertices])
                points = [(round(x, 8), round(y, 8)) for x, y in piece.coords]
                for a, b in zip(points, points[1:]):
                    edge = tuple(sorted((a, b)))
                    if a == b or edge in seen:
                        continue
                    seen.add(edge)
                    start, end = ([x, y, round(float(plane[0] * x + plane[1] * y + plane[2]), 6)]
                                  for x, y in (a, b))
                    _join_segment(output, start, end, water_z)
    return output


def _join_segment(output, a, b, water_z):
    low_a, low_b = a[2] - water_z, b[2] - water_z
    if max(abs(low_a), abs(low_b)) <= .0001:
        return
    flat_a, flat_b = [*a[:2], water_z], [*b[:2], water_z]
    if low_a * low_b < 0:
        ratio = low_a / (low_a - low_b)
        split = [round(a[i] + (b[i] - a[i]) * ratio, 8) for i in range(2)] + [water_z]
        if abs(low_a) > .0001:
            output.append([a, flat_a, split])
        if abs(low_b) > .0001:
            output.append([b, flat_b, split])
        return
    if abs(low_a) > .0001:
        output.append([a, flat_a, flat_b])
    if abs(low_b) > .0001:
        output.append([a, flat_b, b] if abs(low_a) > .0001 else [flat_a, flat_b, b])

"""Keep vertically extruded building rings from sharing welded edges."""

from shapely import Polygon, get_parts, hausdorff_distance, union_all
from shapely.errors import GEOSException


COURTYARD_CLEARANCE_M = .001
SKETCHUP_WELD_M = .0000254
MAX_REMOVED_M2 = (4 * COURTYARD_CLEARANCE_M) ** 2


def separate_courtyards(polygon):
    """Try smaller bevels on acute contacts while keeping the original guardrails."""
    result=_separate(polygon,COURTYARD_CLEARANCE_M)
    if result[1]=='보류':
        for spacing in (.0005,.0003):
            result=_separate(polygon,spacing)
            if result[1]!='보류':
                break
    return result


def _separate(polygon, spacing):
    """Return the plan, clearance status and smallest repaired gap in metres."""
    if not polygon.interiors:
        return polygon, None, None
    shell = Polygon(polygon.exterior)
    holes = [Polygon(ring) for ring in polygon.interiors]
    adjusted = []
    gaps = []
    try:
        for hole in holes:
            others = union_all(adjusted)
            shell_touches = shell.boundary.distance(hole) <= SKETCHUP_WELD_M
            hole_touches = not others.is_empty and others.distance(hole) <= SKETCHUP_WELD_M
            if not shell_touches and not hole_touches:
                adjusted.append(hole)
                continue
            # A bevel avoids creating many miniature edges at one contact vertex.
            piece = hole.intersection(shell.buffer(-spacing, quad_segs=1)) if shell_touches else hole
            if hole_touches:
                piece = piece.difference(others.buffer(spacing, quad_segs=1))
            parts = list(get_parts(piece))
            if len(parts) != 1 or parts[0].is_empty or parts[0].geom_type != 'Polygon' or parts[0].interiors:
                return polygon, '보류', None
            part = parts[0]
            moved = hausdorff_distance(hole.exterior, part.exterior, densify=.25)
            distances = [part.distance(edge) for touched, edge in
                         ((shell_touches, shell.boundary), (hole_touches, others)) if touched]
            gap = min(distances)
            if moved > COURTYARD_CLEARANCE_M + 1e-8 or gap <= SKETCHUP_WELD_M or hole.area - part.area > min(MAX_REMOVED_M2,hole.area*.001):
                return polygon, '보류', None
            adjusted.append(part)
            gaps.append(gap)
        if gaps:
            result = Polygon(polygon.exterior, [hole.exterior for hole in adjusted])
            if result.is_valid and len(result.interiors) == len(polygon.interiors) and result.area >= polygon.area:
                return result, '분리', min(gaps)
            return polygon, '보류', None
    except GEOSException:
        return polygon, '보류', None
    return polygon, None, None

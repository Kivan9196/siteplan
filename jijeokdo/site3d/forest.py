"""Metric LOD for shared vegetation and existing building envelopes.

No imagery or network requests.  Templates indicate form, never a surveyed
crown or facade.  Neither the source solids nor the inventory are rewritten.
"""
from collections import Counter
import math

from shapely.geometry import Point, Polygon

from . import cost_plan

PLAN = '도시상세도.json'
NEAR = cost_plan.PROTECTED_DISTANCE
MIDDLE = 350.
# Number of samples around a crown, vertical rings, and trunk sides.
SAMPLES = {'near':(12,5,8), 'middle':(8,3,6), 'far':(8,1,4)}
# Local illustrative profiles, listed from crown base to tip, as
# (fraction of crown height, fraction of crown radius). All reach radius 1.
PROFILES = {
    'round': ((.12,.59),(.30,.91),(.50,1.),(.73,.91),(.91,.59)),
    'spread': ((.18,.50),(.38,.86),(.60,1.),(.79,.93),(.94,.55)),
    'oval': ((.10,.60),(.26,.92),(.47,1.),(.72,.79),(.90,.44)),
    'fan': ((.18,.35),(.40,.64),(.65,1.),(.82,.88),(.95,.49)),
    'spire': ((.055,.87),(.14,1.),(.40,.69),(.57,.55),(.80,.28)),
    'upright': ((.09,.70),(.22,1.),(.46,.91),(.70,.80),(.89,.42)),
}
# Apply a design preset only to an explicit species label, never infer a
# species from the locality, position, height, or a substring of a label.
PRESETS = {
    'spread': ('느티나무','양버즘나무','버즘나무','왕버즘나무','플라타너스','팽나무','회화나무','아까시나무'),
    'oval': ('칠엽수','가시칠엽수','이팝나무','목련','백목련','왕벚나무','벚나무','배롱나무','단풍나무'),
    'fan': ('은행나무',),
    'spire': ('전나무','구상나무','가문비나무','메타세쿼이아','메타세콰이어','메타세콰이아','메타세쿼이어','낙우송','삼나무'),
    'upright': ('측백나무','향나무','편백나무','편백','튤립나무','튜울립나무','백합나무','포플러','미루나무'),
}
SPECIES = {species:form for form, group in PRESETS.items() for species in group}
PALETTES = {
    'round': ('6D905C','5C8153','7D9B67'),
    'spread': ('4D7852','527F57','608A5B'),
    'oval': ('76995A','698F54','7C9E66'),
    'fan': ('89A467','799857','94AF65'),
    'spire': ('35665D','416E5B','395F51'),
    'upright': ('547C60','658960','588456'),
}
# Only visual differentiation. There are no unobserved floor or roof objects.
ENVELOPES = {'near': ('EEEAE4','FCFAF6'), 'middle':('E3E6E5','F3F6F6'),
             'far':('DCE4E9','EAF0F4')}


def enabled(data):
    return (data.get('cityDetail') or {}).get('enabled') is True


def _tier(distance):
    if distance is None:
        return 'unknown'
    return 'near' if distance <= NEAR else ('middle' if distance <= MIDDLE else 'far')


def _crown(form, tier, park):
    sides, count, stem = SAMPLES[tier]
    radius, low, high = (2.3,1.7,7.) if park else (1.7,2.5,6.9)
    profile = PROFILES[form]
    peak = next(r for r in profile if r[1] == 1.)
    rings = profile if count == 5 else ((profile[0],peak,profile[-1]) if count == 3 else (peak,))
    nodes = [[0.,0.,low]]
    faces = []
    for i,(z,width) in enumerate(rings):
        for j in range(sides):
            # Keep the four extrema of the widest ring exact. Offset
            # neighbouring rings to break up straight facets and seams.
            a = (j + (0. if width == 1. else (.23 if i%2 else -.17))) * math.tau / sides
            ripple = (.5 + .5 * math.sin(3*a + 1.7*i))
            fix = width == 1. and j%(sides//4) == 0
            r = radius * width * (1. if fix else 1. - .12*ripple)
            zz = z if fix else z + .032*(ripple-.5)
            nodes.append([round(r*math.cos(a),7), round(r*math.sin(a),7),
                          round(low+(high-low)*zz,7)])
    tip = len(nodes)
    nodes.append([0.,0.,high])
    for j in range(sides):
        a, b = 1+j, 1+(j+1)%sides
        faces.append([0,b,a])
        for _ in range(count-1):
            faces.extend([[a,b,b+sides], [a,b+sides,a+sides]])
            a, b = a+sides,b+sides
        faces.append([a,b,tip])
    return dict(nodes=nodes,faces=faces,trunk=[.16 if park else .12,low+.45,stem])


def _tree(index, pos, record, park, site, protection):
    xy = Point(pos[:2])
    distance = xy.distance(site) if site is not None else None
    margin = 2.6 if park else 2.
    if record and record.get('crownM'):
        margin = max(margin, record['crownM']*.5)
    reason = protection.reason(xy,margin)
    tier = 'near' if reason else _tier(distance)
    form = SPECIES.get(''.join(str((record or {}).get('species','')).split()), 'round')
    family = 'park' if park else 'street'
    measured = bool(record and record.get('crownM') and record.get('heightM'))
    return dict(key=f'{family}_{form}_{tier}',tier=tier,form=form,
                color=PALETTES[form][index%3],
                distanceM=round(distance,3) if distance is not None else None,
                provenance='measured' if measured else ('registered' if record else 'proposal'),
                protected=reason or '')


def _buildings(data, site, review):
    exclude = {str(v) for v in (data.get('cityDetail') or {}).get('specialIds',())}
    glb = data.get('glbBuildings') or {}
    matched = {row['index'] for row in glb.get('items',())} if glb.get('status') == 'applied' else set()
    for index, row in enumerate(data.get('buildings',())):
        loops = row.get('loops') or []
        if (site is None or row.get('target') or row.get('clipped') or not loops
                or str(row.get('id')) in exclude or index in matched):
            yield None
            continue
        if any(len(ring)<3 for ring in loops):
            yield None
            continue
        poly = Polygon(loops[0],loops[1:])
        if not poly.is_valid or poly.is_empty:
            yield None
            continue
        distance = poly.distance(site)
        tier = _tier(distance)
        wall,roof = ENVELOPES[tier]
        rings = []
        if review and tier != 'far':
            for i,ring in enumerate(loops):
                points = ring[:-1] if ring[-1] == ring[0] else ring
                if min(math.dist(p,q) for p,q in zip(points,points[1:]+points[:1])) >= .001:
                    rings.append(i)
        levels = ['top','base'] if tier == 'near' else ['top']
        yield dict(tier=tier, wall=wall, roof=roof, distanceM=round(distance,3),
                   rings=rings, levels=levels if rings else [])


def plan(data, protection=None):
    if not enabled(data):
        return None
    if protection is None:
        protection = cost_plan.Protection(data,cost_plan._site(data))
    selected = data.get('elements')
    def want(key):
        return selected is None or key in selected
    defs, trees = {}, {}
    street = data.get('streets') or {}
    records = street.get('registered_trees',[])
    counts = Counter()
    for family,positions in [('street_trees',(street.get('furniture') or {}).get('trees',[])),
                             ('park_trees',(data.get('detail') or {}).get('trees',[]))]:
        park = family == 'park_trees'
        entries = trees[family] = []
        if not want(family):
            continue
        for index,pos in enumerate(positions):
            record = records[index] if not park and index < len(records) else None
            entry = _tree(index,pos,record,park,protection.site,protection)
            key = entry['key']
            if key not in defs:
                defs[key] = _crown(entry['form'],entry['tier'],park)
            entries.append(entry)
            counts['trees_'+entry['tier']] += 1
            counts[entry['provenance']] += 1
    buildings = list(_buildings(data,protection.site,want('review')))
    counts['outlines'] = 0
    for item in buildings:
        counts['buildings_'+(item['tier'] if item else 'protected')] += 1
        if item:
            counts['outlines'] += len(item['levels']) * len(item['rings'])
    return dict(version=1, thresholdsM=[NEAR,MIDDLE], definitions=defs, trees=trees,
                buildings=buildings, counts=dict(counts))


def write_plan(data, folder):
    result = plan(data)
    if result is not None:
        from .auto_history import store
        store(folder, PLAN, result)
    return result

"""Named face sets bound to one exact Bambu project, in source triangle order."""
from collections import Counter

from .core.artifact import sha
from .recolor import _load, _geometry_digest, paint_code

SCHEMA = 'fdm.recolor.regions.v1'


def facet_slots(triangles, colors):
    codes = {paint_code(i): i for i in range(1, len(colors) + 1)}
    try:
        return [codes[triangle.getAttribute('paint_color')] for triangle in triangles]
    except KeyError as exc:
        raise ValueError('局部改色仅支持每个面均有已知整面涂装的工程，不能推断缺失或细分面色') from exc


def connected_faces(source, seed):
    """Select an edge-connected same-slot component. Touching at one vertex is insufficient."""
    _, _, triangles, _, faces, colors = _load(source)
    slots = facet_slots(triangles, colors)
    if type(seed) is not int or not 0 <= seed < len(faces):
        raise ValueError('Invalid seed face')
    # Use source vertex IDs, never rounded preview coordinates.
    edges = {}
    for index, (a, b, c) in enumerate(faces):
        if slots[index] != slots[seed]:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            edges.setdefault((min(u, v), max(u, v)), []).append(index)
    selected, pending = {seed}, [seed]
    while pending:
        a, b, c = faces[pending.pop()]
        for u, v in ((a, b), (b, c), (c, a)):
            for index in edges.pop((min(u, v), max(u, v)), ()):
                if index not in selected:
                    selected.add(index)
                    pending.append(index)
    return sorted(selected)


def resolve_regions(source, plan):
    if (not isinstance(plan, dict) or plan.get('schema') != SCHEMA
            or set(plan) != {'schema', 'source_sha256', 'regions'}
            or plan['source_sha256'] != sha(source)):
        raise ValueError('Region plan must match the exact source 3MF')
    regions = plan['regions']
    if not isinstance(regions, list) or not regions:
        raise ValueError('At least one named region is required')
    _, doc, triangles, _, _, colors = _load(source)
    original = facet_slots(triangles, colors)
    slots = original.copy()
    used, names, summary = set(), set(), []
    for region in regions:
        if not isinstance(region, dict) or set(region) != {'name', 'faces', 'slot'}:
            raise ValueError('Expected region name, faces and slot')
        name, faces, slot = region['name'], region['faces'], region['slot']
        if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 80
                or name.strip().casefold() in names):
            raise ValueError('Use distinct non-empty region names')
        names.add(name.strip().casefold())
        if type(slot) is not int or not 1 <= slot <= len(colors):
            raise ValueError('Invalid target filament slot')
        if not isinstance(faces, list) or not faces:
            raise ValueError('Empty region')
        for index in faces:
            if type(index) is not int or not 0 <= index < len(slots) or index in used:
                raise ValueError('Invalid or overlapping region face')
            used.add(index)
            slots[index] = slot
        changed = sum(original[i] != slot for i in faces)
        if not changed:
            raise ValueError('Region does not change any facet: ' + name)
        summary.append({'name': name.strip(), 'slot': slot, 'selected_faces': len(faces),
                        'changed_faces': changed, 'previous_slots': {
                            str(k): v for k, v in sorted(Counter(original[i] for i in faces).items())}})
    if len(used) == len(slots):
        raise ValueError('Local repaint requires a protected area')
    if len(set(slots)) < 2:
        raise ValueError('Local repaint must retain at least two filament slots')
    return slots, {'method': 'named-facet-overrides', 'regions': summary,
                   'selected_faces': len(used), 'protected_faces': len(slots) - len(used),
                   'changed_faces': sum(r['changed_faces'] for r in summary),
                   'geometry_sha256': _geometry_digest(doc), 'protected_faces_changed': 0,
                   'semantic_review_required': True}

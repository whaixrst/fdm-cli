"""Read back the circular sections of the solid and the binary mesh separately."""
import math
from collections import defaultdict


def solid_sections(path):
    import cadquery as cq
    solids = cq.importers.importStep(str(path)).solids().vals()
    if len(solids) != 1 or not solids[0].isValid():
        raise ValueError('Expected one valid STEP solid')
    rings = defaultdict(list)
    for edge in solids[0].Edges():
        if edge.geomType() == 'CIRCLE':
            center = edge.arcCenter()
            if math.hypot(center.x, center.y) > 1e-6:
                raise ValueError('Off-axis STEP ring')
            rings[round(center.z, 7)].append(edge.radius())
    if len(rings) != 4 or any(len(pair) != 2 for pair in rings.values()):
        raise ValueError('Unexpected reducer cross sections')
    return [(z, *sorted(pair)) for z, pair in sorted(rings.items())]


def mesh_sections(path):
    import numpy as np
    from .geometry import stl_triangles
    count = stl_triangles(path, path.stat().st_size)
    triangles = np.fromfile(path, dtype='<3f4,(3,3)<f4,<u2', offset=84)['f1']
    if len(triangles) != count:
        raise ValueError('Invalid binary mesh')
    vertices = triangles.reshape(-1, 3).astype(float)
    rings = defaultdict(list)
    for x, y, z in vertices:
        rings[z].append(math.hypot(x, y))
    # The taper may have extra tessellation levels. The straight sockets
    # have only the two end circles, with no intermediate axial samples.
    sections = [(z, min(r), max(r)) for z, r in sorted(rings.items())]
    if len(sections) < 4:
        raise ValueError('Missing STL socket sections')
    lower, upper = sections[1], sections[-2]
    for z, radii in rings.items():
        fraction = min(1, max(0, (z-lower[0])/(upper[0]-lower[0])))
        a, b = (lower[i] + fraction*(upper[i]-lower[i]) for i in (1, 2))
        if any(min(abs(r-a), abs(r-b)) > .001 for r in radii):
            raise ValueError('Unexpected STL taper or wall profile')
    return [sections[0], lower, upper, sections[-1]]


def dimensions(sections, tolerance):
    (z0, a, outer_a), (z1, a1, outer_a1), (z2, b1, outer_b1), (z3, b, outer_b) = sections
    walls = [outer-inner for _, inner, outer in sections]
    if (abs(z0) > tolerance or max(walls)-min(walls) > tolerance
            or max(abs(a-a1), abs(b-b1), abs(outer_a-outer_a1), abs(outer_b-outer_b1)) > tolerance):
        raise ValueError('Inconsistent socket or radial wall dimensions')
    return dict(bore_a=2*a, bore_b=2*b, depth_a=z1-z0, depth_b=z3-z2,
                transition=z2-z1, wall=walls[0], height=z3-z0, outer_a=2*outer_a, outer_b=2*outer_b)


def measure(folder, values):
    expected = dict(values, height=values['depth_a'] + values['transition'] + values['depth_b'],
                    outer_a=values['bore_a']+2*values['wall'], outer_b=values['bore_b']+2*values['wall'])
    report = dict(schema='fdm.cad.dimensions.v1', units='mm', expected=expected, measurements={})
    for ext, read, limit in [('step', solid_sections, 1e-5), ('stl', mesh_sections, .001)]:
        actual = dimensions(read(folder / ('model.'+ext)), limit)
        errors = {k: abs(actual[k]-v) for k, v in expected.items()}
        for key, error in errors.items():
            if not error <= limit:
                raise ValueError(f'{ext} {key} dimension mismatch: {actual[key]} vs {expected[key]} mm')
        report['measurements'][ext] = dict(measured=actual, max_error=max(errors.values()), limit=limit)
    return report

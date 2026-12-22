"""Six axis-aligned placements per independent part. This is a geometric estimate."""
import math

from .assembly import libraries, number, solid
from ..core import common as C
from ..core.artifact import safe, sha


def validate_profiles(printer, filament):
    if (not isinstance(printer, dict) or not isinstance(filament, dict)
            or type(printer.get('profile_verified')) is not bool or type(filament.get('profile_verified')) is not bool
            or not isinstance(printer.get('bed_mm'), list) or len(printer['bed_mm']) != 3
            or any(not isinstance(filament.get(k), str) or not filament[k].strip() for k in ('material', 'currency'))):
        raise ValueError('Invalid assembly printer or filament profile')
    for x in printer['bed_mm']:
        number(x, 1, 5000)
    number(printer.get('overhang_deg'), 1, 89)
    number(printer.get('nozzle_mm'), .05, 5)
    for k in ('model_fraction', 'support_fraction'):
        number(printer.get(k), .001, 1)
    number(filament.get('density_g_cm3'), .01, 30)
    number(filament.get('price_per_kg'), 0, 1e7)


def rank(mesh, printer, filament):
    _, np, tm = libraries()
    faces = mesh.triangles
    weights = mesh.area_faces
    normals = mesh.face_normals
    bed = printer['bed_mm']
    threshold = math.cos(math.radians(printer['overhang_deg']))
    density = filament['density_g_cm3']/1000
    model_g = float(mesh.volume)*density*printer['model_fraction']
    rows = []
    for label in ('+Z', '-Z', '+X', '-X', '+Y', '-Y'):
        up = np.eye(3)['XYZ'.index(label[1])] * (1 if label[0] == '+' else -1)
        rotation = tm.geometry.align_vectors(up, [0, 0, 1])
        bounds = mesh.vertices @ rotation[:3, :3].T
        extent = np.ptp(bounds, axis=0)
        if (extent[:2] > bed[:2]).any() and (extent[:2][::-1] <= bed[:2]).all():
            rotation = tm.transformations.rotation_matrix(math.pi/2, [0, 0, 1]) @ rotation
            bounds = mesh.vertices @ rotation[:3, :3].T
            extent = np.ptp(bounds, axis=0)
        rotation[:3, 3] = -bounds.min(0)
        height = faces @ up - bounds[:, 2].min()
        down = -normals @ up
        contact = height.max(axis=1) <= .0001
        support = (down > threshold) & ~contact
        projected = weights[support]*down[support]
        proxy = float(projected @ height[support].mean(axis=1))
        support_g = proxy*density*printer['support_fraction']
        contact_area = float(weights[contact].sum())
        fits = bool((extent <= np.array(bed)+1e-5).all())
        rows.append(dict(up=label, transform=rotation.tolist(), size_mm=extent.round(4).tolist(),
                         fits=fits, contact_mm2=contact_area, projected_support_mm2=float(projected.sum()),
                         support_proxy_mm3=proxy, model_g=model_g, support_g=support_g, purge_g=None,
                         time_s=None, material_cost=(model_g+support_g)*filament['price_per_kg']/1000,
                         eligible=fits and contact_area >= printer['nozzle_mm']**2))
    choices = [r for r in rows if r['eligible']]
    if not choices:
        raise ValueError('六个方向均超出平台或缺少足够的平面接触，请调整尺寸或拆件方案')
    return rows, min(choices, key=lambda r: (r['support_proxy_mm3'], -r['contact_mm2'], r['size_mm'][2]))


def orient(source, output, printer, filament):
    _, _, tm = libraries()
    validate_profiles(printer, filament)
    result = []
    for part in C.load(source / 'assembly.json')['parts']:
        path = safe(source, part['file'])
        if sha(path) != part['sha256']:
            raise ValueError('Assembly part changed')
        mesh = tm.load_mesh(path, file_type='stl')
        rows, best = rank(mesh, printer, filament)
        mesh.apply_transform(best['transform'])
        target = safe(output, path.name)
        mesh.export(target)
        saved = tm.load_mesh(target, file_type='stl')
        solid(saved)
        if not math.isclose(saved.volume, part['volume_mm3'], rel_tol=1e-5):
            raise ValueError('Placement changed volume')
        result.append(dict(name=part['name'], file=path.name, sha256=sha(target), source_sha256=sha(path),
                           orientations=rows, selected=best['up'], material_cost=best['material_cost']))
    C.dump(output / 'print-plan.json', dict(
        schema='fdm.print-plan.v1', parts=result, printer=printer, filament=filament,
        estimate_only=True, currency=filament['currency'], material_cost=sum(r['material_cost'] for r in result),
        baseline_material_cost=sum(r['orientations'][0]['material_cost'] for r in result),
        physical_print_verified=False))

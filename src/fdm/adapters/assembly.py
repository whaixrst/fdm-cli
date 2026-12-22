"""A separate design archive. It never generates production slicing evidence."""
from .base import EngineAdapter
from ..core import common as C
from ..core.artifact import resolve_input, safe, sha
from ..core.templates import template_json
from ..parts.assembly import assemble
from ..parts.orientation import orient


class AssemblyAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        stages = template_json('workspace', 'workflows/pipelines/assembly.v3.json')['stages']
        if options not in (stages['split'], stages['orient']):
            raise ValueError('Assembly requires standard split and orientation contracts')

    def execute(self, context):
        self.validate_stage(context.options)
        run = context.run
        design = C.load(run / 'design.snapshot.json')['assembly']
        output = run / context.stage
        if context.stage == 'split':
            source = safe(run, 'inputs/source.glb')
            if sha(source) != design['plan']['source_sha256']:
                raise ValueError('Assembly source changed')
            assemble(source, output, design['plan'])
        else:
            path, _ = resolve_input(run, context.manifest, context.options['inputs'], 'assembly-manifest')
            orient(path.parent, output, design['printer'], design['filament'])


def verify_assembly(run):
    from ..parts.assembly import libraries, verify_fit, validate
    from ..parts.orientation import rank
    _, np, tm = libraries()
    design = C.load(run/'design.snapshot.json')['assembly']
    plan = design['plan']
    assembly = C.load(run/'split/assembly.json')
    printed = C.load(run/'orient/print-plan.json')
    validate(plan, 1 if plan['mode'] == 'plane' else len(assembly['parts']))
    if (assembly['plan'] != plan or assembly['source_sha256'] != plan['source_sha256']
            or printed['printer'] != design['printer'] or printed['filament'] != design['filament']
            or printed['physical_print_verified'] is not False or printed['estimate_only'] is not True):
        raise ValueError('Assembly settings changed')
    meshes = []
    for i, (name, part, placement) in enumerate(zip(plan['names'], assembly['parts'], printed['parts'], strict=True)):
        file = f'part-{i+1:02}.stl'
        path, output = safe(run/'split', file), safe(run/'orient', file)
        if (part['file'] != file or placement['file'] != file or part['name'] != name or placement['name'] != name
                or part['sha256'] != sha(path) or part['sha256'] != placement['source_sha256']
                or sha(output) != placement['sha256']):
            raise ValueError('Assembly part mismatch')
        mesh = tm.load_mesh(path)
        meshes.append(mesh)
        _, best = rank(mesh, design['printer'], design['filament'])
        actual = tm.load_mesh(output, process=False)
        expected = mesh.copy().apply_transform(best['transform'])
        if (placement['selected'] != best['up'] or not np.isclose(best['material_cost'], placement['material_cost'])
                or not np.allclose(actual.triangles, expected.triangles, atol=1e-5, rtol=1e-6)):
            raise ValueError('Print placement mismatch')
    fit = verify_fit(meshes, plan)
    if fit != assembly['fit']:
        raise ValueError('Assembly clearance mismatch')
    return fit

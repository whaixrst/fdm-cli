"""Only packaged geometry code executes. Project files contain data, never callbacks."""
from pathlib import Path
from shutil import copyfile

from ..base import EngineAdapter
from ...core import common as C
from ...core.artifact import sha
from ...core.cad import SCHEMA, validate
from ...core.templates import template_json
from . import rebuild


class CADAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        stages = template_json('workspace', 'workflows/pipelines/reducer.v3.json')['stages']
        if options not in (stages['cad'], stages['measure']):
            raise ValueError('Expected standard CAD build or measurement contract')

    def execute(self, context):
        from ...validators.dimensions import measure
        self.validate_stage(context.options)
        spec = C.load(context.run / 'design.snapshot.json').get('cad', {})
        if spec.get('schema') != SCHEMA or spec.get('units') != 'mm':
            raise ValueError('Expected a frozen reducer specification in mm')
        values = validate(spec.get('parameters'))
        output = context.run / context.stage
        source = context.run / 'cad'
        try:
            import cadquery as cq
        except ImportError as exc:
            raise ValueError('Install fdm-workbench[cad] for STEP generation and measurement') from exc
        if context.options['operation'] == 'build':
            C.dump(output / 'parameters.json', dict(spec, cadquery_version=cq.__version__))
            copyfile(Path(rebuild.__file__), output / 'rebuild.py')
            rebuild.build(values, output)
        else:
            report = measure(source, values)
            report['design_sha256'] = context.manifest['design_sha256']
            report['sources'] = {name: sha(source / name) for name in
                                 ('model.step', 'model.stl', 'parameters.json', 'rebuild.py', 'preview.glb')}
            C.dump(output / 'dimensions.json', report)


def verify_dimensions(run, manifest):
    """Re-evaluate both files even if the report has an updated manifest hash."""
    from ...validators.dimensions import measure
    spec = C.load(run / 'design.snapshot.json')['cad']
    source = run / 'cad'
    params = C.load(source / 'parameters.json')
    if not isinstance(params.pop('cadquery_version', None), str) or params != spec:
        raise ValueError('Reducer source parameters differ from approved design')
    report = C.load(run / 'measure/dimensions.json')
    try:
        actual = measure(source, validate(spec['parameters']))
    except ImportError as exc:
        raise ValueError('Install fdm-workbench[cad] to recheck CAD dimensions') from exc
    if (report.get('design_sha256') != manifest['design_sha256']
            or report.get('sources') != {item['path']: sha(source / item['path'])
                                         for item in manifest['stages']['cad']['typed_artifacts']}
            or any(report.get(k) != v for k, v in actual.items())):
        raise ValueError('CAD measurement evidence differs from the exported models')
    return actual

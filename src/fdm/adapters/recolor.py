"""Recolor adapter and independent release-time evidence verification."""
from collections import Counter

from .base import EngineAdapter
from ..core import common as C
from ..core.artifact import safe, sha
from ..recolor import run_recolor, verify_paint, project_views
from ..slicing.audit import audit_3mf
from ..slicing.recolor import material_evidence
from ..regions import SCHEMA as REGIONS, resolve_regions


def _inputs(run, manifest, config):
    result = {}
    for binding in config['inputs']:
        stage, role = binding['from_stage'], binding['role']
        record = manifest['stages'][stage]
        if record['status'] not in ('done', 'approved'):
            raise ValueError('Recolor dependency incomplete: ' + stage)
        entries = [x for x in record.get('typed_artifacts', []) if x['role'] == role]
        if len(entries) != 1:
            raise ValueError('Missing/duplicate recolor input: ' + role)
        entry = entries[0]
        path = safe(run / stage, entry['path'])
        if sha(path) != entry['sha256']:
            raise ValueError('Recolor input changed: ' + role)
        result[role] = path
    return result


def _check_refs(run, manifest, plan):
    if isinstance(plan, dict) and plan.get('schema') == REGIONS:
        return  # Region plans bind source bytes directly and cannot contain view inputs.
    frozen = {x['path']: x['sha256'] for x in manifest.get('inputs', [])}
    if not isinstance(plan, dict) or not isinstance(plan.get('views'), list):
        raise ValueError('Invalid recolor views plan')
    for view in plan['views']:
        name = view['image']
        path = safe(run / 'inputs', name)
        if frozen.get(path.relative_to(run).as_posix()) != sha(path):
            raise ValueError('Reference is not a frozen Run input: ' + name)


def verify_color_result(run, manifest, source, plan_file, project, color):
    """Rebuild all expected slots independently of the output and its report."""
    plan = C.load(plan_file)
    _check_refs(run, manifest, plan)
    actual = verify_paint(source, project)
    report = C.load(color)
    if plan['schema'] == REGIONS:
        slots, coverage = resolve_regions(source, plan)
    else:
        slots, coverage = project_views(source, plan, run / 'inputs')
    if slots != actual:
        raise ValueError('Project facet paint differs from approved plan')
    if (report.get('schema') != 'fdm.recolor.report.v1'
            or report.get('source_sha256') != sha(source)
            or report.get('plan_sha256') != sha(plan_file)
            or report.get('project_sha256') != sha(project)
            or report.get('face_count') != len(actual)
            or report.get('slot_face_counts') != {str(k): v for k, v in Counter(actual).items()}
            or any(report.get(k) != v for k, v in coverage.items())):
        raise ValueError('Recolor report provenance mismatch')


def _audit(run, manifest, config):
    sliced_stage = next(x['from_stage'] for x in config['inputs'] if x['role'] == 'sliced-project')
    sliced_record = manifest['stages'][sliced_stage]
    if sliced_record['status'] != 'done' or sliced_record.get('manual_override'):
        raise ValueError('Recolor requires an independently executed Bambu slice')
    sources = _inputs(run, manifest, config)
    source = sources['source-project']
    plan_file = sources['color-plan']
    project = sources['bambu-project']
    color = sources['color-report']
    verify_color_result(run, manifest, source, plan_file, project, color)
    audit = audit_3mf(sources['sliced-project'], sha(color),
                      max_tool=config.get('max_tool', 7),
                      min_layer_count=config.get('min_layer_count', 2))
    # Existing audit hash field retains its schema name; explicitly identify the
    # alternative evidence type rather than pretending this is a parts manifest.
    audit['material_evidence_kind'] = 'recolor-report'
    audit['material_mapping_verified_from_toolpath'] = False
    audit['painted_project_sha256'] = sha(project)
    if not audit['basic_toolpath_ok']:
        raise ValueError('Recolored project failed minimum toolpath checks')
    if 'material_policy' in config:
        audit['materials'] = material_evidence(
            project, sources['sliced-project'], audit)
    return audit


class RecolorAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        contracts = {
            'paint': ({'source-project', 'color-plan'},
                      {'bambu-project': 'model.3mf', 'color-report': 'color-report.json'}),
            'audit': ({'source-project', 'color-plan', 'bambu-project', 'color-report',
                       'sliced-project'}, {'slice-report': 'slice-validation.json'}),
        }
        op = options.get('operation')
        if op not in contracts:
            raise ValueError('Unknown recolor operation')
        if 'material_policy' in options and (op != 'audit' or options['material_policy'] != 'bambu-object-slots-v1'):
            raise ValueError('Unsupported recolor material policy')
        required, outputs = contracts[op]
        inputs = [x.get('role') for x in options.get('inputs', [])]
        declared = {x.get('role'): x.get('path') for x in options.get('outputs', [])}
        if len(inputs) != len(required) or set(inputs) != required or declared != outputs:
            raise ValueError('Invalid recolor artifact contract')

    def execute(self, context):
        self.validate_stage(context.options)
        out = context.run / context.stage
        if context.options['operation'] == 'paint':
            sources = _inputs(context.run, context.manifest, context.options)
            _check_refs(context.run, context.manifest, C.load(sources['color-plan']))
            run_recolor(sources['source-project'], sources['color-plan'],
                        context.run / 'inputs', out)
        else:
            C.dump(out / 'slice-validation.json',
                   _audit(context.run, context.manifest, context.options))


def verify_recolor_evidence(run, manifest, pipeline):
    if pipeline.get('route') != 'recolor':
        return {}
    paints = [(s, c) for s, c in pipeline['stages'].items()
              if c.get('kind') == 'recolor' and c.get('operation') == 'paint']
    audits = [(s, c) for s, c in pipeline['stages'].items()
              if c.get('kind') == 'recolor' and c.get('operation') == 'audit']
    if len(paints) != 1 or len(audits) != 1:
        raise ValueError('Recolor requires independent paint and audit stages')
    for stage, config in paints + audits:
        record = manifest['stages'][stage]
        if record['status'] != 'done' or record.get('manual_override'):
            raise ValueError('Recolor stage must execute independently: ' + stage)
    stage, config = audits[0]
    # Prevent auditing a different project or stale color evidence.
    paint_stage, paint_config = paints[0]
    bindings = {x['role']: x['from_stage'] for x in config['inputs']}
    if bindings['bambu-project'] != paint_stage or bindings['color-report'] != paint_stage:
        raise ValueError('Audit must bind to the actual paint stage')
    paint_bindings = {x['role']: x['from_stage'] for x in paint_config['inputs']}
    if any(bindings[role] != parent for role, parent in paint_bindings.items()):
        raise ValueError('Audit must use the original source and color plan')
    slice_config = pipeline['stages'][bindings['sliced-project']]
    if (slice_config.get('kind') != 'bambu' or slice_config.get('inputs') != [
            {'role': 'bambu-project', 'from_stage': paint_stage}]):
        raise ValueError('Slicing must consume the painted project')
    expected = _audit(run, manifest, config)
    if C.load(safe(run / stage, 'slice-validation.json')) != expected:
        raise ValueError('Stale or substituted recolor slice evidence')
    return {'paint_stage': paint_stage, 'audit_stage': stage,
            'painted_project_sha256': expected['painted_project_sha256'],
            'sliced_sha256': expected['sliced_sha256']}

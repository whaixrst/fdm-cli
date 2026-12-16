"""Fail-closed evidence binding for saved sliced 3MF audits.

A stage-level JSON equality gate is not sufficient: the published report
must be recalculated from *this Run's current* sliced 3MF, current upstream
parts and the immutable audit policy on every validate/release.
"""
from ..core import common as C
from ..core.artifact import safe, sha
from ..parts.contracts import verify_manifest
from .audit import audit_3mf


def verify_slice_evidence(run, manifest, pipeline):
    checks = {}
    for stage, config in pipeline['stages'].items():
        if config['kind'] != 'slice-audit':
            continue
        record = manifest['stages'][stage]
        # A manually substituted report is not an independent audit.
        if record['status'] != 'done' or record.get('manual_override'):
            raise ValueError(stage + ': independently executed slice audit required')
        input_files = {}
        for binding in config.get('inputs', []):
            upstream = binding['from_stage']
            role = binding['role']
            prior = manifest['stages'][upstream]
            if prior['status'] not in ('done', 'approved'):
                raise ValueError(stage + ': upstream stage incomplete: ' + upstream)
            items = [item for item in prior.get('typed_artifacts', []) if item['role'] == role]
            if len(items) != 1:
                raise ValueError(stage + ': missing or duplicated input: ' + role)
            item = items[0]
            path = safe(run / upstream, item['path'])
            if not path.is_file() or sha(path) != item['sha256']:
                raise ValueError(stage + ': current input changed: ' + role)
            input_files[role] = path
        if set(input_files) != {'sliced-project', 'parts-manifest'}:
            raise ValueError(stage + ': unsupported audit input contract')
        parts = input_files['parts-manifest']
        verify_manifest(parts, require_mapped=True)
        expected = audit_3mf(
            input_files['sliced-project'], sha(parts),
            max_tool=config.get('max_tool', 15),
            min_layer_count=config.get('min_layer_count', 2),
        )
        expected['material_mapping_verified_from_toolpath'] = False
        report_files = [item for item in record.get('typed_artifacts', []) if item['role'] == 'slice-report']
        if len(report_files) != 1:
            raise ValueError(stage + ': independent audit report missing')
        actual = C.load(safe(run / stage, report_files[0]['path']))
        if actual != expected:
            raise ValueError(stage + ': stale or substituted audit: sliced 3MF, parts, or audit policy mismatch')
        if not expected['basic_toolpath_ok']:
            raise ValueError(stage + ': current toolpath fails independent audit')
        checks[stage] = {'sliced_sha256': expected['sliced_sha256'],
                         'parts_manifest_sha256': expected['parts_manifest_sha256'],
                         'policy': expected['audit_policy'],
                         'gcode_files': len(expected['gcode_files'])}
    return checks

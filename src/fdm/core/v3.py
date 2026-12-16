"""Pipeline v3: dependency graph, typed artifact contracts and declarative quality gates.

This module intentionally does not implement geometry repair. A passing structural
gate is NOT proof of printability; the final human review remains mandatory.
"""
import json
from pathlib import Path, PurePosixPath

from . import common as C
from .artifact import checked_artifacts, safe, sha
from ..adapters.base import ADAPTER_KINDS, timeout_seconds
from ..validators.structure import check_file, check_stage


def is_v3(pipe):
    return pipe.get('schema') == 'fdm.pipeline.v3'


def stage_order(pipe):
    if not is_v3(pipe):
        return list(C.STAGES)
    stages = pipe['stages']
    visited, active, result = set(), set(), []

    def visit(s):
        if s in active:
            raise ValueError('Cycle in pipeline at: ' + s)
        if s in visited:
            return
        active.add(s)
        for dependency in stages[s]['depends_on']:
            if dependency not in stages:
                raise ValueError(s + ': unknown dependency ' + dependency)
            visit(dependency)
        active.remove(s)
        visited.add(s)
        result.append(s)

    for name in stages:
        visit(name)
    return result


def stage_name(pipe, name):
    if name in pipe['stages']:
        return name
    matches = [s for s in pipe['stages'] if s.split('_', 1)[-1] == name]
    if len(matches) == 1:
        return matches[0]
    raise ValueError('Unknown stage: ' + str(name))


def _relative(path):
    if not isinstance(path, str) or not path:
        raise ValueError('Artifact path must be a nonempty string')
    p = PurePosixPath(path)
    if (p.is_absolute() or '\\' in path or ':' in path or
            any(v in ('', '.', '..') for v in p.parts) or p.as_posix() != path):
        raise ValueError('Unsafe artifact path: ' + path)
    return path


def validate_pipeline(d, route):
    if (not isinstance(d, dict) or d.get('schema') != 'fdm.pipeline.v3'
            or d.get('route') != route or not isinstance(d.get('stages'), dict)
            or not d['stages']):
        raise ValueError('Invalid v3 Pipeline schema/route/stages')
    stages = d['stages']
    if 'review' not in stages or stages['review'].get('kind') != 'manual':
        raise ValueError('v3 requires a manual review stage')
    for s, c in stages.items():
        C.slug(s)
        if not isinstance(c, dict) or c.get('kind') not in ADAPTER_KINDS:
            raise ValueError(s + ': invalid adapter kind')
        depends = c.get('depends_on')
        if (not isinstance(depends, list) or len(set(map(str, depends))) != len(depends)
                or any(not isinstance(x, str) or x == s for x in depends)):
            raise ValueError(s + ': depends_on must be unique stage IDs')
        for key in {'command': ('argv',), 'comfy': ('workflow',), 'blender': ('input',),
                    'bambu': ('input',)}.get(c['kind'], ()):
            if key not in c and not (c['kind'] == 'comfy' and 'workflow_ref' in c):
                raise ValueError(s + ': missing adapter option ' + key)
        if 'timeout' in c:
            timeout_seconds(c)
        if c['kind'] == 'skip':
            if not isinstance(c.get('reason'), str) or not c['reason'].strip():
                raise ValueError(s + ': skip requires reason')
        outputs = c.get('outputs', [])
        if not isinstance(outputs, list) or (not outputs and c['kind'] != 'skip'):
            raise ValueError(s + ': non-skipped stages require outputs')
        seen_roles, seen_paths = set(), set()
        for output in outputs:
            if not isinstance(output, dict) or set(output) != {'path', 'role', 'format', 'units'}:
                raise ValueError(s + ': output needs path, role, format, units')
            _relative(output['path'])
            C.slug(output['role'])
            if (not isinstance(output['format'], str) or
                    output['format'] != Path(output['path']).suffix.lstrip('.').lower()):
                raise ValueError(s + ': output format and extension disagree')
            if output['units'] not in ('mm', 'unitless'):
                raise ValueError(s + ': units must be mm or unitless')
            if output['role'] in seen_roles or output['path'].casefold() in seen_paths:
                raise ValueError(s + ': duplicate output role/path')
            seen_roles.add(output['role'])
            seen_paths.add(output['path'].casefold())
        inputs = c.get('inputs', [])
        if not isinstance(inputs, list):
            raise ValueError(s + ': inputs must be an array')
        for item in inputs:
            if (not isinstance(item, dict) or set(item) != {'from_stage', 'role'}
                    or not isinstance(item['from_stage'], str) or not isinstance(item['role'], str)):
                raise ValueError(s + ': invalid input artifact reference')
        gates = c.get('quality_gates', [])
        if not isinstance(gates, list):
            raise ValueError(s + ': quality_gates must be an array')
        for gate in gates:
            if not isinstance(gate, dict) or gate.get('kind') not in ('min_bytes', 'json_equals', 'structure'):
                raise ValueError(s + ': unsupported quality gate')
            if gate.get('role') not in seen_roles:
                raise ValueError(s + ': quality gate needs a declared output role')
            if gate['kind'] == 'min_bytes' and (type(gate.get('minimum')) is not int or gate['minimum'] < 0):
                raise ValueError(s + ': invalid min_bytes threshold')
            if gate['kind'] == 'json_equals' and (not isinstance(gate.get('field'), str)
                                                  or not gate['field'] or 'value' not in gate):
                raise ValueError(s + ': invalid json_equals gate')
            if gate['kind'] == 'structure' and any(type(gate.get(k, False)) is not bool for k in ('package', 'sliced')):
                raise ValueError(s + ': invalid structure gate')
    order = stage_order(d)
    for s, c in stages.items():
        ancestors = set()

        def collect(n):
            for parent in stages[n]['depends_on']:
                if parent not in ancestors:
                    ancestors.add(parent)
                    collect(parent)

        collect(s)
        for item in c.get('inputs', []):
            parent = item['from_stage']
            if parent not in ancestors:
                raise ValueError(s + ': input source must be an ancestor stage')
            if item['role'] not in {x['role'] for x in stages[parent].get('outputs', [])}:
                raise ValueError(s + ': unknown input role from ' + parent)
    if order[-1] != 'review':
        raise ValueError('review must be the last stage')
    all_ancestors = set()

    def visit_review(s):
        for dep in stages[s]['depends_on']:
            if dep not in all_ancestors:
                all_ancestors.add(dep)
                visit_review(dep)

    visit_review('review')
    if set(stages) - {'review'} - all_ancestors:
        raise ValueError('Every stage must lead to final review')
    return d


def require_dependencies(r, m, pipe, s):
    if not is_v3(pipe):
        from .artifact import require_previous
        return require_previous(r, m, s)
    c = pipe['stages'][s]
    for dep in c['depends_on']:
        record = m['stages'][dep]
        if record['status'] == 'skipped':
            continue
        if record['status'] not in ('done', 'approved'):
            raise ValueError('Dependency incomplete: ' + dep)
        checked_artifacts(r, dep, record['artifacts'])
        verify_saved_outputs(r, dep, pipe['stages'][dep], record)
    for item in c.get('inputs', []):
        dep = item['from_stage']
        record = m['stages'][dep]
        if record['status'] == 'skipped':
            raise ValueError(s + ': required input stage skipped: ' + dep)
        if not any(x['role'] == item['role'] for x in record.get('typed_artifacts', [])):
            raise ValueError(s + ': required input role missing: ' + item['role'])


def check_outputs(r, s, c):
    if c['kind'] == 'skip':
        return []
    check_stage(r, s)
    result = []
    for spec in c['outputs']:
        path = safe(r / s, spec['path'])
        if not path.is_file():
            raise ValueError(s + ': required output missing: ' + spec['path'])
        data = check_file(path)
        if not data['ok']:
            raise ValueError(s + ': invalid output ' + spec['path'] + ': ' + data['detail'])
        result.append({**spec, 'sha256': sha(path), 'bytes': path.stat().st_size})
    by_role = {entry['role']: entry for entry in result}
    for gate in c.get('quality_gates', []):
        entry = by_role[gate['role']]
        path = safe(r / s, entry['path'])
        if gate['kind'] == 'min_bytes':
            if entry['bytes'] < gate['minimum']:
                raise ValueError(s + ': min_bytes gate failed: ' + gate['role'])
        elif gate['kind'] == 'structure':
            report = check_file(path, package=gate.get('package', False), sliced=gate.get('sliced', False))
            if not report['ok']:
                raise ValueError(s + ': structure gate failed: ' + report['detail'])
        elif gate['kind'] == 'json_equals':
            if entry['format'] != 'json':
                raise ValueError(s + ': json_equals gate requires JSON')
            value = json.loads(path.read_text(encoding='utf-8'))
            for part in gate['field'].split('.'):
                if not isinstance(value, dict) or part not in value:
                    raise ValueError(s + ': missing quality evidence field: ' + gate['field'])
                value = value[part]
            if type(value) is not type(gate['value']) or value != gate['value']:
                raise ValueError(s + ': quality evidence gate failed: ' + gate['field'])
    return result


def verify_saved_outputs(r, s, c, rec):
    expected = check_outputs(r, s, c)
    if rec.get('typed_artifacts') != expected:
        raise ValueError(s + ': typed artifact contract changed or missing')
    return expected

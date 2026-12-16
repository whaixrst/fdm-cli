"""Extensible quality-gate interface for trusted, deterministic stage evidence.

A passed gate verifies only its declared predicate. These are not substitutes
for geometric analysis, slicing inspection, or human approval.
"""
import json
from abc import ABC, abstractmethod

from .structure import check_file
from ..parts.contracts import verify_manifest


class QualityGate(ABC):
    @abstractmethod
    def validate(self, config):
        """Validate a gate's configuration before creating a Run."""

    @abstractmethod
    def evaluate(self, config, path, artifact):
        """Raise ValueError if the recorded artifact does not pass the gate."""


class MinBytesGate(QualityGate):
    def validate(self, config):
        if type(config.get('minimum')) is not int or config['minimum'] < 0:
            raise ValueError('Invalid min_bytes threshold')

    def evaluate(self, config, path, artifact):
        if artifact['bytes'] < config['minimum']:
            raise ValueError('min_bytes quality gate failed: ' + artifact['role'])


class StructureGate(QualityGate):
    def validate(self, config):
        if any(type(config.get(key, False)) is not bool for key in ('package', 'sliced')):
            raise ValueError('Invalid structure quality gate')

    def evaluate(self, config, path, artifact):
        result = check_file(path, package=config.get('package', False),
                            sliced=config.get('sliced', False))
        if not result['ok']:
            raise ValueError('structure quality gate failed: ' + result['detail'])


class JsonEqualsGate(QualityGate):
    def validate(self, config):
        if (not isinstance(config.get('field'), str) or not config['field']
                or any(not part for part in config['field'].split('.'))
                or 'value' not in config):
            raise ValueError('Invalid json_equals quality gate')

    def evaluate(self, config, path, artifact):
        if artifact['format'] != 'json':
            raise ValueError('json_equals requires a JSON artifact')
        value = json.loads(path.read_text(encoding='utf-8'))
        for part in config['field'].split('.'):
            if not isinstance(value, dict) or part not in value:
                raise ValueError('Missing evidence field: ' + config['field'])
            value = value[part]
        if type(value) is not type(config['value']) or value != config['value']:
            raise ValueError('Quality evidence mismatch: ' + config['field'])


class PartsManifestGate(QualityGate):
    def validate(self, config):
        if type(config.get('require_mapped', True)) is not bool:
            raise ValueError('Invalid parts gate require_mapped')

    def evaluate(self, config, path, artifact):
        if artifact['format'] != 'json':
            raise ValueError('parts_manifest gate requires JSON')
        verify_manifest(path, require_mapped=config.get('require_mapped', True))


GATES = {
    'min_bytes': MinBytesGate(),
    'structure': StructureGate(),
    'json_equals': JsonEqualsGate(),
    'parts_manifest': PartsManifestGate(),
}


def validate_gate(config, roles):
    if not isinstance(config, dict) or config.get('kind') not in GATES:
        raise ValueError('unsupported quality gate')
    if config.get('role') not in roles:
        raise ValueError('quality gate needs a declared output role')
    GATES[config['kind']].validate(config)


def evaluate_gate(config, path, artifact):
    GATES[config['kind']].evaluate(config, path, artifact)
    return {'kind': config['kind'], 'role': config['role'], 'passed': True}

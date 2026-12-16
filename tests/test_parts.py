"""P1 independent-parts and material allocation regression tests."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from fdm.parts.contracts import stage_config, verify_manifest
from fdm.dfam.contracts import file_sha
from fdm.validators.quality import validate_gate, evaluate_gate
from fdm.core.common import load
from fdm.core.v3 import validate_pipeline


def glb():
    value = json.dumps({'asset': {'version': '2.0'},
                        'meshes': [{'primitives': []}],
                        'extras': {'testing': 'x' * 220}}).encode()
    value += b' ' * (-len(value) % 4)
    return struct.pack('<4sII', b'glTF', 2, len(value) + 20) + (
        struct.pack('<I4s', len(value), b'JSON') + value)


class PartsContract(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        (self.root / 'parts').mkdir()
        self.part = self.root / 'parts/part-001.glb'
        self.part.write_bytes(glb())
        self.manifest = self.root / 'parts.json'
        self.material_map = {'Test_Color': 'pla-red'}
        self.filaments = {'pla-red': {'material': 'PLA', 'color_hex': '#C45A4B'}}
        self.write_manifest()

    def tearDown(self):
        self.t.cleanup()

    def write_manifest(self, **overrides):
        data = {
            'schema': 'fdm.parts.v1', 'source_sha256': 'a' * 64,
            'parts': [{
                'id': 'part-001', 'object': 'Sheet',
                'path': 'parts/part-001.glb', 'sha256': file_sha(self.part),
                'bytes': self.part.stat().st_size,
                'materials': [{'name': 'Test_Color', 'filament_id': 'pla-red'}],
                'assembly': {'status': 'requires_review', 'connectors': 'not_generated'}
            }],
            'material_map': self.material_map, 'filaments': self.filaments,
            'all_materials_mapped': True,
        }
        data.update(overrides)
        self.manifest.write_text(json.dumps(data), encoding='utf-8')

    def test_gate_checks_real_part_bytes_and_mapping(self):
        validated = verify_manifest(self.manifest)
        self.assertEqual(len(validated['parts']), 1)
        gate = {'kind': 'parts_manifest', 'role': 'parts-manifest', 'require_mapped': True}
        validate_gate(gate, {'parts-manifest'})
        evaluate_gate(gate, self.manifest, {'format': 'json', 'role': 'parts-manifest'})
        self.part.write_bytes(glb() + b'invalid')
        with self.assertRaisesRegex(ValueError, 'changed'):
            verify_manifest(self.manifest)

    def test_unmapped_or_invented_material_rejected(self):
        self.write_manifest(all_materials_mapped=False)
        with self.assertRaisesRegex(ValueError, 'assignments'):
            verify_manifest(self.manifest)
        self.write_manifest()
        data = json.loads(self.manifest.read_text())
        data['parts'][0]['materials'][0]['filament_id'] = 'made-up'
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'Unmapped'):
            verify_manifest(self.manifest)

    def test_reject_escape_paths_and_unconfirmed_assembly(self):
        data = json.loads(self.manifest.read_text())
        data['parts'][0]['path'] = '../outside.glb'
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            verify_manifest(self.manifest)
        self.write_manifest()
        data = json.loads(self.manifest.read_text())
        data['parts'][0]['assembly']['status'] = 'verified'
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'unverified'):
            verify_manifest(self.manifest)

    def test_stage_configuration_and_pipeline(self):
        stage = {'material_map': self.material_map,
                 'filaments': self.filaments, 'require_all_mapped': True}
        stage_config(stage)
        with self.assertRaises(ValueError):
            stage_config({**stage, 'material_map': {'Test_Color': 'unknown'}})
        with self.assertRaises(ValueError):
            stage_config({**stage, 'require_all_mapped': False})
        from fdm.resources import __file__ as resources
        root = Path(resources).parent
        pipe = load(root / 'templates/workspace/workflows/pipelines/operators.v3.json')
        validate_pipeline(pipe, 'reconstruction')
        self.assertEqual(pipe['stages']['parts']['kind'], 'parts')


if __name__ == '__main__':
    unittest.main()

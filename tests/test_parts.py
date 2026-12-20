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

    def auto_config(self):
        return {
            'material_map': {'auto:white': 'pla-white', 'auto:black': 'pla-black',
                             'auto:pink': 'pla-pink'},
            'filaments': {
                'pla-white': {'material': 'PLA', 'color_hex': '#EDE8DC'},
                'pla-black': {'material': 'PLA', 'color_hex': '#1F1F1F'},
                'pla-pink': {'material': 'PLA', 'color_hex': '#E59BB4'},
            },
            'require_all_mapped': True,
            'auto_material_assignment': {
                'mode': 'texture_color_v1',
                'classes': [{'id': 'white', 'material': 'auto:white'},
                            {'id': 'black', 'material': 'auto:black'},
                            {'id': 'pink', 'material': 'auto:pink'}],
                'rules': [
                    {'class': 'pink', 'hue_ranges': [[285, 360], [0, 22]],
                     'min_saturation': 0.16, 'min_value': 0.28},
                    {'class': 'pink', 'hue_ranges': [[25, 70]],
                     'min_saturation': 0.32, 'min_value': 0.35},
                    {'class': 'white', 'hue_ranges': [[70, 175]],
                     'min_saturation': 0.14, 'min_value': 0.2},
                    {'class': 'black', 'max_value': 0.24},
                    {'class': 'white', 'default': True},
                ],
                'solidify_wall_mm': 1.6,
                'cleanup_voxel_mm': 0.3,
                'target_max_dimension_mm': 100,
                'sample_points': 4,
            },
        }

    def test_auto_material_assignment_config_and_rule_validation(self):
        config = self.auto_config()
        stage_config(config)
        broken = self.auto_config()
        broken['auto_material_assignment']['rules'] = broken['auto_material_assignment']['rules'][:-1]
        with self.assertRaisesRegex(ValueError, 'default rule'):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['rules'][0]['class'] = 'green'
        with self.assertRaises(ValueError):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['classes'][0]['material'] = 'not-mapped'
        with self.assertRaises(ValueError):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['solidify_wall_mm'] = 0
        with self.assertRaises(ValueError):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['hue_ranges'] = [[10, 20]]
        with self.assertRaises(ValueError):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['rules'][0]['hue_ranges'] = [[300, 10]]
        with self.assertRaises(ValueError):
            stage_config(broken)
        broken = self.auto_config()
        broken['auto_material_assignment']['min_island_faces'] = -1
        with self.assertRaises(ValueError):
            stage_config(broken)

    def test_color_rules_fold_semantic_colors(self):
        from fdm.parts.color_rules import classify_rgb
        config = self.auto_config()['auto_material_assignment']
        ids = [row['id'] for row in config['classes']]
        rules = config['rules']
        self.assertEqual(ids[classify_rgb(0.93, 0.91, 0.86, rules, ids)], 'white')
        self.assertEqual(ids[classify_rgb(0.12, 0.12, 0.12, rules, ids)], 'black')
        self.assertEqual(ids[classify_rgb(0.86, 0.60, 0.70, rules, ids)], 'pink')
        # Design constraint: yellow center folds into pink, green stem into white.
        self.assertEqual(ids[classify_rgb(0.95, 0.85, 0.25, rules, ids)], 'pink')
        self.assertEqual(ids[classify_rgb(0.35, 0.55, 0.25, rules, ids)], 'white')
        with self.assertRaises(ValueError):
            classify_rgb(0.5, 0.5, 0.5, rules[:-1], ids)
        try:
            import numpy as np
        except ImportError:
            return
        from fdm.parts.color_rules import classify_array
        pixels = np.array([[0.93, 0.91, 0.86], [0.12, 0.12, 0.12],
                           [0.86, 0.60, 0.70], [0.95, 0.85, 0.25],
                           [0.35, 0.55, 0.25]], dtype=np.float32)
        self.assertEqual(classify_array(pixels, rules, ids).tolist(), [0, 1, 2, 2, 0])


if __name__ == '__main__':
    unittest.main()

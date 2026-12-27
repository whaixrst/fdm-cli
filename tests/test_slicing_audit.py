"""P2 actual toolpath evidence: synthetic valid 3MF vs malicious cases."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from fdm.slicing.audit import audit_3mf
from fdm.adapters.slicer_audit import SlicerAuditAdapter
from fdm.core.common import load
from fdm.core.v3 import validate_pipeline
from fdm.resources import __file__ as resources


GCODE = ''';LAYER_CHANGE
G1 Z0.2
G1 X1.0 Y2.0 E0.30
G1 X3.0 Y2.0
;LAYER_CHANGE
G1 Z0.4
T0
G01 X2.0 Y2.0 E0.40
'''


def make_3mf(path, gcode=GCODE, printer=None):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('3D/3dmodel.model',
                         '<model><resources><object id="1"><mesh><vertices>'
                         '<vertex x="0" y="0" z="0"/>'
                         '<vertex x="1" y="0" z="0"/>'
                         '<vertex x="0" y="1" z="0"/>'
                         '</vertices><triangles><triangle v1="0" v2="1" v3="2"/>'
                         '</triangles></mesh></object></resources>'
                         '<build><item objectid="1"/></build></model>')
        archive.writestr('Metadata/plate_1.gcode', gcode)
        if printer:
            archive.writestr('Metadata/project_settings.config', json.dumps({'printer_model': printer}))
            archive.writestr('Metadata/model_settings.config', '<config/>')


class ToolpathAudit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.model = Path(self.temp.name) / 'sliced.3mf'

    def tearDown(self):
        self.temp.cleanup()

    def test_real_embedded_gcode_evidence(self):
        make_3mf(self.model)
        report = audit_3mf(self.model, 'a' * 64)
        self.assertTrue(report['basic_toolpath_ok'])
        self.assertGreaterEqual(report['extrusion_parameter_commands'], 2)
        self.assertEqual(report['tool_ids_in_T_commands'], [0])
        self.assertEqual(report['inferred_layer_count'], 2)
        self.assertFalse(report['printability_verified'])
        self.assertTrue(report['human_review_required'])

    def test_empty_or_comment_only_toolpath_blocked(self):
        for source in (';LAYER_CHANGE\n;G1 X1 E0.5\n',
                       'G0 X1\nG1 X2\n', ''):
            with self.subTest(gcode=source):
                make_3mf(self.model, source)
                with self.assertRaises(ValueError):
                    audit_3mf(self.model, 'a' * 64)

    def test_z_hop_does_not_create_printing_layer(self):
        gcode = ('G90\nM82\nG1 Z0.2\nG1 X1 Y1 E0.2\n'
                 'G0 Z0.7 ; z hop\nG0 Z0.2\nG1 X2 Y1 E0.4\n')
        make_3mf(self.model, gcode)
        report = audit_3mf(self.model, 'a' * 64)
        self.assertFalse(report['basic_toolpath_ok'])
        self.assertEqual(report['inferred_layer_count'], 1)
        self.assertEqual(report['gcode_files'][0]['printing_z_mm'], [0.2])

    def test_two_single_layer_plates_are_not_a_two_layer_print(self):
        gcode = 'G1 Z0.2\nG1 X1 Y1 E0.3\n'
        make_3mf(self.model, gcode)
        with zipfile.ZipFile(self.model, 'a') as archive:
            archive.writestr('Metadata/plate_2.gcode', gcode)
        report = audit_3mf(self.model, 'a' * 64)
        self.assertEqual(len(report['gcode_files']), 2)
        self.assertEqual([p['printing_layers'] for p in report['gcode_files']], [1, 1])
        self.assertFalse(report['basic_toolpath_ok'])

    def test_retract_prime_and_no_xy_are_not_extrusion(self):
        gcode = ('M82\nG1 Z0.2\nG1 E-1\nG1 E0\n'
                 'G1 Z0.4\nG1 E-2\nG1 X1 Y1 E-3\n')
        make_3mf(self.model, gcode)
        report = audit_3mf(self.model, 'a' * 64)
        self.assertEqual(report['extrusion_parameter_commands'], 0)
        self.assertFalse(report['basic_toolpath_ok'])

    def test_g01_and_relative_extrusion_m83(self):
        gcode = ('M83\nG90\nG01 Z0.2\nG01 X1 Y1 E0.25\n'
                 'G01 Z0.4\nG01 X2 Y1 E0.25\n')
        make_3mf(self.model, gcode)
        report = audit_3mf(self.model, 'a' * 64)
        self.assertTrue(report['basic_toolpath_ok'])
        self.assertEqual(report['extrusion_parameter_commands'], 2)
        self.assertEqual(report['inferred_layer_count'], 2)
        self.assertEqual(report['audit_policy']['min_layer_count'], 2)

    def test_tool_and_layer_limits(self):
        make_3mf(self.model, GCODE.replace('T0', 'T9'))
        with self.assertRaisesRegex(ValueError, 'Tool ID'):
            audit_3mf(self.model, 'a' * 64, max_tool=7)
        make_3mf(self.model, GCODE.replace(';LAYER_CHANGE\n', ''))
        report = audit_3mf(self.model, 'a' * 64, min_layer_count=3)
        self.assertFalse(report['basic_toolpath_ok'])

    def test_bambu_control_commands_do_not_count_as_tools_or_model_layers(self):
        # Minimal synthetic reduction of the machine boundaries observed in
        # actual Studio 02.09.02.62 exports; not a manufactured artifact.
        start = ('; EXECUTABLE_BLOCK_START\nG90\nM83\nT0\nT1000\n'
                 'G1 Z0.1\nG1 X1 E0.3\n; MACHINE_START_GCODE_END\n')
        body = 'G1 Z0.2\nG1 X2 E0.3\n'
        end = '; MACHINE_END_GCODE_START\nT255\nG1 Z0.5\nG1 X4 E0.3\n; EXECUTABLE_BLOCK_END\n'
        for printer in ('Bambu Lab A1', 'Bambu Lab N1'):
            with self.subTest(printer=printer):
                make_3mf(self.model, start + body + end, printer)
                report = audit_3mf(self.model, 'a' * 64, max_tool=7)
                self.assertFalse(report['basic_toolpath_ok'])
                self.assertEqual(report['gcode_files'][0]['printing_z_mm'], [0.2])
                self.assertEqual(report['tool_ids_in_T_commands'], [0])
                self.assertEqual(report['gcode_files'][0]['machine_control_t_commands'], [255, 1000])
                make_3mf(self.model, start + body + 'G1 Z0.4\nG1 X3 E0.3\n' + end, printer)
                self.assertTrue(audit_3mf(self.model, 'a' * 64, max_tool=7)['basic_toolpath_ok'])

    def test_p3c_end_control_only(self):
        start = '; EXECUTABLE_BLOCK_START\n; MACHINE_START_GCODE_END\n'
        end = '; MACHINE_END_GCODE_START\nT255\n; EXECUTABLE_BLOCK_END\n'
        for printer in ('Bambu Lab P3C', 'Bambu Lab P1S'):
            for code in (start + 'T255\n' + GCODE + end, start.replace('START\n','START\nT1000\n') + GCODE + end):
                make_3mf(self.model, code, printer)
                with self.assertRaises(ValueError):
                    audit_3mf(self.model, None)
            make_3mf(self.model, start + GCODE + end, printer)
            report = audit_3mf(self.model, None)
            self.assertEqual(report['gcode_files'][0]['machine_control_t_commands'], [255])
            self.assertEqual(report['tool_ids_in_T_commands'], [0])

    def test_bambu_control_allowlist_fails_closed(self):
        start = '; EXECUTABLE_BLOCK_START\nT1000\n; MACHINE_START_GCODE_END\n'
        end = '; MACHINE_END_GCODE_START\nT255\n; EXECUTABLE_BLOCK_END\n'
        for printer, code in (
            (None, start + GCODE + end),
            ('Bambu Lab Unknown', start + GCODE + end),
            ('Bambu Lab A1', start.replace('T1000', 'T1001') + GCODE + end),
            ('Bambu Lab A1', start.replace('T1000', 'T255') + GCODE + end),
            ('Bambu Lab A1', start + GCODE + end.replace('T255', 'T1000')),
            ('Bambu Lab A1', start + GCODE.replace('T0', 'T255') + end),
            ('Bambu Lab A1', start + GCODE.replace('T0', 'T1000') + end),
            ('Bambu Lab A1', start + GCODE.replace('T0', 'T8') + end),
            ('Bambu Lab A1', start + GCODE + end.replace('; EXECUTABLE_BLOCK_END\n', '')),
        ):
            with self.subTest(printer=printer, code=code):
                make_3mf(self.model, code, printer)
                with self.assertRaises(ValueError):
                    audit_3mf(self.model, 'a' * 64, max_tool=7)

    def test_pipeline_adapter_contract(self):
        root = Path(resources).parent
        pipe = load(root / 'templates/workspace/workflows/pipelines/operators.v3.json')
        validate_pipeline(pipe, 'reconstruction')
        self.assertEqual(pipe['stages']['slice-audit']['kind'], 'slice-audit')
        options = pipe['stages']['slice-audit']
        SlicerAuditAdapter.validate_stage(options)
        with self.assertRaises(ValueError):
            SlicerAuditAdapter.validate_stage({**options, 'max_tool': -1})


if __name__ == '__main__':
    unittest.main()

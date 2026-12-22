"""Synthetic Studio package contracts. No printer or slicer required."""
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from fdm.adapters.recolor import RecolorAdapter
from fdm.core.pipeline import default_pipeline, standard_recolor
from fdm.recolor import compile_paint
from fdm.slicing.recolor import material_evidence
from test_recolor import cube


INFO = """<config><header><header_item key="X-BBL-Client-Version" value="02.09.02.62"/></header>
<plate><metadata key="index" value="1"/>
<filament id="1" type="PLA" color="#FF0000" used_for_object="true" used_g="6.48"/>
<filament id="2" type="PLA" color="#0000FF" used_for_object="true" used_g="4.08"/>
</plate></config>"""
MEMBER = 'Metadata/plate_1.gcode'


class Materials(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.model = root/'painted.3mf'
        self.sliced = root/'sliced.3mf'
        with ZipFile(cube(root/'base.3mf')) as z:
            self.files = {name: z.read(name) for name in z.namelist()}
        self.settings = dict(printer_model='A1', printer_settings_id='A1 0.4', print_settings_id='Standard',
                             nozzle_diameter=['0.4'], filament_type=['PLA', 'PLA'],
                             filament_colour=['#FF0000', '#0000FF'], filament_settings_id=['Basic']*2)
        self.files['Metadata/project_settings.config'] = json.dumps(self.settings)
        with ZipFile(root/'source.3mf', 'w') as z:
            for name, content in self.files.items():
                z.writestr(name, content)
        compile_paint(root/'source.3mf', self.model, [1, 1]+[2]*10)
        with ZipFile(self.model) as z:
            self.files = {name: z.read(name) for name in z.namelist()}

    def check(self, info=INFO, version='02.09.02.62'):
        with ZipFile(self.sliced, 'w') as z:
            for name, content in self.files.items():
                z.writestr(name, content)
            z.writestr(MEMBER, '; BambuStudio '+version+'\n')
            if info:
                z.writestr('Metadata/slice_info.config', info)
        return material_evidence(self.model, self.sliced, {'gcode_files': [{'member': MEMBER}]})

    def test_object_slots_and_estimates(self):
        result = self.check()
        self.assertEqual(result['estimated_g_by_object_slot'], {'1': 6.48, '2': 4.08})
        self.assertTrue(result['embedded_mesh_and_paint_match'])
        self.assertFalse(result['ams_mapping_verified'])

    def test_ambiguous_missing_or_inconsistent_materials(self):
        for info in (None, INFO.replace('6.48', 'nan'), INFO.replace('4.08', '0'),
                     INFO.replace('id="2"', 'id="1"'), INFO.replace('0000FF', 'FFFFFF'),
                     INFO.replace('true', 'false', 1), INFO.replace('value="1"', 'value="2"')):
            with self.subTest(info=info), self.assertRaises(ValueError):
                self.check(info)
        with self.assertRaisesRegex(ValueError, 'version mismatch'):
            self.check(version='01.00.00')
        self.files['Metadata/project_settings.config'] = json.dumps(dict(self.settings, print_settings_id='Draft'))
        with self.assertRaisesRegex(ValueError, 'settings changed'):
            self.check()

    def test_same_counts_different_faces(self):
        name = '3D/3dmodel.model'
        self.files[name] = (self.files[name].replace(b'paint_color="4"', b'paint_color="X"', 1)
                            .replace(b'paint_color="8"', b'paint_color="4"', 1)
                            .replace(b'paint_color="X"', b'paint_color="8"'))
        with self.assertRaisesRegex(ValueError, 'facet paint'):
            self.check()

    def test_exact_legacy_template_and_unknown_policy(self):
        pipe = default_pipeline('recolor')
        audit = pipe['stages']['slice-audit']
        self.assertEqual(audit.pop('material_policy'), 'bambu-object-slots-v1')
        self.assertTrue(standard_recolor(pipe))
        audit['material_policy'] = 'unknown'
        self.assertFalse(standard_recolor(pipe))
        with self.assertRaisesRegex(ValueError, 'material policy'):
            RecolorAdapter.validate_stage(audit)

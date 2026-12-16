"""Recolor contracts: synthetic meshes prove mechanics, not real Bambu compatibility."""
import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fdm.core.pipeline import default_pipeline
from fdm.core.v3 import stage_order, validate_pipeline
from fdm.recolor import compile_paint, paint_code, project_views, verify_paint


def cube(path):
    verts = [(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]
    faces = [(0,1,5),(0,5,4),(2,3,7),(2,7,6),(3,0,4),(3,4,7),
             (1,2,6),(1,6,5),(4,5,6),(4,6,7),(0,3,2),(0,2,1)]
    vertices = ''.join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x,y,z in verts)
    triangles = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a,b,c in faces)
    model = ('<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter">'
             '<resources><object id="1" type="model"><mesh><vertices>'+vertices+
             '</vertices><triangles>'+triangles+'</triangles></mesh></object></resources>'
             '<build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', '<Types/>')
        z.writestr('3D/3dmodel.model', model)
        z.writestr('Metadata/project_settings.config', json.dumps({'filament_colour':['#FF0000','#0000FF']}))
        z.writestr('Metadata/model_settings.config', '<config/>')
    return path


class RecolorTest(unittest.TestCase):
    def test_template(self):
        p = validate_pipeline(default_pipeline('recolor'), 'recolor')
        self.assertEqual(stage_order(p), ['source','color-plan','recolor','slice','slice-audit','review'])

    def test_native_paint_and_immutable_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = cube(root/'source.3mf')
            before = source.read_bytes()
            dest = root/'painted.3mf'
            slots = [1,1] + [2]*10
            report = compile_paint(source, dest, slots)
            self.assertEqual(before, source.read_bytes())
            self.assertEqual(verify_paint(source, dest), slots)
            self.assertEqual(report['slot_face_counts'], {1:2,2:10})
            with self.assertRaises(ValueError):
                compile_paint(source, dest, slots)
            with self.assertRaises(ValueError):
                compile_paint(source, root/'invalid.3mf', [3]*12)
            with self.assertRaises(ValueError):
                compile_paint(source, root/'mono.3mf', [1]*12)

    def test_encoding(self):
        self.assertEqual([paint_code(i) for i in range(1,9)],
                         ['4','8','0C','1C','2C','3C','4C','5C'])

    def test_geometry_tampering_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = cube(root/'source.3mf')
            dest = root/'painted.3mf'
            compile_paint(source, dest, [1,1]+[2]*10)
            changed = root/'changed.3mf'
            with zipfile.ZipFile(dest) as a, zipfile.ZipFile(changed, 'w') as b:
                for name in a.namelist():
                    data = a.read(name)
                    if name.endswith('.model'):
                        data = data.replace(b'x="1"', b'x="2"')
                    b.writestr(name, data)
            with self.assertRaises(ValueError):
                verify_paint(source, changed)

    @unittest.skipUnless(importlib.util.find_spec('numpy') and importlib.util.find_spec('PIL'),
                         'Optional recolor dependencies not installed')
    def test_visibility_and_missing_coverage(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = cube(root/'source.3mf')
            views = []
            for name in ('front','back','left','right','top','bottom'):
                img = Image.new('RGBA', (32,32), (255,0,0,255) if name == 'front' else (0,0,255,255))
                img.save(root/(name+'.png'))
                views.append({'direction':name,'image':name+'.png','box':[0,0,32,32]})
            plan = {'schema':'fdm.recolor.views.v1','palette':{'1':'#FF0000','2':'#0000FF'},
                    'views':views}
            slots, report = project_views(source, plan, root)
            self.assertEqual(slots, [1,1]+[2]*10)
            self.assertEqual(report['unresolved_faces'], 0)
            plan['views'] = views[:1]
            slots, report = project_views(source, plan, root)
            self.assertEqual(slots[:2], [1,1])
            self.assertEqual(slots[2:], [None]*10)
            self.assertEqual(report['unseen_faces'], 10)
            plan['unresolved_slot'] = 2
            slots, report = project_views(source, plan, root)
            self.assertEqual(slots, [1,1]+[2]*10)
            self.assertEqual(report['unresolved_faces'], 10)


if __name__ == '__main__':
    unittest.main()

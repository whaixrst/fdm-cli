"""Local edits on a synthetic painted mesh."""
import tempfile
import unittest
from pathlib import Path

from fdm.adapters.recolor import verify_color_result
from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.recolor import compile_paint, run_recolor, verify_paint
from fdm.regions import SCHEMA, connected_faces, resolve_regions
from test_recolor import cube


class Regions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source.3mf'
        self.blank = cube(self.root / 'empty.3mf')
        compile_paint(self.blank, self.source, [1]*4 + [2]*8)
        self.region = {'name': '正面', 'faces': [0, 1], 'slot': 2}
        self.plan = {'schema': SCHEMA, 'source_sha256': sha(self.source), 'regions': [self.region]}

    def test_connected_and_multiple_regions(self):
        self.assertEqual(connected_faces(self.source, 0), [0, 1])
        self.assertEqual(connected_faces(self.source, 3), [2, 3])
        self.plan['regions'].append(dict(name='左侧', faces=[4, 5], slot=1))
        slots, coverage = resolve_regions(self.source, self.plan)
        self.assertEqual(slots, [2]*2 + [1]*4 + [2]*6)
        self.assertEqual(coverage['protected_faces'], 8)
        self.assertEqual(coverage['changed_faces'], 4)

    def test_fail_closed(self):
        for extra in [dict(name=''), dict(slot=True), dict(slot=3), dict(slot=1),
                      *[dict(faces=x) for x in [[], [-1], [12], [False], [1, 1], list(range(4)), list(range(12))]]]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                resolve_regions(self.source, dict(self.plan, regions=[dict(self.region, **extra)]))
        for other in [dict(name='正面', faces=[2], slot=2), dict(name='重复', faces=[1], slot=2)]:
            with self.assertRaises(ValueError):
                resolve_regions(self.source, dict(self.plan, regions=[self.region, other]))
        with self.assertRaises(ValueError):
            resolve_regions(self.blank, dict(self.plan, source_sha256=sha(self.blank)))
        with self.assertRaises(ValueError):
            resolve_regions(self.source, dict(self.plan, source_sha256=sha(self.blank)))

    def test_audit_recomputes_protected_faces(self):
        path = self.root / 'color-plan.json'
        C.dump(path, self.plan)
        run_recolor(self.source, path, self.root, self.root)
        output, report = self.root / 'model.3mf', self.root / 'color-report.json'
        self.assertEqual(verify_paint(self.source, output), [2, 2, 1, 1] + [2]*8)
        verify_color_result(self.root, {}, self.source, path, output, report)
        data = C.load(report)
        self.assertEqual(data['protected_faces_changed'], 0)
        C.dump(report, dict(data, protected_faces=9))
        with self.assertRaisesRegex(ValueError, 'provenance'):
            verify_color_result(self.root, {}, self.source, path, output, report)
        changed = self.root / 'wrong.3mf'
        compile_paint(self.source, changed, [2, 2, 1] + [2]*9)
        C.dump(report, dict(data, project_sha256=sha(changed), slot_face_counts={'1': 1, '2': 11}))
        with self.assertRaisesRegex(ValueError, 'facet paint'):
            verify_color_result(self.root, {}, self.source, path, changed, report)

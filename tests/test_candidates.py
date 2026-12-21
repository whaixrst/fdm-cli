"""Synthetic alpha masks test projection mechanics, not semantic reconstruction."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.core.candidates import create, inventory, read
from fdm.core.pipeline_refresh import refresh_run_pipeline_if_needed
from fdm.core.project import create_run
from fdm.core.runtime import load_run
from fdm.core.templates import template_json
from fdm.validators.appearance import read_mesh


def reference_fixture(folder):
    from PIL import Image, ImageDraw
    for side, width in [('front', 29), ('left', 17)]:
        im = Image.new('RGBA', (96, 96))
        draw = ImageDraw.Draw(im)
        draw.rounded_rectangle([48-width, 30, 47+width, 90], radius=9, fill='white')
        draw.rectangle([37, 7, 58, 31], fill='white')
        im.save(folder / (side+'.png'))


EXTRAS = all(importlib.util.find_spec(x) for x in ('PIL', 'trimesh', 'skimage'))


@unittest.skipUnless(EXTRAS, 'Needs reference extras')
class Candidates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.cmd('new', 'bottle')
        self.ident = 'misc/bottle'
        self.project = self.root / 'projects' / self.ident
        self.refs = self.project / 'references/original'
        reference_fixture(self.refs)

    def cmd(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(cli.main(list(args)), 0)
        return stream.getvalue()

    def test_projection_local_edit_and_promotion(self):
        import numpy as np
        args = (self.root, self.ident)
        single = create(*args, engine='extrude', views=['front', 'left'], depth=.25)
        hull = create(*args, engine='hull', views=['left', 'front'])
        self.assertGreater(hull['quality']['views']['left']['iou'], single['quality']['views']['left']['iou'])
        self.assertEqual(hull['id'], create(*args, engine='hull', views=['front', 'left'])['id'])
        edited = create(*args, engine='smooth', top=25, parent=hull['id'])
        self.assertGreater(edited['origin']['moved_vertices'], 0)
        a, b = [read(self.project, x['id'])[0] for x in (hull, edited)]
        v, f = read_mesh(a / 'source.glb')
        new, new_f = read_mesh(b / 'source.glb')
        np.testing.assert_array_equal(f, new_f)
        protected = f[(v[f, 1] < v[:, 1].max()-.25*np.ptp(v[:, 1])).any(axis=1)]
        np.testing.assert_array_equal(v[protected], new[protected])
        self.assertTrue((v != new).any())
        self.assertEqual(len(inventory(self.project)), 3)
        self.assertFalse(list((self.project / 'runs').iterdir()))
        (self.refs / 'front.png').write_bytes(b'new unrelated input')
        token = uuid4().hex
        run = create_run(*args, candidate_id=edited['id'], request_id=token)
        self.assertEqual(run, create_run(*args, candidate_id=edited['id'], request_id=token))
        with self.assertRaises(ValueError):
            create_run(*args, candidate_id=hull['id'], request_id=token)
        _, manifest, pipe = load_run(self.project, run.name)
        self.assertEqual(manifest['stages']['generate']['status'], 'awaiting_review')
        self.assertEqual(manifest['stages']['analyze']['status'], 'pending')
        self.assertEqual(pipe['stages']['generate']['kind'], 'manual')
        self.assertEqual(sha(run/'generate/source.glb'), edited['files']['source.glb'])
        self.assertEqual(sha(run/'inputs/original/front.png'), edited['files']['inputs/original/front.png'])
        self.assertEqual(sha(run/'inputs/candidate.json'), edited['id'])
        self.assertIsNone(refresh_run_pipeline_if_needed(*args, run.name))
        ctx = json.loads(self.cmd('agent', self.ident, 'context'))
        self.assertEqual(ctx['candidate_id'], edited['id'])
        self.assertEqual(len(ctx['candidates']), 3)
        from fdm.validators.frozen_evidence import verify_frozen_evidence
        verify_frozen_evidence(run, manifest, pipe)
        with self.assertRaisesRegex(ValueError, 'selection changed'):
            verify_frozen_evidence(run, dict(manifest, candidate_id=hull['id']), pipe)
        self.cmd('approve', self.ident, '--run', run.name, 'generate', '--by', 'fixture', '--note', 'test')
        captured = create(*args, engine='run', run_id=run.name, views=['front'])
        self.assertEqual(captured['origin']['source_sha256'], edited['files']['source.glb'])
        self.assertEqual(captured['files']['inputs/original/front.png'], edited['files']['inputs/original/front.png'])

    @unittest.skipUnless(shutil.which('blender'), 'Requires a real Blender executable')
    def test_selected_draft_to_real_blender_analysis(self):
        C.dump(self.root/'config.local.json', {'blender_exe': shutil.which('blender')})
        candidate = create(self.root, self.ident, engine='hull', views=['front', 'left'])
        run = create_run(self.root, self.ident, candidate_id=candidate['id'])
        args = (self.ident, '--run', run.name)
        self.cmd('approve', *args, 'generate', '--by', 'fixture', '--note', 'test')
        self.cmd('run', *args, '--target', 'analyze')
        self.assertEqual(C.load(run/'manifest.json')['stages']['analyze']['status'], 'done')
        self.assertEqual(sha(run/'generate/source.glb'), candidate['files']['source.glb'])
        self.assertTrue((run/'analyze/analysis.json').is_file())

    def test_bad_masks_and_changed_candidate(self):
        args = (self.root, self.ident)
        for views in (['front'], ['front', 'back'], ['front', 'left', 'left'], ['../escape']):
            with self.assertRaises(ValueError):
                create(*args, engine='hull', views=views)
        key = json.loads(self.cmd('candidate', self.ident, 'extrude', '--views', 'front', '--depth', '.2'))['id']
        folder, _ = read(self.project, key)
        external = create(*args, engine='external', external=folder/'source.glb', views=['front'])
        self.assertEqual(external['quality']['projection'], 'centered-max-axis')
        with self.assertRaises(ValueError):
            create(*args, engine='smooth', top=25, parent=external['id'])
        (folder/'source.glb').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            create_run(*args, candidate_id=key)
        self.assertFalse(list((self.project/'runs').iterdir()))
        from PIL import Image
        Image.new('RGBA', (96, 96), 'white').save(self.refs/'front.png')
        with self.assertRaises(ValueError):
            create(*args, engine='extrude', views=['front'], depth=.1)

    def test_v3_single_view_target(self):
        pipe = template_json('workspace', 'workflows/pipelines/operators.v3.json')
        pipe['stages']['generate'].update(kind='silhouette', operation='extrude', views=['front'], depth=.3)
        C.dump(self.project/'pipeline.json', pipe)
        (self.refs/'left.png').unlink()
        run = create_run(self.root, self.ident)
        self.cmd('run', self.ident, '--run', run.name, '--target', 'generate')
        stages = C.load(run/'manifest.json')['stages']
        self.assertEqual(stages['generate']['status'], 'done')
        self.assertEqual(stages['analyze']['status'], 'pending')

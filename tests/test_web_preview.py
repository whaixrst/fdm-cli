"""Offline artifact preview helpers: GLB render cache and 3MF embedded images."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from fdm.web import preview


class GLBPreviewCache(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.digest = hashlib.sha256(b'glTF-fixture').hexdigest()
        self.artifact = self.root / 'model.glb'
        self.artifact.write_bytes(b'glTF-fixture')
        self.exe = self.root / 'fake-blender.exe'
        self.exe.write_bytes(b'stub')
        (self.root / 'config.local.json').write_text(json.dumps({
            'blender_exe': 'fake-blender.exe'}), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def fake_run(self, calls):
        def run(command, **kwargs):
            calls.append(command)
            outdir = Path(command[command.index('--') + 2])
            for name in preview.GLB_VIEWS:
                (outdir / (name + '.png')).write_bytes(b'\x89PNG\r\n\x1a\n' + name.encode())
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        return run

    def test_changed_source_does_not_populate_old_preview_cache(self):
        self.artifact.write_bytes(b'new contents')
        with patch.object(preview.subprocess, 'run') as renderer:
            with self.assertRaisesRegex(preview.PreviewUnavailable, 'changed'):
                preview.glb_views(self.root, self.artifact, self.digest)
            renderer.assert_not_called()

    def test_glb_views_render_once_into_runtime_cache(self):
        calls = []
        with patch.object(preview.subprocess, 'run', side_effect=self.fake_run(calls)):
            first = preview.glb_views(self.root, self.artifact, self.digest)
            second = preview.glb_views(self.root, self.artifact, self.digest)
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(first), set(preview.GLB_VIEWS))
        self.assertEqual(first, second)
        for name, path in first.items():
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_bytes(), b'\x89PNG\r\n\x1a\n' + name.encode())
            self.assertTrue(str(path).startswith(str(self.root / 'runtime' / 'previews' / self.digest)))
        self.assertTrue(self.artifact.is_file())

    def test_missing_blender_and_failed_render_do_not_cache_partial_views(self):
        (self.root / 'config.local.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(preview.PreviewUnavailable) as missing:
            preview.glb_views(self.root, self.artifact, self.digest)
        self.assertIn('blender_exe', str(missing.exception))
        (self.root / 'config.local.json').write_text(json.dumps({
            'blender_exe': 'fake-blender.exe'}), encoding='utf-8')
        failed = SimpleNamespace(returncode=1, stdout='', stderr='Blender exploded')
        with patch.object(preview.subprocess, 'run', return_value=failed):
            with self.assertRaises(preview.PreviewUnavailable) as error:
                preview.glb_views(self.root, self.artifact, self.digest)
        self.assertIn('Blender exploded', str(error.exception))
        cached = self.root / 'runtime' / 'previews' / self.digest
        self.assertEqual(list(cached.glob('*.png')) if cached.exists() else [], [])

    def test_rejects_bad_cache_key_and_non_glb(self):
        with self.assertRaises(ValueError):
            preview.glb_views(self.root, self.artifact, '../escape')
        other = self.root / 'model.stl'
        other.write_bytes(b'x')
        with self.assertRaises(preview.PreviewUnavailable):
            preview.glb_views(self.root, other, self.digest)


class ArchivePreview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_embedded_3mf_preview_prefers_largest_plate_image(self):
        archive = self.root / 'model.3mf'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('Metadata/plate_1.png', b'\x89PNGplate-one')
            z.writestr('Metadata/plate_2.png', b'\x89PNG2')
            z.writestr('Metadata/thumbnail.png', b'\x89PNGthumb-thumb-thumb')
        mime, payload = preview.embedded_3mf_preview(archive)
        self.assertEqual(mime, 'image/png')
        self.assertEqual(payload, b'\x89PNGplate-one')

    def test_3mf_without_image_or_bad_zip_is_unavailable(self):
        empty = self.root / 'empty.3mf'
        with zipfile.ZipFile(empty, 'w') as z:
            z.writestr('Metadata/project_settings.config', '{}')
        with self.assertRaises(preview.PreviewUnavailable):
            preview.embedded_3mf_preview(empty)
        broken = self.root / 'broken.3mf'
        broken.write_bytes(b'not a zip')
        with self.assertRaises(preview.PreviewUnavailable):
            preview.embedded_3mf_preview(broken)


if __name__ == '__main__':
    unittest.main()

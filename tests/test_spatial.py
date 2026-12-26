"""Spatial editing at the dialogue and Run boundaries."""

import json
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from unittest import skipUnless, TestCase
from importlib.util import find_spec

import test_cad
from fdm.core import dialogue, spatial
from fdm.core.artifact import sha


class Spatial(TestCase):
    setUp = test_cad.Reducer.setUp
    cmd = test_cad.Reducer.cmd

    def attach(self, model, faces, text, protected=None):
        project = self.runs.parent
        token = dialogue.conversation(project)["context_id"]
        selection = dict(model=model["id"], faces=faces)
        if protected is not None:
            selection["protected"] = protected
        req = uuid4().hex

        def post():
            return dialogue.send(Path.cwd(), self.ident, req, token, text, selection)

        first = post()
        self.assertEqual(post(), first)
        with self.assertRaises(ValueError):
            dialogue.send(
                Path.cwd(),
                self.ident,
                req,
                token,
                text,
                dict(selection, faces=[999999]),
            )
        return dialogue.conversation(project)["context_id"]

    @skipUnless(test_cad.available(), "Requires cad")
    def test_spatial_diameter_and_stale_confirmation(self):
        parent = json.loads(self.cmd("cad", self.ident, "--create"))["run_id"]
        self.cmd("run", self.ident, "--run", parent)
        before = sha(self.runs / parent / "manifest.json")
        model = spatial.model(self.runs.parent, parent)
        token = self.attach(
            model, [model["features"][2]["start"]], "这个孔的直径扩大0.3毫米"
        )
        from fdm.core import assistant

        ctx = dialogue.context(Path.cwd(), self.runs.parent)
        self.assertEqual(ctx["current_selection"]["parameter"], "bore_b")
        with patch.object(
            assistant,
            "_json",
            side_effect=[
                {"models": [{"name": "fixture"}]},
                {
                    "done": True,
                    "message": {
                        "content": json.dumps(
                            {"action": "edit_preview", "text": "直径增加0.3毫米"}
                        )
                    },
                },
            ],
        ) as http:
            suggestion = assistant.infer({"model": "fixture"}, ctx, False)
            payload = json.loads(http.call_args.args[2]["messages"][1]["content"])
            self.assertEqual(payload["current_parameters_mm"]["bore_b"], 60)
            self.assertEqual(payload["current_selection"]["diameter_mm"], 60)
            self.assertEqual(suggestion, ("直径增加0.3毫米", "proposal", None))
        preview = spatial.preview(self.runs.parent, token)
        self.assertIn("60.3", preview["summary"])
        request = dict(
            context_id=token,
            proposal=preview["id"],
            confirmed=True,
            request_id=uuid4().hex,
        )
        child = spatial.apply(Path.cwd(), self.ident, request)
        self.assertEqual(spatial.apply(Path.cwd(), self.ident, request), child)
        with self.assertRaises(ValueError):
            spatial.apply(Path.cwd(), self.ident, dict(request, request_id=uuid4().hex))
        self.assertEqual(sha(self.runs / parent / "manifest.json"), before)
        ctx = dialogue.context(Path.cwd(), self.runs.parent)
        self.assertEqual(ctx["current_parameters_mm"]["bore_b"], 60.3)
        self.assertNotIn("current_selection", ctx)
        with self.assertRaises(ValueError):
            dialogue.send(
                Path.cwd(),
                self.ident,
                uuid4().hex,
                ctx["context_id"],
                "过期",
                dict(model=model["id"], faces=[0]),
            )
        current = spatial.model(self.runs.parent, child)
        token2 = self.attach(current, [0], "直径增加0.3毫米")
        proposal2 = spatial.preview(self.runs.parent, token2)
        self.assertIn("80.3", proposal2["summary"])
        dialogue.send(Path.cwd(), self.ident, uuid4().hex, token2, "取消")
        with self.assertRaises(ValueError):
            spatial.apply(
                Path.cwd(),
                self.ident,
                dict(
                    context_id=token2,
                    confirmed=True,
                    proposal=proposal2["id"],
                    request_id=uuid4().hex,
                ),
            )
        value = json.loads((self.runs / child / "measure/dimensions.json").read_text())
        for fmt in ["step", "stl"]:
            self.assertAlmostEqual(
                value["measurements"][fmt]["measured"]["bore_b"], 60.3, places=3
            )

    @skipUnless(find_spec("numpy"), "Requires numpy")
    def test_spatial_paint(self):
        from fdm.recolor import compile_paint, verify_paint
        from test_recolor import cube

        self.cmd("new", "paint", "--route", "recolor")
        self.ident = "misc/paint"
        self.runs = self.runs.parents[1] / "paint/runs"
        self.cmd("new-run", self.ident)
        run = next(self.runs.iterdir())
        source = Path("source.3mf")
        compile_paint(cube(Path("blank.3mf")), source, [1] * 4 + [2] * 8)
        args = (self.ident, "--run", run.name)
        self.cmd("import", *args, "source", str(source))
        self.cmd(
            "approve", *args, "source", "--by", "tester", "--note", "source checked"
        )
        model = spatial.model(self.runs.parent, run.name)
        for faces in ([False], [-1], [12], [1, 1], [], [2, 1]):
            with self.assertRaises(ValueError):
                dialogue.send(
                    Path.cwd(),
                    self.ident,
                    uuid4().hex,
                    dialogue.conversation(self.runs.parent)["context_id"],
                    "改为蓝色",
                    dict(model=model["id"], faces=faces),
                )
        token = self.attach(model, [0, 1], "这里改成蓝色，其他地方保持不变")
        from fdm.core import common as C, assistant

        # The assistant may only suggest this preview. It cannot approve the source or the plan.
        C.dump(Path("config.local.json"), {"local_agent": {"model": "fixture"}})
        with patch.object(
            assistant,
            "_json",
            side_effect=[
                {"models": [{"name": "fixture"}]},
                {
                    "done": True,
                    "message": {
                        "content": json.dumps(
                            {"action": "edit_preview", "text": "改为槽 2"}
                        )
                    },
                },
            ],
        ):
            reply = assistant.suggest(Path.cwd(), self.ident, token, uuid4().hex)
        self.assertEqual(reply["kind"], "proposal")
        self.assertIsNone(reply["target"])
        self.assertEqual(list(self.runs.iterdir()), [run])
        with self.assertRaises(ValueError):
            spatial.preview(self.runs.parent, token)
        token = dialogue.conversation(self.runs.parent)["context_id"]
        preview = spatial.preview(self.runs.parent, token)
        request = dict(
            context_id=token,
            proposal=preview["id"],
            confirmed=True,
            request_id=uuid4().hex,
        )
        with self.assertRaises(ValueError):
            spatial.apply(Path.cwd(), self.ident, request)
        child = spatial.apply(
            Path.cwd(),
            self.ident,
            dict(request, by="tester", note="核对过源和方案", approve_paint=True),
        )
        self.assertEqual(
            verify_paint(source, self.runs / child / "recolor/model.3mf"),
            [2] * 2 + [1] * 2 + [2] * 8,
        )

    @skipUnless(
        find_spec("skimage") and find_spec("trimesh"), "Requires reference extra"
    )
    def test_spatial_smoothing(self):
        import trimesh
        import numpy as np
        from fdm.adapters.silhouette import save_mesh
        from fdm.validators.appearance import read_mesh

        self.cmd("new", "sphere", "--text-kind", "art", "--brief", "曲面")
        self.ident = "misc/sphere"
        self.runs = self.runs.parents[1] / "sphere/runs"
        self.cmd("new-run", self.ident)
        parent = next(self.runs.iterdir())
        mesh = trimesh.creation.icosphere(subdivisions=2)
        save_mesh(Path("source.glb"), mesh.vertices, mesh.faces)
        self.cmd("import", self.ident, "--run", parent.name, "generate", "source.glb")
        v, f = read_mesh(Path("source.glb"))
        ids = np.where((v[f, 1] > 0.1).all(axis=1))[0].tolist()
        model = spatial.model(self.runs.parent, parent.name)
        from fdm.core.selection import component

        self.assertEqual(
            component(self.runs.parent, parent.name, model["id"], 0),
            list(range(len(f))),
        )
        token = self.attach(model, ids, "这里平滑一点")
        proposal = spatial.preview(self.runs.parent, token)
        child = spatial.apply(
            Path.cwd(),
            self.ident,
            dict(
                context_id=token,
                confirmed=True,
                proposal=proposal["id"],
                request_id=uuid4().hex,
            ),
        )
        new, indices = read_mesh(self.runs / child / "generate/source.glb")
        self.assertTrue(np.array_equal(indices, f))
        self.assertFalse(np.array_equal(new, v))
        protected = np.delete(f, ids, axis=0)
        self.assertTrue(np.array_equal(new[protected], v[protected]))
        self.assertEqual(
            json.loads((self.runs / child / "manifest.json").read_text())["stages"][
                "generate"
            ]["status"],
            "awaiting_review",
        )

    @skipUnless(
        all(find_spec(x) for x in ("manifold3d", "trimesh", "skimage", "PIL")),
        "needs assembly",
    )
    def test_plate_holes(self):
        import trimesh
        import numpy as np
        from fdm.adapters.silhouette import save_mesh
        from fdm.validators.appearance import read_mesh

        self.cmd("new", "plate", "--text-kind", "art", "--brief", "平板")
        self.ident = "misc/plate"
        self.runs = self.runs.parents[1] / "plate/runs"
        self.cmd("new-run", self.ident)
        parent = next(self.runs.iterdir())
        mesh = trimesh.creation.box([100, 6, 40])
        save_mesh(Path("source.glb"), mesh.vertices, mesh.faces)
        self.cmd("import", self.ident, "--run", parent.name, "generate", "source.glb")
        ids = np.where(mesh.face_normals[:, 1] > 0.99)[0].tolist()
        model = spatial.model(self.runs.parent, parent.name)
        bottom = np.where(mesh.face_normals[:, 1] < -0.99)[0].tolist()
        side = np.where(mesh.face_normals[:, 0] > 0.99)[0].tolist()
        text = "每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距60毫米"
        for bad in (ids, [-1], [True], side * 2):
            with self.assertRaises(ValueError):
                self.attach(model, ids, text, bad)
        token = self.attach(model, ids, text, bottom)
        ctx = dialogue.context(Path.cwd(), self.runs.parent)["current_selection"]
        self.assertEqual(ctx["protected"]["count"], 2)
        self.assertEqual(ctx["surface"], "完整顶面")
        self.assertFalse(ctx["whole_components"])
        self.assertIn(
            "mesh.chamfer",
            [
                t["id"]
                for t in dialogue.context(Path.cwd(), self.runs.parent)[
                    "selection_tools"
                ]
            ],
        )
        self.assertTrue(
            dialogue.context(Path.cwd(), self.runs.parent)["execution_authorized"]
            is False
        )
        with self.assertRaisesRegex(ValueError, "保护区"):
            spatial.preview(self.runs.parent, token)
        self.assertEqual(len(list(self.runs.iterdir())), 1)
        token = self.attach(model, ids, text, side)
        proposal = spatial.preview(self.runs.parent, token)
        self.assertEqual(proposal["comparison"]["after"], [100, 7, 40])
        self.assertEqual(proposal["comparison"]["protected"], 2)
        metrics = proposal["comparison"]["screening"]
        self.assertEqual(metrics["before"]["bodies"], 1)
        self.assertEqual(metrics["after"]["downward_percent"], 0)
        self.assertEqual(proposal["tool"], "mesh.drill")
        old = token
        for spacing in (99, 60):
            token = self.attach(
                model,
                ids,
                f"每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距{spacing}毫米",
            )
            if spacing == 99:
                with self.assertRaises(ValueError):
                    spatial.preview(self.runs.parent, token)
                self.assertEqual(len(list(self.runs.iterdir())), 1)
        with self.assertRaisesRegex(ValueError, "变化"):
            spatial.apply(
                Path.cwd(),
                self.ident,
                dict(
                    context_id=old,
                    confirmed=True,
                    proposal=proposal["id"],
                    request_id=uuid4().hex,
                ),
            )
        self.assertEqual(len(list(self.runs.iterdir())), 1)
        token = self.attach(model, ids, text, side)
        proposal = spatial.preview(self.runs.parent, token)
        child = spatial.apply(
            Path.cwd(),
            self.ident,
            dict(
                context_id=token,
                confirmed=True,
                proposal=proposal["id"],
                request_id=uuid4().hex,
            ),
        )
        vertices, faces = read_mesh(self.runs / child / "generate/source.glb")
        actual = trimesh.Trimesh(vertices, faces)
        self.assertTrue(actual.is_volume)
        self.assertEqual(actual.euler_number, -2)
        self.assertAlmostEqual(actual.extents[1], 7)
        from fdm.core import session

        session.select_run(self.runs.parent, parent.name)
        with self.assertRaisesRegex(ValueError, "变化"):
            spatial.preview(self.runs.parent, token)
        self.assertEqual(len(list(self.runs.iterdir())), 2)

    @skipUnless(
        all(find_spec(x) for x in ("trimesh", "skimage", "PIL")), "needs reference"
    )
    def test_textured_curve_preserves_uv(self):
        import trimesh
        import numpy as np
        from PIL import Image
        from fdm.validators.appearance import read_mesh

        mesh = trimesh.creation.icosphere(subdivisions=2, radius=20)
        mesh.visual = trimesh.visual.TextureVisuals(
            uv=mesh.vertices[:, :2] / 42 + 0.5, image=Image.new("RGB", (8, 8), "red")
        )
        source = Path("source.glb")
        mesh.export(source, include_normals=True)
        self.cmd("new", "curve", "--text-kind", "art", "--brief", "保留贴图")
        self.ident = "misc/curve"
        self.runs = self.runs.parents[1] / "curve/runs"
        self.cmd("new-run", self.ident)
        parent = next(self.runs.iterdir())
        self.cmd("import", self.ident, "--run", parent.name, "generate", str(source))
        v, f = read_mesh(source)
        mask = (v[f, 1] > 2).all(axis=1)
        ids = np.where(mask)[0].tolist()
        model = spatial.model(self.runs.parent, parent.name)
        token = self.attach(model, ids, "这里沿法线外移1%")
        self.assertIn("外移", spatial.preview(self.runs.parent, token)["summary"])
        token = self.attach(model, ids, "这里平滑一点")
        preview = spatial.preview(self.runs.parent, token)
        child = spatial.apply(
            Path.cwd(),
            self.ident,
            dict(
                context_id=token,
                confirmed=True,
                proposal=preview["id"],
                request_id=uuid4().hex,
            ),
        )
        path = self.runs / child / "generate/source.glb"
        updated, indices = read_mesh(path)
        np.testing.assert_array_equal(f, indices)
        np.testing.assert_array_equal(v[f[~mask]], updated[f[~mask]])
        self.assertTrue((v != updated).any())
        a, b = [trimesh.load(p, force="mesh", process=False) for p in (source, path)]
        np.testing.assert_array_equal(a.visual.uv, b.visual.uv)
        np.testing.assert_array_equal(
            np.array(a.visual.material.baseColorTexture),
            np.array(b.visual.material.baseColorTexture),
        )

    @skipUnless(
        all(find_spec(x) for x in ("manifold3d", "trimesh", "skimage", "PIL")),
        "needs assembly",
    )
    def test_round_plate_and_curve(self):
        import numpy as np
        import trimesh
        from fdm.core.mount import modify
        from fdm.core.mesh_edit import displace

        disk = trimesh.creation.cylinder(radius=50, height=6, sections=64)
        disk.apply_transform(
            trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
        )
        top = np.where(disk.face_normals[:, 1] > 0.99999)[0].tolist()
        data = dict(vertices=disk.vertices.astype("<f4"), faces=disk.faces)
        instruction = "每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距60毫米"
        with self.assertRaises(ValueError):
            modify(data, top[:-1], instruction)
        result, _, _ = modify(data, top, instruction)
        import io

        new = trimesh.load(io.BytesIO(result), file_type="glb", force="mesh")
        self.assertEqual(new.euler_number, -2)
        np.testing.assert_allclose(new.extents, [100, 7, 100], atol=1e-4)
        sphere = trimesh.creation.icosphere(subdivisions=2)
        movable = sphere.vertices[:, 1] > 0.7
        updated = displace(sphere.vertices, sphere.faces, movable, 0.01)
        np.testing.assert_array_equal(updated[~movable], sphere.vertices[~movable])
        self.assertTrue((np.linalg.norm(updated[movable], axis=1) > 1).all())

    @skipUnless(
        all(find_spec(x) for x in ("manifold3d", "trimesh", "skimage", "PIL")),
        "needs assembly",
    )
    def test_component_edits(self):
        import numpy as np
        import trimesh
        from fdm.core.solid_edit import modify
        from fdm.validators.spatial import arrays

        plate = trimesh.creation.box([100, 6, 40])
        part = trimesh.creation.box([8, 4, 8]).apply_translation([0, 10, 0])

        def edit(body, ids, command):
            data = dict(vertices=body.vertices.astype("<f4"), faces=body.faces)
            _, _, preview = modify(data, ids, "每单位1毫米，" + command)
            return arrays(preview)[0].reshape(-1, 3)

        ids = list(range(12, 24))
        with self.assertRaises(ValueError):
            edit(plate + part, ids[:1], "删除零件")
        with self.assertRaises(ValueError):
            edit(plate + part, ids, "沿Y移动-6毫米")
        with self.assertRaises(ValueError):
            edit(plate + part, list(range(24)), "融合零件")
        from fdm.validators.spatial import screen_solids

        body = plate + part
        data = dict(vertices=body.vertices.astype("<f4"), faces=body.faces)
        out, _, _ = modify(data, ids, "每单位1毫米，删除零件")
        report = screen_solids(
            data, out, dict(target_max_dimension_mm=100, max_downward_area_ratio=0.001)
        )
        self.assertTrue(report["before"]["support_risk"])
        self.assertFalse(report["after"]["support_risk"])
        self.assertEqual(report["before"]["bodies"], 2)
        self.assertEqual(report["after"]["bodies"], 1)
        shifted = edit(plate + part, ids, "沿X移动3毫米")
        self.assertEqual(shifted[shifted[:, 1] > 3, 0].min(), -1)
        scaled = edit(plate + part, ids, "零件缩放至150%")
        self.assertEqual(scaled[:, 1].max(), 13)
        self.assertEqual(edit(plate + part, ids, "删除零件")[:, 1].max(), 3)
        part.apply_translation([0, -6, 0])
        self.assertEqual(edit(plate + part, list(range(24)), "融合零件")[:, 1].max(), 6)
        top = np.where(plate.face_normals[:, 1] > 0.99)[0].tolist()
        out = edit(plate, top, "顶边倒角1毫米")
        self.assertEqual(out[out[:, 1] == 3, 0].max(), 49)
        with self.assertRaises(ValueError):
            edit(plate, top, "顶边倒角6毫米")

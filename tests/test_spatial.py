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

    def attach(self, model, faces, text):
        project = self.runs.parent
        token = dialogue.conversation(project)["context_id"]
        selection = dict(model=model["id"], faces=faces)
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

    @skipUnless(all(find_spec(x) for x in ("manifold3d","trimesh","skimage","PIL")), "needs assembly")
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
        mesh = trimesh.creation.box([100,6,40])
        save_mesh(Path("source.glb"),mesh.vertices,mesh.faces)
        self.cmd("import",self.ident,"--run",parent.name,"generate","source.glb")
        ids=np.where(mesh.face_normals[:,1]>.99)[0].tolist()
        model=spatial.model(self.runs.parent,parent.name)
        for spacing in (99,60):
            token=self.attach(model,ids,f"每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距{spacing}毫米")
            if spacing==99:
                with self.assertRaises(ValueError):
                    spatial.preview(self.runs.parent,token)
                self.assertEqual(len(list(self.runs.iterdir())),1)
        proposal=spatial.preview(self.runs.parent,token)
        child=spatial.apply(Path.cwd(),self.ident,dict(context_id=token,confirmed=True,proposal=proposal["id"],request_id=uuid4().hex))
        vertices,faces=read_mesh(self.runs/child/"generate/source.glb")
        actual=trimesh.Trimesh(vertices,faces)
        self.assertTrue(actual.is_volume)
        self.assertEqual(actual.euler_number,-2)
        self.assertAlmostEqual(actual.extents[1],7)

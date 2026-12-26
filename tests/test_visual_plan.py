"""Synthetic registered views exercise the local path, not identity or physical fit."""

from unittest import TestCase, skipUnless
import test_candidates
from fdm.core import harness, candidates, dialogue
from fdm.core.project import create_run
from fdm.core.selection import load_surface, resolve


@skipUnless(test_candidates.EXTRAS, "needs reference extras")
class VisualPlan(TestCase):
    setUp = test_candidates.Candidates.setUp
    cmd = test_candidates.Candidates.cmd

    def plan(self, **options):
        params = dict(views=["front", "left"], min_iou=0.9, depth=0.1)
        params.update(options)
        return harness.plan(self.root, self.ident, params)

    def execute(self, p, confirmed=True):
        return harness.execute(self.root, self.ident, p, confirmed)

    def test_visual_stale(self):
        p = self.plan()
        with self.assertRaises(ValueError):
            self.execute(p, False)
        with self.assertRaises(ValueError):
            self.execute(dict(p, min_iou=0.1))
        (self.refs / "front.png").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.execute(p)
        self.assertEqual(candidates.inventory(self.project), [])

    def test_visual_retry(self):
        plan = self.plan()
        result = self.execute(plan)
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(
            [step["engine"] for step in result["trace"]], ["extrude", "hull"]
        )
        self.assertIn("left", result["trace"][0]["failed_views"])
        self.assertEqual(result["trace"][-1]["failed_views"], [])
        self.assertEqual(result, self.execute(plan))
        self.assertEqual(len(candidates.inventory(self.project)), 1)
        self.assertFalse(list((self.project / "runs").iterdir()))
        run = create_run(self.root, self.ident, candidate_id=result["id"])
        meta, _, _, data = load_surface(self.project, run.name)
        area = resolve(meta, dict(model=meta["id"], faces=[0]), data)
        self.assertEqual(set(area["reference_boxes"]), {"front", "left"})
        self.assertEqual(
            dialogue.context(self.root, self.project)["candidate_id"], result["id"]
        )

    def test_visual_blocked(self):
        from PIL import Image

        im = Image.open(self.refs / "left.png")
        im.crop((0, 48, 96, 96)).resize((96, 96)).save(self.refs / "left.png")
        result = self.execute(self.plan(min_iou=0.99))
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(result["trace"][-1]["failed_views"])
        self.assertEqual(candidates.inventory(self.project), [])
        self.assertFalse(list((self.project / "runs").iterdir()))
        self.assertIn("visual_failure", dialogue.context(self.root, self.project))

    def test_visual_paint_and_selected_revision(self):
        from uuid import uuid4
        from PIL import Image, ImageDraw
        from fdm.core import spatial

        for side in ("front", "left"):
            file = self.refs / (side + ".png")
            with Image.open(file) as image:
                ImageDraw.Draw(image).rectangle((39, 15, 56, 32), fill="black")
                image.save(file)
        result = self.execute(self.plan(palette=["#FFFFFF", "#000000"]))
        self.assertGreater(result["paint"]["corrected_faces"], 0)
        run = create_run(self.root, self.ident, candidate_id=result["id"])
        meta, _, _, data = load_surface(self.project, run.name)
        with self.assertRaises(ValueError):
            candidates.create(
                self.root, self.ident, engine="smooth", parent=result["id"], top=30
            )
        first = data["slots"].index(1)
        token = dialogue.conversation(self.project)["context_id"]
        dialogue.send(
            self.root,
            self.ident,
            uuid4().hex,
            token,
            "这里改成黑色",
            dict(model=meta["id"], faces=[first]),
        )
        ctx = dialogue.context(self.root, self.project)
        self.assertEqual(ctx["current_selection"]["selected_slots"], {"1": 1})
        token = ctx["context_id"]
        proposal = spatial.preview(self.project, token)
        child = spatial.apply(
            self.root,
            self.ident,
            dict(
                context_id=token,
                confirmed=True,
                proposal=proposal["id"],
                request_id=uuid4().hex,
            ),
        )
        updated = load_surface(self.project, child)[3]
        data["slots"][first] = 2
        self.assertEqual(data["slots"], updated["slots"])
        self.assertEqual(data["vertices"].tobytes(), updated["vertices"].tobytes())

    @skipUnless(
        __import__("importlib").util.find_spec("manifold3d"), "needs assembly extras"
    )
    def test_hybrid_base(self):
        base = dict(width=92, depth=50, height=5, pitch=78, diameter=4, frame=100)
        with self.assertRaises(ValueError):
            self.plan(base=dict(base, pitch=91))
        blocked = self.execute(self.plan(base=dict(base, pitch=40)))
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("mount_failure", blocked["trace"][-1])
        self.assertFalse(candidates.inventory(self.project))
        p = self.plan(base=base)
        self.assertEqual(p["workflow"], "hybrid")
        result = self.execute(p)
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["base"]["connected"])
        self.assertIsNone(dialogue.context(self.root, self.project)["visual_failure"])
        self.assertGreater(result["base"]["joint_mm3"], 0)
        self.assertEqual(result["base"]["holes"], 2)
        run = create_run(self.root, self.ident, candidate_id=result["id"])
        from fdm.core.runtime import load_run

        _, _, pipe = load_run(self.project, run.name)
        self.assertAlmostEqual(
            pipe["stages"]["analyze"]["manufacturability"]["target_max_dimension_mm"],
            result["base"]["size_mm"],
        )

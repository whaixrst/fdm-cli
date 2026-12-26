from pathlib import Path
from importlib.util import find_spec
from unittest import TestCase, skipUnless
import test_cad
from fdm.core import harness

BRIEF = "设计非圆行星齿轮玩具，直径110mm，蓝黄双色，一体打印"


class Planetary(TestCase):
    cmd = test_cad.Reducer.cmd

    def setUp(self):
        test_cad.Reducer.setUp(self)
        self.root = Path.cwd()
        self.cmd("new", "gears", "--text-kind", "planetary", "--brief", BRIEF)
        self.ident = "misc/gears"
        self.project = self.root / "projects" / self.ident

    def test_plan_safety(self):
        for args in [
            dict(bed=[90] * 3),
            dict(bed=[150] * 3, gap=0),
            dict(bed=[150] * 3, program={"teeth": 0}),
        ]:
            with self.assertRaises(ValueError):
                harness.plan(self.root, self.ident, args)
        plan = harness.plan(self.root, self.ident, dict(bed=[200] * 3))
        self.assertEqual(plan["goal"]["diameter"], 110)
        with self.assertRaises(ValueError):
            harness.execute(self.root, self.ident, dict(plan, checks=[]), True)
        self.assertFalse(list((self.project / "runs").iterdir()))

    @skipUnless(
        all(find_spec(m) for m in ("trimesh", "manifold3d")), "requires assembly"
    )
    def test_motion_repair(self):
        plan = harness.plan(
            self.root,
            self.ident,
            dict(bed=[200] * 3, program=dict(teeth=15, offset=0.03)),
        )
        result = harness.execute(self.root, self.ident, plan, True)
        self.assertIn("clearance", result["trace"][0]["failed"])
        self.assertEqual(
            result["status"], "awaiting_review", str(result["trace"])[:900]
        )
        row = result["trace"][-1]
        self.assertTrue(row["checks"]["motion"])
        self.assertGreaterEqual(row["samples"], 360)
        self.assertIsNone(row["physical_test"])
        self.assertTrue(row["checks"]["retention"])
        self.assertTrue(row["checks"]["bearing_gap"])
        self.assertEqual(len(row["bearings"]), 5)
        folder, _ = harness.evidence(self.project, result["run_id"])
        self.assertTrue((folder / "body.3mf").is_file())
        from fdm.core import selection, dialogue
        from fdm.core.runtime import load_run
        from fdm.validators.frozen_evidence import verify_frozen_evidence

        context = dialogue.context(self.root, self.project)
        self.assertEqual(context["guidance"]["phase"], "verification")
        self.assertFalse(context["guidance"]["authorized"])
        meta, _, _, data = selection.load_surface(self.project, result["run_id"])
        self.assertEqual(len(meta["parts"]), 6)
        self.assertEqual(
            len(
                selection.resolve(meta, dict(model=meta["id"], faces=[0]), data)[
                    "parts"
                ]
            ),
            1,
        )
        with self.assertRaisesRegex(ValueError, "同一零件"):
            selection.resolve(meta,dict(model=meta["id"],faces=[0],protected=[1]),data)
        run, manifest, pipe = load_run(self.project, result["run_id"])
        verify_frozen_evidence(run, manifest, pipe)
        from uuid import uuid4

        dialogue.send(
            self.root,
            self.ident,
            uuid4().hex,
            context["context_id"],
            "这个零件改成红色",
            dict(model=meta["id"], faces=[0]),
        )
        paint = harness.plan(self.root, self.ident, dict(paint_selection="#CC0033"))
        self.assertEqual(len(paint["paint"]["parts"]), 1)
        new = harness.execute(self.root, self.ident, paint, True)
        self.assertNotEqual(new["run_id"], result["run_id"])
        self.assertEqual(
            new["trace"][-1]["hashes"]["body.stl"], row["hashes"]["body.stl"]
        )
        self.assertNotEqual(
            new["trace"][-1]["hashes"]["body.3mf"], row["hashes"]["body.3mf"]
        )
        (folder / "body.3mf").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            verify_frozen_evidence(run, manifest, pipe)
        with self.assertRaises(ValueError):
            harness.evidence(self.project, result["run_id"])

    def test_reject_incomplete_bearing_evidence(self):
        from fdm.validators.motion import validate_report
        from fdm.core import planetary

        goal = harness.plan(self.root, self.ident, dict(bed=[200] * 3))["goal"]
        bearings = {
            name: dict(gap_mm=0.34, stop_overlap_mm3=[1, 2]) for name in planetary.PARTS
        }
        report = dict(
            samples=planetary.SAMPLES,
            checks={k: True for k in planetary.requirements(goal)},
            collisions=0,
            under_gap=0,
            out_of_reach=0,
            bearings=bearings,
            bridge_span_mm=23,
        )
        validate_report(goal, report)
        for patch in [
            dict(bearings={}),
            dict(bridge_span_mm=None),
            dict(under_gap=False),
            dict(bearings=dict(bearings, sun=dict(bearings["sun"], gap_mm=0.2))),
            dict(
                bearings=dict(bearings, sun=dict(bearings["sun"], gap_mm=float("nan")))
            ),
            dict(
                bearings=dict(
                    bearings, ring=dict(bearings["ring"], stop_overlap_mm3=[1])
                )
            ),
            dict(
                bearings=dict(
                    bearings, ring=dict(bearings["ring"], stop_overlap_mm3=[0, 2])
                )
            ),
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate_report(goal, dict(report, **patch))

    def test_five_routes_guide_without_execution(self):
        from fdm.core import capabilities, dialogue

        context = dialogue.context(self.root, self.project)
        self.assertEqual(context["guidance"]["action"], "plan_design")
        self.assertEqual(context["guidance"]["workflow"], "parametric")
        self.assertEqual(
            [t["id"] for t in context["design_tools"]],
            ["gear.envelope", "gear.carrier", "gear.color", "gear.motion"],
        )
        for route, workflow in [
            ("hybrid", "hybrid"),
            ("reconstruction", "generative"),
            ("recolor", "colorization"),
        ]:
            self.cmd("new", route, "--route", route)
            self.cmd("new-run", "misc/" + route)
            state = dialogue.context(self.root, self.project.parent / route)
            self.assertEqual(state["guidance"]["workflow"], workflow)
            self.assertTrue(state["guidance"]["missing"])
            self.assertFalse(state["guidance"]["authorized"])
        info = capabilities.guidance(
            {},
            dict(
                active_run="r",
                progress={},
                next=dict(stage="split", action="execute_pending_stage"),
            ),
            dict(assembly_base={"stage": "generate"}),
            dict(stages={"split": {"kind": "assembly"}}),
        )
        self.assertEqual(info["workflow"], "modification")
        self.assertEqual(info["adapter"], "assembly")
        self.assertFalse(info["authorized"])

    def test_captive_goal_and_limits(self):
        plan = harness.plan(self.root, self.ident, dict(bed=[200] * 3))
        self.assertTrue(plan["goal"]["carrier"])
        self.assertIn("retention", plan["checks"])
        self.assertEqual(plan["goal"]["height"], 8)
        for extra in [
            dict(height=5),
            dict(carrier="yes"),
            dict(colors={"unknown": "#000000"}),
        ]:
            with self.assertRaises(ValueError):
                harness.plan(self.root, self.ident, dict(bed=[200] * 3, **extra))
        free = harness.plan(self.root, self.ident, dict(bed=[200] * 3, carrier=False))
        self.assertNotIn("retention", free["checks"])

    def test_redesign_requires_new_confirmation(self):
        from unittest.mock import patch
        from fdm.core import dialogue
        from uuid import uuid4
        import json

        old = harness.plan(
            self.root,
            self.ident,
            dict(bed=[180] * 3, attempts=1, program={"teeth": 15, "offset": 0.04}),
        )
        with (
            patch.object(
                harness.capabilities, "check", return_value=dict(available=True)
            ),
            patch.object(
                harness,
                "attempt",
                return_value=dict(
                    failed=["clearance"], program=old["program"], under_gap=50
                ),
            ),
        ):
            blocked = harness.execute(self.root, self.ident, old, True)
        key = blocked["diagnosis_id"]
        with self.assertRaises(ValueError):
            harness.plan(
                self.root,
                self.ident,
                dict(
                    revision_of=key, diameter=123, program={"teeth": 15, "offset": 0.4}
                ),
            )
        with (
            patch.object(harness.assistant, "settings", return_value={"model": "test"}),
            patch.object(
                harness.assistant,
                "_json",
                side_effect=[
                    dict(models=[dict(name="test")]),
                    dict(
                        done=True, message=dict(content=json.dumps(dict(offset=0.38)))
                    ),
                ],
            ) as request,
        ):
            new = harness.plan(self.root, self.ident, dict(revision_of=key, local=True))
            self.assertIn("under_gap", str(request.call_args))
        self.assertEqual(new["goal"], old["goal"])
        self.assertEqual(new["planner"], "ollama/test")
        self.assertEqual(new["program"]["offset"], 0.38)
        self.assertNotEqual(new["id"], old["id"])
        self.assertFalse(list((self.project / "runs").iterdir()))
        dialogue.send(
            self.root, self.ident, uuid4().hex, old["context_id"], "我要换一个直径"
        )
        with self.assertRaises(ValueError):
            harness.execute(self.root, self.ident, new, True)
        with self.assertRaises(ValueError):
            harness.plan(
                self.root, self.ident, dict(revision_of=key, program=new["program"])
            )

    @skipUnless(find_spec("trimesh"), "requires assembly")
    def test_handoff_rejects_reordered_geometry(self):
        from fdm.core.gear_handoff import matching_slots
        import trimesh
        import numpy as np

        a = trimesh.creation.box()
        b = a.copy().apply_translation([2, 0, 0])
        combined = trimesh.util.concatenate([a, b])
        colors = ["#FFFFFF", "#000000"]

        def assign(faces, slots=colors):
            return matching_slots(
                dict(a=a, b=b),
                dict(zip("ab", colors)),
                combined.vertices + [0, 0, -4],
                faces,
                slots,
            )

        self.assertEqual(assign(combined.faces), [1] * 12 + [2] * 12)
        with self.assertRaises(ValueError):
            assign(combined.faces[::-1])
        with self.assertRaises(ValueError):
            assign(combined.faces, [colors[0]] * 2)
        with self.assertRaises(ValueError):
            assign(np.roll(combined.faces, 1, axis=1))

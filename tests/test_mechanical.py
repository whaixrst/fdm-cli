"""Generic numeric programs, including a deliberately obstructed revolute joint."""

from copy import deepcopy
from pathlib import Path
from unittest import TestCase, skipUnless
from importlib.util import find_spec
from uuid import uuid4

import test_cad
from fdm.core import harness, dialogue


def sample():
    goal = dict(
        bed=[150, 150, 150],
        bounds=[[-8, -8, 0, 60, 16, 11], [-8, -8, 6, 50, 16, 4]],
        probes=[
            ["pin", 0, 0, 0, 5, 2, 6],
            ["hole", 0, 46, 0, 0, 2, 5],
            ["hole", 1, 0, 0, 6, 2.4, 4],
        ],
        rotation=[1, 0, 0, 90, 0.3],
    )
    program = [
        [
            ["box", -8, -8, 0, 60, 16, 5],
            ["cylinder", 0, 0, 4, 2, 7],
            ["bore", 46, 0, -1, 2, 7],
            ["box", 20, -2, 4, 4, 4, 4],
        ],
        [["box", -8, -8, 6, 50, 16, 4], ["bore", 0, 0, 5, 2.4, 6]],
    ]
    return dict(goal=goal, program=program)


class Mechanical(TestCase):
    cmd = test_cad.Reducer.cmd

    def setUp(self):
        test_cad.Reducer.setUp(self)
        self.cmd(
            "new",
            "joint",
            "--text-kind",
            "mechanical",
            "--brief",
            "设计带转轴和安装孔的折叠支架",
        )
        self.root = Path.cwd()
        self.ident = "misc/joint"
        self.project = self.root / "projects" / self.ident

    def plan(self, **args):
        return harness.plan(self.root, self.ident, args)

    def execute(self, plan, confirmed=True):
        return harness.execute(self.root, self.ident, plan, confirmed)

    def test_invalid_or_stale(self):
        params = sample()
        p = self.plan(**params)
        with self.assertRaises(ValueError):
            self.execute(p, False)
        for op in [["shell", "cmd"], ["box", 0, 0, 0, 1, 1, float("nan")]]:
            invalid = deepcopy(params)
            invalid["program"][0].append(op)
            with self.assertRaises(ValueError):
                self.plan(**invalid)
        dialogue.send(
            self.root, self.ident, uuid4().hex, p["context_id"], "改为旋转120度"
        )
        with self.assertRaises(ValueError):
            self.execute(p)
        self.assertFalse(list((self.project / "runs").iterdir()))

    @skipUnless(find_spec("cadquery") and find_spec("trimesh"), "needs CAD")
    def test_repair(self):
        params = sample()
        fixed = deepcopy(params["program"])
        fixed[0].pop()
        p = self.plan(**params, repairs=[dict(on="motion", program=fixed)])
        result = self.execute(p)
        self.assertIn("motion", result["trace"][0]["failed"])
        self.assertEqual(result["trace"][-1]["failed"], [])
        self.assertEqual(result["status"], "awaiting_review")
        self.assertEqual(self.execute(p)["run_id"], result["run_id"])

        from fdm.core.mechanical import validate_report

        for field, value in (
            ("bounds", []),
            ("minimum_mm", float("nan")),
            ("samples", 2),
            ("probes", []),
            ("checks", {"motion": True}),
        ):
            with self.assertRaises(ValueError):
                validate_report(
                    params["goal"], dict(result["trace"][-1], **{field: value})
                )
        context = dialogue.context(self.root, self.project)
        self.assertEqual(context["design_inputs"]["program"], fixed)
        dialogue.send(
            self.root, self.ident, uuid4().hex, context["context_id"], "加大转动角度"
        )
        params["goal"]["rotation"][3] = 120
        revised = self.plan(goal=params["goal"], program=fixed)
        self.assertEqual(revised["dependencies"]["reusable_instructions"], [0, 1])
        self.assertEqual(revised["dependencies"]["changed_constraints"], ["rotation"])
        self.assertIn("slice", revised["dependencies"]["recheck"])
        folder, _ = harness.evidence(self.project, result["run_id"])
        (folder / "body.step").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.execute(revised)

    def test_control(self):
        from unittest.mock import patch

        p = self.plan(**sample())
        harness.control(self.root, self.ident, p["id"], "pause")
        with self.assertRaisesRegex(ValueError, "暂停"):
            self.execute(p)
        harness.control(self.root, self.ident, p["id"], "resume")
        self.assertEqual(harness.external(self.project), p)

        def cancel(*args):
            harness.control(self.root, self.ident, p["id"], "cancel")
            return dict(failed=["motion"])

        with (
            patch.object(harness, "attempt", side_effect=cancel),
            patch.object(
                harness.capabilities, "check", return_value={"available": True}
            ),
            self.assertRaisesRegex(ValueError, "撤销"),
        ):
            self.execute(p)
        with self.assertRaises(ValueError):
            harness.control(self.root, self.ident, p["id"], "resume")
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_budget_and_revision(self):
        from unittest.mock import patch

        params = sample()
        with self.assertRaises(ValueError):
            self.plan(**params, repairs=[{}] * 3)
        plan = self.plan(**params)
        with (
            patch.object(
                harness,
                "attempt",
                return_value=dict(program=params["program"], failed=["motion"]),
            ) as worker,
            patch.object(
                harness.capabilities, "check", return_value={"available": True}
            ),
        ):
            result = self.execute(plan)
            self.assertEqual(worker.call_count, 1)
        self.assertEqual(result["status"], "blocked")
        with self.assertRaises(ValueError):
            self.execute(plan)
        params["revision_of"] = result["diagnosis_id"]
        with self.assertRaises(ValueError):
            self.plan(**params)
        params["program"][0].pop()
        self.plan(**params)
        params["goal"]["rotation"][-1] = 0.05
        with self.assertRaises(ValueError):
            self.plan(**params)
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_tool_selection_and_missing_dependency(self):
        from unittest.mock import patch

        params = sample()
        del params["goal"]["rotation"]
        plan = self.plan(**params)
        self.assertEqual(plan["actions"], ["csg.build", "csg.measure"])
        with (
            patch.object(
                harness.capabilities, "check", return_value={"available": False}
            ),
            self.assertRaisesRegex(ValueError, "csg.build"),
        ):
            self.execute(plan)
        self.assertFalse(list((self.project / "runs").iterdir()))

    @skipUnless(find_spec("cadquery") and find_spec("trimesh"), "needs CAD")
    def test_slide_and_snap_interference(self):
        goal = dict(
            bed=[100] * 3,
            bounds=[[0, 0, 0, 12, 4, 3], [0, 0, 4, 2, 4, 2]],
            probes=[],
            slide=[1, 10, 0, 0, 0.4],
        )
        program = [[["box", 0, 0, 0, 12, 4, 3]], [["box", 0, 0, 4, 2, 4, 2]]]
        from fdm.core import mechanical
        from fdm.validators.mechanical import translate

        mechanical.validate(goal, program)
        mechanical.build(self.root, program)
        self.assertTrue(translate(self.root, goal)["passed"])
        goal["bounds"][0][-1] = 4.25
        program[0].append(["box", 5, 1, 2, 1, 2, 2.25])
        mechanical.build(self.root, program)
        self.assertFalse(translate(self.root, goal)["passed"])
        goal["snap"] = [0, 0.45, 0.55]
        result = self.execute(self.plan(goal=goal, program=program))
        self.assertEqual(result["status"], "awaiting_review")
        self.assertAlmostEqual(result["trace"][0]["translation"]["peak_mm3"], 0.5)
        goal["snap"] = [0, 0.01, 0.1]
        self.assertFalse(translate(self.root, goal)["passed"])

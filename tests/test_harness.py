import json
from pathlib import Path
from importlib.util import find_spec
from unittest.mock import patch
from unittest import TestCase, skipUnless
from uuid import uuid4
import test_cad
from fdm.core import harness, dialogue, capabilities

BRIEF = "帮我设计一个具有两个隔层的桌面收纳盒，外部宽度180毫米，适合我的打印机。"


class Harness(TestCase):
    cmd = test_cad.Reducer.cmd

    def setUp(self):
        test_cad.Reducer.setUp(self)
        self.cmd("new", "box", "--text-kind", "organizer", "--brief", BRIEF)
        self.ident = "misc/box"
        self.root = Path.cwd()
        self.project = self.root / "projects" / self.ident
        self.params = dict(bed=[220, 220, 250])

    def plan(self, **kwargs):
        return harness.plan(self.root, self.ident, dict(self.params, **kwargs))

    @skipUnless(find_spec("cadquery") and find_spec("trimesh"), "requires cad")
    def test_design_release_includes_original_geometry(self):
        from fdm.core import common as C
        from fdm.validators.frozen_evidence import verify_frozen_evidence

        for bad in (None, dict(material="PLA", color_hex="red")):
            with self.assertRaises(ValueError):
                self.plan(body_filament=bad)
        plan = self.plan(body_filament=dict(material="PLA", color_hex="#C45A4B"))
        ident = harness.execute(self.root, self.ident, plan, True)["run_id"]
        run = self.project / "runs" / ident
        manifest = C.load(run / "manifest.json")
        pipe = C.load(run / "pipeline.snapshot.json")
        evidence = verify_frozen_evidence(run, manifest, pipe)
        self.assertEqual(
            {item["path"] for item in evidence if item["path"].startswith("agent/")},
            {"agent/" + name for name in harness.FILES},
        )
        self.assertEqual(
            pipe["stages"]["parts"]["filaments"]["body"], plan["body_filament"]
        )
        for f in [
            run / "generate/source.glb",
            *(run / "agent" / k for k in harness.FILES),
        ]:
            raw = f.read_bytes()
            try:
                f.write_bytes(raw + b"!")
                with self.assertRaises(ValueError):
                    verify_frozen_evidence(run, manifest, pipe)
            finally:
                f.write_bytes(raw)

    def test_deny_without_authorization(self):
        for args in [
            dict(bed=None),
            dict(bed=[170, 200, 250]),
            dict(program=[["shell", "ls"]]),
            dict(attempts=7),
        ]:
            with self.assertRaises(ValueError):
                self.plan(**args)
        plan = self.plan()
        self.assertEqual(plan["goal"]["width"], 180)
        self.assertEqual(plan["goal"]["cells"], 2)
        with self.assertRaises(ValueError):
            harness.execute(self.root, self.ident, plan, False)
        dialogue.send(
            self.root, self.ident, uuid4().hex, plan["context_id"], "改成三个隔层"
        )
        with self.assertRaises(ValueError):
            harness.execute(self.root, self.ident, plan, True)
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_concurrent_confirmation_cannot_launch_worker(self):
        from fdm.core.runtime import WorkspaceLocked, lock

        plan = self.plan()
        with lock(self.project / "harness"), patch.object(harness, "attempt") as worker:
            with self.assertRaises(WorkspaceLocked):
                harness.execute(self.root, self.ident, plan, True)
            worker.assert_not_called()
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_timeout_does_not_publish(self):
        plan = self.plan()
        with (
            patch.object(capabilities, "check", return_value={"available": True}),
            patch.object(
                harness.subprocess,
                "run",
                side_effect=harness.subprocess.TimeoutExpired("worker", 90),
            ) as worker,
        ):
            with self.assertRaisesRegex(ValueError, "时间上限"):
                harness.execute(self.root, self.ident, plan, True)
            worker.assert_called_once()
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_discovery(self):
        self.assertEqual(len(capabilities.workflows()), 5)
        self.assertEqual(len(capabilities.workflows()["parametric"]), 7)
        self.assertEqual(capabilities.describe("cad")["permission"], "pipeline")
        with self.assertRaises(ValueError):
            capabilities.invoke("command", "design", lambda: self.fail())
        self.assertIn(
            "dependencies", json.loads(self.cmd("capability", "check", "solid.build"))
        )

    def test_local_plan_has_no_execution_authority(self):
        program = self.plan()["program"]
        reply = dict(done=True, message=dict(content=json.dumps(dict(program=program))))
        with (
            patch.object(harness.assistant, "settings", return_value={"model": "demo"}),
            patch.object(
                harness.assistant,
                "_json",
                side_effect=[dict(models=[dict(name="demo")]), reply],
            ),
        ):
            plan = self.plan(local=True)
        self.assertEqual(plan["planner"], "ollama/demo")
        self.assertFalse(list((self.project / "runs").iterdir()))

    def test_unknown_evidence_and_exhausted_budget(self):
        plan = self.plan(attempts=1)
        with (
            patch.object(
                harness.subprocess,
                "run",
                return_value=type("Result", (), dict(returncode=0))(),
            ),
            patch.object(harness.C, "load", return_value=dict(checks={"valid": True})),
        ):
            with self.assertRaises(ValueError):
                harness.attempt(self.root, plan["goal"], plan["program"], 2)
        with (
            patch.object(capabilities, "check", return_value={"available": True}),
            patch.object(
                harness,
                "attempt",
                return_value=dict(failed=["cells"], program=plan["program"]),
            ) as worker,
        ):
            self.assertEqual(
                harness.execute(self.root, self.ident, plan, True)["status"], "blocked"
            )
            worker.assert_called_once()
        self.assertFalse(list((self.project / "runs").iterdir()))

    @skipUnless(find_spec("cadquery") and find_spec("trimesh"), "Requires CAD and mesh")
    def test_repair_then_human_review(self):
        program = self.plan()["program"][:-1]
        plan = self.plan(program=program)
        result = harness.execute(self.root, self.ident, plan, True)
        self.assertEqual(result, harness.execute(self.root, self.ident, plan, True))
        run = self.project / "runs" / result["run_id"]
        manifest = json.loads((run / "manifest.json").read_text())
        from fdm.core.pipeline_refresh import _pipeline_for_refresh

        pipeline = _pipeline_for_refresh(self.root, self.project, run, manifest)
        self.assertEqual(
            pipeline["stages"]["analyze"]["manufacturability"][
                "target_max_dimension_mm"
            ],
            180,
        )
        self.assertTrue(harness.evidence(self.project, run.name)[0].is_dir())
        self.assertEqual(manifest["stages"]["generate"]["status"], "awaiting_review")
        self.assertEqual([a["checks"]["cells"] for a in result["trace"]], [False, True])
        self.assertEqual(result["trace"][-1]["size_mm"], [180, 100, 60])
        (run / "generate/source.glb").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            harness.execute(self.root, self.ident, plan, True)

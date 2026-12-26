import json
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from uuid import uuid4
from unittest.mock import patch
import test_pipeline_v3
from fdm.core import dialogue, harness
from fdm.core.runtime import load_run


class Delivery(TestCase):
    cmd = test_pipeline_v3.PipelineV3.cmd
    setUp = test_pipeline_v3.PipelineV3.setUp
    tearDown = test_pipeline_v3.PipelineV3.tearDown
    new_run = test_pipeline_v3.PipelineV3.new_run
    approve_source = test_pipeline_v3.PipelineV3.approve_source

    def test_archive_and_tamper(self):
        from fdm.core.delivery import inspect

        run = self.new_run()
        self.approve_source(run)
        self.cmd("resume", "testing/sample", "--run", run.name)
        pending = inspect(self.root, self.project, run.name)
        self.assertFalse(pending["gate"]["ok"])
        self.assertFalse(pending["manufacturing"])
        self.cmd(
            "approve",
            "testing/sample",
            "--run",
            run.name,
            "review",
            "--by",
            "tester",
            "--note",
            "Reviewed",
            "--review-text",
            "Checked",
        )
        actual = json.loads(self.cmd("delivery", "testing/sample", "--run", run.name))
        self.assertTrue(actual["gate"]["ok"])
        self.assertFalse(actual["manufacturing"])
        self.assertNotEqual(pending["baseline"], actual["baseline"])
        (run / "generate/source.json").write_text("{}")
        with self.assertRaises(ValueError):
            inspect(self.root, self.project, run.name)

    def test_feedback_stale_or_empty(self):
        from fdm.core.delivery import inspect, feedback

        run = self.new_run()
        self.approve_source(run)
        r = inspect(self.root, self.project, run.name)
        item = dict(
            request_id=uuid4().hex,
            context_id=r["context_id"],
            baseline=r["baseline"],
            fit="tight",
            note="齿轮偏紧",
            printer="P3C",
            material="PLA",
            nozzle=0.4,
            layer=0.2,
        )
        for change in [
            dict(layer=False),
            dict(nozzle=0),
            dict(printer=""),
            dict(baseline="bad"),
            dict(grams=-1),
        ]:
            with self.assertRaises(ValueError):
                feedback(self.root, self.project, run.name, dict(item, **change))
        self.new_run()
        with self.assertRaises(ValueError):
            feedback(self.root, self.project, run.name, item)
        self.assertFalse(dialogue.conversation(self.project)["messages"])

    @skipUnless(find_spec("manifold3d") and find_spec("trimesh"), "requires assembly")
    def test_gear_trial_plan(self):
        from fdm.core.delivery import inspect, feedback, diagnose

        self.cmd(
            "new",
            "gear",
            "--text-kind",
            "planetary",
            "--brief",
            "非圆行星齿轮，直径110毫米，一体打印",
        )
        ident = "misc/gear"
        p = self.project.parents[1] / ident
        plan = harness.plan(self.root, ident, dict(bed=[180] * 3))
        run = harness.execute(self.root, ident, plan, True)["run_id"]
        result = inspect(self.root, p, run)
        self.assertEqual(result["screen"]["up"], "+Z")
        self.assertEqual(len(result["screen"]["orientations"]), 6)
        self.assertTrue(
            result["screen"]["wall_samples"] or result["screen"]["warnings"]
        )
        self.assertFalse(result["manufacturing"])
        with self.assertRaises(ValueError):
            diagnose(self.root, p, run, result["baseline"], False)
        item = dict(
            request_id=uuid4().hex,
            context_id=result["context_id"],
            baseline=result["baseline"],
            fit="tight",
            note="转动偏紧，齿面有摩擦",
            printer="P3C",
            material="PLA",
            nozzle=0.4,
            layer=0.2,
            grams=31,
            time_min=63,
        )
        row = feedback(self.root, p, run, item)
        self.assertEqual(feedback(self.root, p, run, item), row)
        with self.assertRaises(ValueError):
            feedback(self.root, p, run, dict(item, grams=22))
        self.assertFalse(inspect(self.root, p, run)["physical_print_verified"])
        self.assertEqual(
            dialogue.context(self.root, p)["print_feedback"]["fit"], "tight"
        )
        from fdm.core import assistant

        with patch.object(
            assistant,
            "_json",
            side_effect=[
                dict(models=[dict(name="test")]),
                dict(
                    done=True,
                    message=dict(
                        content=json.dumps(dict(action="answer", text="请复测间隙"))
                    ),
                ),
            ],
        ) as http:
            assistant.infer(dict(model="test"), dialogue.context(self.root, p), False)
            body = json.loads(http.call_args.args[2]["messages"][1]["content"])
            self.assertEqual(body["print_feedback"]["design_goal"]["gap"], 0.3)
            self.assertEqual(body["print_feedback"]["observation"]["grams"], 31)
            self.assertNotIn("artifacts", body["print_feedback"])
        proposal = harness.plan(self.root, ident, dict(trial_id=row["id"]))
        self.assertEqual(proposal["goal"], dict(plan["goal"], gap=0.35))
        self.assertEqual(
            load_run(p, run)[1]["stages"]["generate"]["status"], "awaiting_review"
        )
        self.assertEqual(len(list((p / "runs").iterdir())), 1)
        # Settings introduced after the trial invalidate its previous baseline.
        changed = dict(bed_mm=[180] * 3, nozzle=0.4, executable=None)
        with patch("fdm.slicing.preflight.settings", return_value=(changed, {}, None)):
            with self.assertRaisesRegex(ValueError, "配置已变化"):
                harness.execute(self.root, ident, proposal, True)
        dialogue.send(self.root, ident, uuid4().hex, proposal["context_id"], "不要修改")
        with self.assertRaises(ValueError):
            harness.execute(self.root, ident, proposal, True)

    def test_common_views(self):
        from fdm.core.delivery import inspect

        for route in ("reconstruction", "hybrid", "recolor", "parametric"):
            with self.subTest(route=route):
                self.cmd("new", route, "--route", route)
                self.cmd("new-run", "misc/" + route)
                p = self.project.parents[1] / "misc" / route
                run = next((p / "runs").iterdir())
                result = inspect(self.root, p, run.name)
                self.assertEqual(result["route"], route)
                self.assertFalse(result["manufacturing"])
                self.assertFalse(result["files"])

    def test_sliced_plate_mismatch(self):
        from fdm.slicing.preflight import slice_summary
        import test_slicing_audit
        from zipfile import ZipFile

        model = self.root / "plate.3mf"
        settings = dict(
            printer_model="Sample",
            printer_settings_id="Machine",
            print_settings_id="Test",
            layer_height="0.2",
            nozzle_diameter=["0.4"],
            filament_type=["PLA"],
            filament_colour=["#00DDFF"],
            filament_settings_id=["PLA"],
        )
        for index, color in [(1, "#00DDFF"), (2, "#00DDFF"), (1, "#FF0000")]:
            test_slicing_audit.make_3mf(model)
            with ZipFile(model, "a") as z:
                z.writestr("Metadata/project_settings.config", json.dumps(settings))
                z.writestr(
                    "Metadata/slice_info.config",
                    f'<config><plate><metadata key="index" value="{index}"/><metadata key="outside" value="false"/><metadata key="weight" value="11"/><metadata key="prediction" value="512"/><filament id="1" type="PLA" color="{color}" used_g="11" used_for_object="true"/></plate></config>',
                )
            if index == 1 and color == "#00DDFF":
                self.assertEqual(slice_summary(model)["total_g"], 11)
            else:
                with self.assertRaises(ValueError):
                    slice_summary(model)

    def test_diagnostic_never_overwrites_a_newer_baseline(self):
        from fdm.core import delivery

        sample = dict(
            printer=dict(printer_model="Test", nozzle_diameter_mm=[0.4]),
            layer_mm=0.2,
            plates=[dict(materials=[dict(material="PLA")])],
        )
        value = dict(
            can_diagnose=True,
            baseline="d" * 64,
            diagnostic=None,
            screen=dict(transform=[]),
            profile=dict(printer="Test", nozzle=0.4, layer=0.2, material="PLA"),
        )
        with (
            patch.object(delivery, "_snapshot", return_value=(value, None, {}, None)),
            patch.object(
                delivery.preflight, "slice_copy", return_value=sample
            ) as worker,
            patch.object(delivery, "inspect", return_value=dict(baseline="e" * 64)),
        ):
            for baseline, confirmed in [(value["baseline"], False), ("old", True)]:
                with self.assertRaises(ValueError):
                    delivery.diagnose(
                        self.root, self.project, "example", baseline, confirmed
                    )
            worker.assert_not_called()
            with self.assertRaisesRegex(ValueError, "结果已丢弃"):
                delivery.diagnose(
                    self.root, self.project, "example", value["baseline"], True
                )
            self.assertFalse(
                list((self.project / "session/diagnostics").glob("*.json"))
            )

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

    def test_experiment_rejects_wrong_process_and_replaced_archive(self):
        from fdm.slicing.experiment import verify, check_archive
        from fdm.core.artifact import sha

        profile = dict(
            printer="Test", nozzle=0.4, material="PLA", layer=0.2, support=False
        )
        row = dict(
            printer=dict(printer_model="Test", nozzle_diameter_mm=[0.4]),
            layer_mm=0.2,
            plates=[dict(materials=[dict(material="PLA")])],
            support=False,
            pattern="grid",
        )
        verify(row, profile, "grid")
        for change in [dict(support=True), dict(pattern="gyroid"), dict(layer_mm=0.3)]:
            with self.assertRaises(ValueError):
                verify(dict(row, **change), profile, "grid")
        archive = self.root / "archive.3mf"
        archive.write_bytes(b"original")
        digest = sha(archive)
        archive.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            check_archive(archive, digest)

    def test_toolpath_excludes_retractions_and_z_hops(self):
        from io import BytesIO
        from fdm.slicing.experiment import layers

        gcode = b"M83\nG1 X0 Y0 Z0.2\n; FEATURE: Support\nG1 X5 E1\nG1 Z1\nG1 X6 E-1\nT1\nG1 Z0.4\n; FEATURE: Bridge\nG1 Y7 E1\n"
        rows = layers(BytesIO(gcode), False)
        self.assertEqual([r["z"] for r in rows], [0.2, 0.4])
        self.assertEqual(rows[0]["segments"], [[0, 0, 5, 0, 0, "support"]])
        self.assertEqual(rows[1]["segments"], [[6, 0, 6, 7, 1, "bridge"]])

    @skipUnless(find_spec("manifold3d") and find_spec("trimesh"), "requires assembly")
    def test_preparation_respects_load_finish_and_joint(self):
        import trimesh
        from fdm.slicing.preflight import prepare, screen

        path = self.root / "test.stl"
        trimesh.creation.box(extents=[40, 30, 10]).export(path)
        value = screen(path, None, dict(bed=[50] * 3), None)
        choice = prepare(value, None, dict(load_axis="Z", finish_face="-Y"))
        self.assertEqual(choice["action"], "one_piece")
        self.assertNotIn(value["up"], ("+Z", "-Z", "+Y"))
        value = screen(path, None, dict(bed=[35] * 3), None)
        self.assertEqual(prepare(value, None, dict(joint="allowed"))["action"], "split")
        self.assertEqual(
            prepare(value, None, dict(joint="forbidden"))["action"], "review"
        )
        with self.assertRaises(ValueError):
            prepare(value, None, dict(load_axis="W"))

    @skipUnless(find_spec("numpy"), "requires numpy")
    def test_risk_region_in_source_coordinates(self):
        from fdm.slicing.experiment import locate

        rows = [
            dict(
                z=1, segments=[[11, 22, 15, 25, 0, "bridge"], [0, 0, 1, 1, 0, "model"]]
            )
        ]
        locate(rows, [[1, 0, 0, -10], [0, 1, 0, -20], [0, 0, 1, 0], [0, 0, 0, 1]])
        self.assertEqual(rows[0]["region_mm"], [[1, 2, 1], [5, 5, 1]])

    def test_two_rounds_require_confirmation_and_current_baseline(self):
        from fdm.core import delivery

        token = "a" * 64
        value = dict(can_diagnose=True, baseline=token, comparison=None)
        with (
            patch.object(delivery, "_snapshot", return_value=(value, None, {}, None)),
            patch.object(
                delivery.experiment, "compare", return_value={"baseline": token}
            ) as worker,
            patch.object(delivery, "inspect", return_value=dict(baseline="b" * 64)),
        ):
            for baseline, ok in [(token, False), ("stale", True)]:
                with self.assertRaises(ValueError):
                    delivery.optimize(self.root, self.project, "r", baseline, ok)
            worker.assert_not_called()
            with self.assertRaisesRegex(ValueError, "已丢弃"):
                delivery.optimize(self.root, self.project, "r", token, True)
            self.assertFalse(delivery._experiment(self.project, token).exists())

    def test_color_cost_excludes_idle_tools_and_missing_matrix(self):
        from fdm.slicing.experiment import color_cost
        from zipfile import ZipFile

        path = self.root / "colors.3mf"
        settings = dict(
            printer_model="Test",
            printer_settings_id="Test",
            print_settings_id="Test",
            nozzle_diameter=["0.4"],
            filament_type=["PLA", "PLA"],
            filament_colour=["#000000", "#FFFFFF"],
            filament_settings_id=["PLA", "PLA"],
            flush_multiplier=["1"],
        )
        for matrix, volume in [([], None), (["0", "300", "500", "0"], 800)]:
            with ZipFile(path, "w") as archive:
                archive.writestr(
                    "Metadata/project_settings.config",
                    json.dumps(dict(settings, flush_volumes_matrix=matrix)),
                )
                archive.writestr(
                    "plate.gcode",
                    "M83\nG1 X0 Y0 Z0.2\nG1 X1 E1\nT1\nT0\nG1 X2 E1\nT1\nG1 X3 E1\nT0\nG1 X4 E1\n",
                )
            cost = color_cost(path, dict(plates=[dict(member="plate.gcode")]))
            self.assertEqual(cost["changes"], 2)
            self.assertEqual(cost["matrix_mm3"], volume)

    @skipUnless(find_spec("numpy"), "requires numpy")
    def test_model_frame_rejects_wrong_geometry_and_scale(self):
        from fdm.slicing.experiment import model_frame
        from zipfile import ZipFile
        from types import SimpleNamespace
        import numpy as np

        path = self.root / "model.3mf"
        mesh = SimpleNamespace(
            faces=[[0, 1, 2]], triangles=np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]])
        )
        for scale, x in [(1, 1), (2, 1), (1, 2)]:
            with ZipFile(path, "w") as z:
                z.writestr(
                    "3D/3dmodel.model",
                    f"""<model unit="millimeter" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">
                    <object id="2"><component objectid="1" p:path="/mesh.model" transform="1 0 0 0 1 0 0 0 1 0 0 0"/></object>
                    <item objectid="2" transform="0 {scale} 0 -1 0 0 0 0 1 10 20 0"/></model>""",
                )
                z.writestr(
                    "mesh.model",
                    f"""<model unit="millimeter"><object id="1"><mesh>
                    <vertex x="0" y="0" z="0"/><vertex x="{x}" y="0" z="0"/><vertex x="0" y="1" z="0"/>
                    <triangle v1="0" v2="1" v3="2"/></mesh></object></model>""",
                )
            if scale == x == 1:
                inverse = model_frame(path, mesh, np.eye(4))
                np.testing.assert_allclose(
                    np.array(inverse) @ [10, 21, 0, 1], [1, 0, 0, 1]
                )
            else:
                with self.assertRaises(ValueError):
                    model_frame(path, mesh, np.eye(4))

    def test_plate_assignments_reject_missing_duplicate_and_skipped_parts(self):
        from fdm.slicing.plates import check_objects
        from xml.etree import ElementTree as ET

        expected = {1: {"a": "2"}, 2: {"b": "4"}}
        xml = '<config><plate><metadata key="index" value="1"/><object name="a" identify_id="2" skipped="false"/></plate><plate><metadata key="index" value="2"/><object name="b" identify_id="4" skipped="false"/></plate></config>'
        check_objects(ET.fromstring(xml), expected)
        for bad in (
            xml.replace("false", "true"),
            xml.replace('value="2"', 'value="1"'),
            xml.replace('name="a"', 'name="b"'),
            xml.replace('identify_id="4"', 'identify_id="2"'),
            xml.split("<plate>")[0] + "</config>",
        ):
            with self.assertRaises(ValueError):
                check_objects(ET.fromstring(bad), expected)

    def test_large_toolpath_window_preserves_full_layer(self):
        from io import BytesIO
        from fdm.slicing.experiment import layers

        data = b"M83\nG1 X0 Y0 Z0.2\nG1 X1 E1\nG1 Z0.4\n; FEATURE: Support\nG1 X2 E1\nG1 X3 E1\n"
        rows = layers(BytesIO(data), False, heights={0.4})
        self.assertEqual([r["z"] for r in rows], [0.4])
        self.assertEqual(len(rows[0]["segments"]), 2)
        self.assertEqual(rows[0]["segments"][0], [1, 0, 2, 0, 0, "support"])

    def test_prepared_rejects_changed_baseline_before_publishing(self):
        from fdm.core import delivery

        token = "c" * 64
        value = dict(
            prepare_mode="plates",
            baseline=token,
            prepared=None,
            layout=dict(plates=[[]]),
            profile={},
        )
        with (
            patch.object(delivery, "_snapshot", return_value=(value, None, {}, None)),
            patch.object(delivery, "_placed", return_value={}),
            patch.object(delivery.plates, "build", return_value={}) as worker,
            patch.object(delivery, "inspect", return_value=dict(baseline="d" * 64)),
        ):
            for baseline, okay in [(token, False), ("old", True)]:
                with self.assertRaises(ValueError):
                    delivery.prepare(self.root, self.project, "r", baseline, okay)
            worker.assert_not_called()
            with self.assertRaisesRegex(ValueError, "已丢弃"):
                delivery.prepare(self.root, self.project, "r", token, True)
            self.assertFalse(delivery._prepared_dir(self.project, token).exists())

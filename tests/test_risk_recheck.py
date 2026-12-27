from unittest import TestCase, skipUnless
from importlib.util import find_spec

FRAME = [[1, 0, 0, -10], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
REGION = [[0, 0, 1.8], [2, 2, 2.2]]


@skipUnless(find_spec("numpy"), "assembly")
class Region(TestCase):
    def test_crossing_and_adjacent_layers(self):
        from fdm.slicing.experiment import regional_metrics

        rows = [
            dict(
                z=2.1,
                arcs=0,
                segments=[
                    [9, 1, 13, 1, 0, "bridge"],
                    [11, 0, 11, 2, 0, "support"],
                    [9, 1, 11, 4, 0, "overhang"],
                ],
            ),
            dict(z=3, arcs=0, segments=[[11, 1, 12, 1, 0, "bridge"]]),
        ]
        result = regional_metrics(rows, FRAME, REGION)
        self.assertEqual(result["risk"], 1)
        self.assertEqual(result["risk_mm"], 2)
        self.assertEqual(result["support"], 1)
        self.assertEqual(result["plate_risk"], 3)

    def test_missing_coverage_or_arcs_cannot_clear_risk(self):
        from fdm.slicing.experiment import regional_metrics

        for z, arcs, kind in [
            (4, 0, "model"),
            (2, 1, "bridge"),
            (2, 0, "support"),
            (2, 0, "unknown"),
        ]:
            with self.assertRaises(ValueError):
                regional_metrics(
                    [dict(z=z, arcs=arcs, segments=[[11, 1, 12, 1, 0, kind]])],
                    FRAME,
                    REGION,
                )

    def test_recheck_uses_original_round_and_frame_not_layer_number(self):
        from fdm.core import slice_risk
        from unittest.mock import patch

        risk = dict(
            input=dict(index=1),
            region_mm=REGION,
            profile={"layer": 0.2},
            up="+Z",
            pattern="grid",
        )
        value = dict(
            run="revision",
            profile=risk["profile"],
            screen={"up": "+Z"},
            comparison=None,
        )
        row = dict(
            pattern="grid",
            plate_to_model=FRAME,
            audit=dict(sliced_sha256="new", gcode_files=[dict(sha256="path")]),
        )
        rows = [dict(z=2.1, arcs=0, segments=[[11, 1, 12, 1, 0, "model"]])]
        with (
            patch.object(slice_risk, "verify_source") as check,
            patch.object(slice_risk, "_paths", return_value=(row, rows)) as paths,
        ):
            self.assertEqual(slice_risk.compare(None, value, risk)["status"], "pending")
            value["comparison"] = True
            actual = slice_risk.compare(None, value, risk)
            paths.assert_called_once_with(None, value, 1)
            self.assertEqual(actual["after"]["risk"], 0)
            self.assertFalse(actual["manufacturing"])
            for changed in (dict(profile={"layer": 0.3}), dict(screen={"up": "+X"})):
                self.assertEqual(
                    slice_risk.compare(None, dict(value, **changed), risk)["status"],
                    "unavailable",
                )
            row["pattern"] = "other"
            self.assertEqual(
                slice_risk.compare(None, value, risk)["status"], "unavailable"
            )
            check.side_effect = ValueError("replaced")
            result = slice_risk.compare(None, value, risk)
            self.assertNotIn("after", result)
            self.assertEqual(result["reason"], "replaced")

    def test_guide_requires_fresh_annotated_layer_and_replays_once(self):
        from fdm.core import slice_risk, delivery, dialogue
        from unittest.mock import patch
        from contextlib import nullcontext

        state = dict(text_kind="mechanical", context_id="context", messages=[])
        value = dict(
            baseline="base",
            manifest_sha256="manifest",
            design=dict(id="plan"),
            profile=dict(nozzle=0.4),
            screen=dict(up="+Z"),
        )
        payload = dict(
            context_id="context",
            baseline="base",
            archive="arc",
            request_id="a" * 32,
            index=0,
            layer=2,
        )
        row = dict(
            plate_to_model=FRAME,
            pattern="grid",
            audit=dict(sliced_sha256="arc", gcode_files=[dict(sha256="path")]),
        )
        rows = [
            dict(z=1, arcs=0, segments=[[11, 1, 12, 1, 0, "model"]]),
            dict(z=2, arcs=0, segments=[[11, 1, 12, 1, 0, "bridge"]]),
        ]
        with (
            patch.object(slice_risk, "lock", return_value=nullcontext()),
            patch.object(dialogue, "conversation", return_value=state),
            patch.object(delivery, "inspect", return_value=value),
            patch.object(slice_risk, "_paths", return_value=(row, rows)),
            patch.object(dialogue, "_append") as write,
        ):
            for changes in (
                dict(layer=1),
                dict(layer=True),
                dict(layer=3),
                dict(archive="old"),
                dict(baseline="old"),
                dict(context_id="old"),
                dict(region_mm=[]),
            ):
                with self.assertRaises(ValueError):
                    slice_risk.guide(None, None, "run", dict(payload, **changes))
            write.assert_not_called()
            slice_risk.guide(None, None, "run", payload)
            risk = write.call_args.kwargs["slice_risk"]
            self.assertEqual(risk["before"]["risk"], 1)
            state["messages"].append(dict(id=payload["request_id"], slice_risk=risk))
            state["context_id"] = "new"
            self.assertEqual(
                slice_risk.guide(None, None, "run", payload), state["messages"][0]
            )
            with self.assertRaises(ValueError):
                slice_risk.guide(None, None, "run", dict(payload, layer=1))
            write.assert_called_once()

    def test_plan_cannot_retarget_the_risk(self):
        from fdm.core import slice_risk
        from unittest.mock import patch

        risk = dict(run="old")
        state = dict(
            binding={"run_id": "old"},
            messages=[dict(role="user", binding={"run_id": "old"}, slice_risk=risk)],
        )
        spec = dict(goal={"bed": [200] * 3}, dependencies={})
        base = dict(run_id="old", goal=spec["goal"])
        with patch.object(slice_risk, "verify_source"):
            slice_risk.attach(None, state, base, spec, None)
            self.assertEqual(spec["dependencies"]["slice_risk"], risk)
            with self.assertRaises(ValueError):
                slice_risk.attach(None, state, base, dict(spec, goal={}), None)
            state["binding"]["run_revision"] = 2
            with self.assertRaises(ValueError):
                slice_risk.attach(None, state, base, spec, None)

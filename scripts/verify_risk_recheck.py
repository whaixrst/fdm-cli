"""Run a mechanical bridge revision with trusted Studio presets in an isolated workspace."""

import argparse
import json
import shutil
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fdm import cli
from fdm.core import delivery, dialogue, harness, slice_risk


def exercise(root, exe, presets):
    ident = "misc/span"
    project = root / "projects" / ident
    if cli.main(["init"]) or cli.main(
        [
            "new",
            "span",
            "--text-kind",
            "mechanical",
            "--brief",
            "设计 50×30×20 mm 支架，保留安装底面和顶部，可在中间加筋缩短桥跨",
        ]
    ):
        raise AssertionError("Workspace setup failed")
    (project / "manufacturing.json").write_text(
        json.dumps(dict(load_axis="Y", finish_face="+Z"))
    )
    folder = root / "profiles/delivery"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("machine.json", "filament.json", "process.json"):
        shutil.copyfile(presets / name, folder / name)
    process = folder / "process.json"
    process.write_text(
        json.dumps(
            dict(
                json.loads(process.read_bytes()),
                enable_support="1",
                support_on_build_plate_only="0",
                support_threshold_angle="45",
                support_type="normal(auto)",
                enable_arc_fitting="0",
            )
        )
    )
    (root / "config.local.json").write_text(json.dumps(dict(bambu_studio_exe=str(exe))))
    goal = dict(bed=[200] * 3, bounds=[[0, 0, 0, 50, 30, 20]], probes=[])
    program = [
        ["box", 0, 0, 0, 50, 30, 3],
        ["box", 5, 5, 2, 40, 20, 18],
        ["cut", 9, 4, 3, 32, 22, 14],
    ]
    plan = harness.plan(root, ident, dict(goal=goal, program=[program]))
    parent = harness.execute(root, ident, plan, True)["run_id"]
    source = delivery.inspect(root, project, parent)
    baseline = source["baseline"]
    delivery.optimize(root, project, parent, baseline, True)
    preview = delivery.toolpath(root, project, parent, baseline, "comparison", 0, 0)
    layer = next(
        i
        for i, r in enumerate(preview["layers"], 1)
        if "region_mm" in r and 17 <= r["z"] <= 17.4
    )
    payload = dict(
        request_id=uuid4().hex,
        baseline=baseline,
        context_id=source["context_id"],
        layer=layer,
        index=0,
        archive=preview["sha256"],
    )
    message = slice_risk.guide(root, project, parent, payload)
    if slice_risk.guide(root, project, parent, payload) != message:
        raise AssertionError("Replay changed the request")
    inputs = dialogue.context(root, project)["design_inputs"]
    inputs["program"][0].extend([["box", x, 5, 3, 4, 20, 14] for x in (15, 23, 31)])
    revision = harness.plan(
        root, ident, dict(goal=inputs["goal"], program=inputs["program"])
    )
    if revision["dependencies"]["slice_risk"] != message["slice_risk"]:
        raise AssertionError("Missing risk in plan")
    child = harness.execute(root, ident, revision, True)["run_id"]
    args = (root, project, child)
    new = delivery.inspect(*args)
    if child == parent or new["risk_recheck"]["status"] != "pending":
        raise AssertionError("Expected a new run awaiting slicing")
    delivery.optimize(*args, new["baseline"], True)
    report = delivery.inspect(*args)["risk_recheck"]
    old = report["source"]
    if (
        report["status"] != "measured"
        or report["gcode"] == old["gcode"]
        or report["manufacturing"]
        or report["physical_verified"]
    ):
        raise AssertionError("Invalid comparison")
    print(
        parent,
        child,
        layer,
        old["before"],
        report["after"],
        old["gcode"],
        report["gcode"],
    )
    for path in (
        delivery._experiment(project, baseline) / "0.3mf",
        harness.evidence(project, parent)[0] / "body.stl",
        process,
    ):
        original = path.read_bytes()
        try:
            path.write_bytes(original + b" ")
            rejected = delivery.inspect(*args)["risk_recheck"]
            if rejected["status"] != "unavailable" or "after" in rejected:
                raise AssertionError(path.name)
            print(path.name, rejected["reason"])
        finally:
            path.write_bytes(original)
    if delivery.inspect(*args)["risk_recheck"] != report:
        raise AssertionError("Restored inputs did not reproduce the report")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("presets", type=Path)
    options = parser.parse_args()
    exe = options.executable.resolve(strict=True)
    presets = options.presets.resolve(strict=True)
    with TemporaryDirectory() as folder, chdir(folder):
        exercise(Path.cwd(), exe, presets)

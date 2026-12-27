"""Run real local Studio on two independent plates and retest an overhang.

Uses an isolated workspace. No approval, release or print operation.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fdm.parts.assembly import cut, mesh_of, solid, verify_fit
from fdm.slicing import experiment, plates, preflight


def exercise(root, exe, presets, stress):
    import trimesh as tm
    import numpy as np

    (root / "config.local.json").write_text(json.dumps(dict(bambu_studio_exe=str(exe))))
    folder = root / "profiles/delivery"
    folder.mkdir(parents=True)
    for key in (
        "machine",
        "process",
        "filament",
        "template_machine",
        "template_process",
    ):
        (folder / (key + ".json")).write_bytes((presets / (key + ".json")).read_bytes())
    process = folder / "process.json"
    config = json.loads(process.read_bytes())
    config["enable_support"] = "1"
    if stress:
        config.update(sparse_infill_pattern="gyroid", sparse_infill_density="22%")
    process.write_text(json.dumps(config))
    profile, files, _ = preflight.settings(root)
    if not plates.templates(root, profile, files):
        raise ValueError("Missing template")
    stock = tm.creation.box([20, 20, 80]).apply_translation([0, 0, 40])
    limits = dict(bed=[48] * 3)

    def screen(mesh, **rules):
        path = root / "sample.stl"
        mesh.export(path)
        info = preflight.screen(path, profile, limits, None)
        return preflight.prepare(info, profile, rules)["action"], info

    if (
        screen(stock, joint="allowed")[0] != "split"
        or screen(stock, joint="forbidden")[0] != "review"
    ):
        raise AssertionError("Unexpected split decision")
    plan = dict(
        height_mm=40,
        joint=dict(
            x=0, y=0, radius=3, length=6, radial_gap=0.25, end_gap=0.4, wall=1.6
        ),
    )
    pieces = []
    for i, part in enumerate(cut(solid(stock), plan)):
        path = root / f"part{i}.stl"
        mesh_of(part).export(path)
        pieces.append(tm.load_mesh(path))
    print("joint", verify_fit(pieces, plan), flush=True)
    group = {}
    for i, piece in enumerate(pieces):
        _, info = screen(piece, load_axis="Z", finish_face="-X")
        if info["up"] in ("+Z", "-Z", "+X", None):
            raise AssertionError("Orientation conflicts with specified load or finish")
        print("up", info["up"], info["support_mm2"], flush=True)
        group[str(i)] = piece.apply_transform(info["transform"]).apply_translation(
            [60 + i * 60, 90, 0]
        )
    if stress:
        group = {
            "stress": tm.creation.box([90, 90, 34]).apply_translation([120, 120, 17])
        }
    # Keep the contact pad, shaft foot and overall envelope fixed.
    shaft = tm.creation.box([12, 12, 24]).apply_translation([120, 120, 12])
    pad = tm.creation.box([34, 34, 3]).apply_translation([120, 120, 25.5])
    base = tm.boolean.union([shaft, pad], engine="manifold")

    def trial(index, model):
        work = root / str(index)
        work.mkdir()
        target = work / "trial.3mf"
        result = plates.build(
            exe, files, profile, [group, {"pad": model}], work, target
        )
        audit = result["audit"]
        metrics = []
        for i, file in enumerate(audit["gcode_files"]):
            moves = file["positive_extrusion_moves"]
            print(
                file["member"],
                moves,
                file["printing_layers"],
                file["sha256"][:16],
                flush=True,
            )
            if file["member"].endswith("_1.gcode"):
                if stress:
                    if moves <= 250000:
                        raise AssertionError("Stress fixture too small")
                    window = file["printing_z_mm"][20:40]
                    page = experiment.preview(target, audit, i, heights=set(window))
                    if [r["z"] for r in page] != window:
                        raise AssertionError("Missing layers in window")
                continue
            rows = experiment.preview(target, audit, i)
            experiment.locate(rows, np.eye(4))
            for r in rows:
                for x, y, u, v, _, kind in r["segments"]:
                    if 103 <= x <= 137 and 103 <= y <= 137 and r["z"] <= 25:
                        metrics.append(kind)
        risk = sum(k in ("overhang", "bridge") for k in metrics)
        support = metrics.count("support")
        print("region", index, risk, support, audit["sliced_sha256"][:16], flush=True)
        return risk, support

    risk, support = trial(0, base)
    if not risk or not support:
        raise AssertionError("No detected overhang or support")
    if stress:
        return
    # The diagnostic permits reinforcement only above the bottom 6 mm of the stem.
    slope = tm.convex.convex_hull(
        np.array(
            [
                [120 + i * w, 120 + j * w, z]
                for i in (-1, 1)
                for j in (-1, 1)
                for z, w in [(6, 6), (24, 17)]
            ]
        )
    )
    revised = tm.boolean.union([base, slope], engine="manifold")
    if not revised.is_volume or not np.allclose(base.bounds, revised.bounds):
        raise AssertionError("Envelope changed")
    after = trial(1, revised)
    if after[0] >= risk or after[1] >= support:
        raise AssertionError("Revision did not reduce both risks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("presets", type=Path)
    parser.add_argument("--stress", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        exercise(
            Path(tmp), args.executable.resolve(strict=True), args.presets, args.stress
        )

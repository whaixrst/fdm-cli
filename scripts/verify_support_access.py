"""Slice three real support layouts locally using trusted Studio profiles. No print or approval."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fdm.slicing import plates, preflight


def exercise(root, exe, presets):
    import trimesh as tm

    folder = root / "profiles/delivery"
    folder.mkdir(parents=True)
    for key in (
        "machine",
        "process",
        "filament",
        "template_machine",
        "template_process",
    ):
        name = key + ".json"
        (folder / name).write_bytes((presets / name).read_bytes())
    process = folder / "process.json"
    config = json.loads(process.read_bytes())
    config.update(
        enable_support="1",
        support_on_build_plate_only="0",
        support_threshold_angle="45",
        support_type="normal(auto)",
        enable_arc_fitting="0",
    )
    process.write_text(json.dumps(config))
    (root / "config.local.json").write_text(json.dumps(dict(bambu_studio_exe=str(exe))))
    profile, files, _ = preflight.settings(root)
    if not plates.templates(root, profile, files):
        raise ValueError("Missing template")

    def box(x, y, z, h):
        return tm.creation.box([x, y, z]).apply_translation([120, 120, h])

    stock = box(42, 42, 22, 11)
    for label, cavity, status in [
        ("sealed", box(34, 34, 16, 11), "enclosed"),
        ("side", box(34, 50, 16, 11), "restricted"),
        ("bottom", box(34, 50, 24, 7), "straight_exit"),
    ]:
        shape = tm.boolean.difference([stock, cavity], engine="manifold")
        work = root / label
        work.mkdir()
        row = plates.build(
            exe, files, profile, [{label: shape}], work, work / "diagnostic.3mf"
        )
        access = row["plates"][0]["support_access"]
        print(
            label,
            row["audit"]["sliced_sha256"],
            row["audit"]["gcode_files"][0]["sha256"],
            access,
            flush=True,
        )
        if (
            access["status"] != status
            or access["physical_verified"]
            or (label == "bottom" and "-Z" not in access["directions"])
        ):
            raise AssertionError(f"Unexpected support result for {label}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("presets", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        exercise(
            Path(tmp),
            args.executable.resolve(strict=True),
            args.presets.resolve(strict=True),
        )

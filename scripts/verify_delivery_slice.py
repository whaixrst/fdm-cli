"""Explicit local Bambu Studio integration check on a temporary organizer.

Pass an executable and a folder of trusted, expanded machine/process/filament
presets. Never imports results, approves a model, publishes or prints.
"""

import argparse
import json
import shutil
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fdm import cli
from fdm.core import delivery, harness


def exercise(root, exe, presets):
    ident = "misc/box"
    project = root / "projects" / ident
    if cli.main(["init"]) or cli.main(
        [
            "new",
            "box",
            "--text-kind",
            "organizer",
            "--brief",
            "帮我设计一个具有两个隔层的桌面收纳盒，外部宽度180毫米，适合我的打印机。",
        ]
    ):
        raise RuntimeError("Could not create temporary project")
    folder = root / "profiles/delivery"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("machine.json", "process.json", "filament.json"):
        shutil.copyfile(presets / name, folder / name)
    (root / "config.local.json").write_text(json.dumps({"bambu_studio_exe": str(exe)}))
    plan = harness.plan(root, ident, dict(bed=[220, 220, 250]))
    run = harness.execute(root, ident, plan, True)["run_id"]
    args = root, project, run
    baseline = delivery.inspect(*args)["baseline"]
    result = delivery.optimize(*args, baseline, True)
    if delivery.optimize(*args, baseline, True) != result or result["manufacturing"]:
        raise AssertionError("Unexpected cache or manufacturing status")
    for i, row in enumerate(result["rounds"]):
        preview = delivery.toolpath(*args, baseline, "comparison", i, 0)
        if len(preview["layers"]) != row["audit"]["inferred_layer_count"]:
            raise AssertionError("Preview did not reproduce deposited layers")
        print(row["pattern"], row["time_s"], row["total_g"], preview["sha256"])
    archive = delivery._experiment(project, baseline) / "0.3mf"
    source = harness.evidence(project, run)[0] / "body.stl"
    for key, path in (("source", source), ("project", archive), ("toolpath", archive)):
        original = path.read_bytes()
        if key == "source":
            path.write_bytes(original + b"!")
        elif key == "project":
            path.write_bytes((archive.parent / "1.3mf").read_bytes())
        else:
            with ZipFile(path) as z:
                files = {k: z.read(k) for k in z.namelist()}
            files[result["rounds"][0]["plates"][0]["member"]] += b"\nG1 X1 E2\n"
            with ZipFile(path, "w") as z:
                for name, data in files.items():
                    z.writestr(name, data)
        try:
            delivery.toolpath(*args, baseline, "comparison", 0, 0)
        except ValueError as exc:
            print(key, "rejected", exc)
        else:
            raise AssertionError(key)
        finally:
            path.write_bytes(original)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("presets", type=Path)
    options = parser.parse_args()
    exe = options.executable.resolve(strict=True)
    presets = options.presets.resolve(strict=True)
    with TemporaryDirectory() as folder, chdir(folder):
        exercise(Path.cwd(), exe, presets)

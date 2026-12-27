"""Explicit isolated integration test. All human decisions are test fixtures only."""

import argparse
import json
import shutil
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from fdm import cli
from fdm.core import common as C, delivery, harness
from fdm.core.artifact import sha
from fdm.core.release import _verify_package
from fdm.slicing.production import verify

FIXTURE = "Software test fixture only. No user approval or physical verification."


def exercise(root, studio, blender, presets):
    case = TestCase()

    def cmd(*args):
        case.assertEqual(cli.main(list(args)), 0)

    ident = "misc/box"
    project = root / "projects" / ident
    cmd("init")
    cmd(
        "new",
        "box",
        "--text-kind",
        "organizer",
        "--brief",
        "两格收纳盒，宽度60毫米，深度40毫米，高度32毫米，壁厚2毫米",
    )
    folder = root / "profiles/delivery"
    folder.mkdir(parents=True, exist_ok=True)
    for key in ("machine.json", "process.json", "filament.json"):
        shutil.copyfile(presets / key, folder / key)
    C.dump(
        root / "config.local.json",
        dict(blender_exe=str(blender), bambu_studio_exe=str(studio)),
    )
    plan = harness.plan(
        root,
        ident,
        dict(
            bed=[200] * 3,
            cells=2,
            body_filament=dict(material="PLA", color_hex="#C45A4B"),
        ),
    )
    rid = harness.execute(root, ident, plan, True)["run_id"]
    run = project / "runs" / rid
    flags = [ident, "--run", rid]

    def fixture(stage):
        cmd("approve", *flags, stage, "--by", "test fixture", "--note", FIXTURE)

    fixture("generate")
    cmd("resume", *flags, "--until", "parts")
    value = delivery.inspect(root, project, rid)
    for token, confirm in (("wrong", True), (value["baseline"], False)):
        with case.assertRaises(ValueError):
            delivery.production_draft(root, project, rid, token, confirm)
    folder = root / "draft"
    cmd("delivery", *flags, "--production-draft", value["baseline"], str(folder))
    source = folder / "model.3mf"
    path = folder / "package-receipt.json"
    receipt = C.load(path)
    case.assertIsNone(receipt["assembly_review"])
    with ZipFile(source) as z:
        case.assertFalse(any(n.endswith(".gcode") for n in z.namelist()))
    receipt["assembly_review"] = FIXTURE
    C.dump(path, receipt)
    cmd("import", *flags, "package", str(source), str(path))
    case.assertEqual(
        C.load(run / "manifest.json")["stages"]["package"]["status"], "awaiting_review"
    )
    fixture("package")
    cmd("resume", *flags, "--until", "slice-audit")
    review = root / "review.md"
    review.write_text(FIXTURE)
    cmd("import", *flags, "review", str(review))
    case.assertFalse(delivery.inspect(root, project, rid)["manufacturing"])
    fixture("review")
    result = delivery.inspect(root, project, rid)
    case.assertTrue(result["manufacturing"] and result["slice_verified"])
    case.assertTrue(result["gate"]["checks"]["plate_to_body"])
    cmd("release", *flags, "--version", "v1.0", "--include-evidence")
    dest = project / "releases/v1.0"
    # The released copy must stand alone without the original Run.
    run.rename(root / "original")
    report = _verify_package(dest)
    case.assertEqual(report["validation_grade"], "manufacturing_evidence")
    case.assertFalse(report["physical_print_verified"])
    manifest = dest / "manifest.json"
    m = C.load(manifest)
    for stage in ("generate", "package", "slice", "review"):
        data = C.load(manifest)
        if stage == "slice":
            data["stages"][stage]["slicer_receipt"]["input"]["sha256"] = "0" * 64
        elif stage == "review":
            del data["stages"][stage]["approval"]["delivery_binding"]
        else:
            data["stages"][stage]["approval"]["note"] = "changed"
        C.dump(manifest, data)
        with case.assertRaises(ValueError):
            _verify_package(dest)
        C.dump(manifest, m)
    files = [item["path"] for row in m["stages"].values() for item in row["artifacts"]]
    files.extend("agent/" + name for name in harness.FILES)
    files.extend(["pipeline.snapshot.json", "design.snapshot.json"])
    for name in files:
        target = dest / name
        raw = target.read_bytes()
        target.write_bytes(raw + b"!")
        with case.assertRaises(ValueError, msg=name):
            _verify_package(dest)
        target.write_bytes(raw)
    # Change just one triangle vertex while leaving object metadata intact.
    for name in ("package/model.3mf", "slice/sliced.3mf"):
        bad = root / "altered.3mf"
        from xml.etree import ElementTree as ET

        with ZipFile(dest / name) as z, ZipFile(bad, "w") as out:
            for member in z.namelist():
                content = z.read(member)
                if member.startswith("3D/Objects/") and member.endswith(".model"):
                    mesh = ET.fromstring(content)
                    vertex = mesh.find(".//{*}vertex")
                    vertex.set("x", str(float(vertex.get("x")) + 1))
                    content = ET.tostring(mesh)
                out.writestr(member, content)
        with case.assertRaises(ValueError):
            verify(
                dest,
                m,
                bad if name.startswith("package") else dest / "package/model.3mf",
                receipt,
                sliced=bad if name.startswith("slice") else None,
            )
    case.assertEqual(_verify_package(dest), report)
    tool = result["slices"][0]["audit"]["gcode_files"][0]
    print(
        json.dumps(
            dict(
                run=rid,
                files_checked=len(files),
                source=sha(dest / "generate/source.glb"),
                project=sha(source),
                sliced=sha(dest / "slice/sliced.3mf"),
                gcode=tool["sha256"],
                layers=tool["printing_layers"],
                moves=tool["positive_extrusion_moves"],
                grade=report["validation_grade"],
                review=FIXTURE,
            )
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("studio", "blender", "presets"):
        parser.add_argument(arg, type=Path)
    options = parser.parse_args()
    args = [
        p.resolve(strict=True)
        for p in (options.studio, options.blender, options.presets)
    ]
    with TemporaryDirectory() as tmp, chdir(tmp):
        exercise(Path.cwd(), *args)

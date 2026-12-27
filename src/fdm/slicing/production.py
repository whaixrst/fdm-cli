"""Single unpainted Agent body. Prepare a native unsliced project for human review."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError

from ..core.artifact import safe
from ..parts.package import write_3mf
from . import experiment, plates, preflight
from .package_receipt import receipt_draft, _xml, _read, printer_profile


def frame(run, project):
    """Accept axis-aligned placements and bed-plane rotations, without rescaling."""
    import numpy as np
    import trimesh

    mesh = trimesh.load_mesh(safe(run, "agent/body.stl"), file_type="stl")
    for axis in (2, 0, 1):
        for sign in (1, -1):
            pose = trimesh.geometry.align_vectors(np.eye(3)[axis] * sign, [0, 0, 1])
            try:
                return experiment.model_frame(
                    project, mesh.copy().apply_transform(pose), pose
                )
            except ValueError:
                continue
    raise ValueError("工程三角面、方向或比例与验收 STL 不一致")


def verify(run, manifest, project, receipt, *, sliced=None):
    try:
        import numpy as np

        material = manifest["agent_design"]["body_filament"]
        if (
            receipt["manufactured_mesh_sha256"]
            != manifest["agent_design"]["files"]["body.glb"]
            or len(receipt["parts"]) != 1
            or len(receipt["filament_slots"]) != 1
            or receipt["parts"][0]["plate"] != 1
            or receipt["parts"][0]["slot"] != 1
            or receipt["filament_slots"][0]["material"] != material["material"]
            or receipt["filament_slots"][0]["color_hex"]
            != material["color_hex"].upper()
        ):
            raise ValueError("正式工程需要保留原模型、单盘单件和计划中的耗材")
        original = frame(run, project)
        if sliced is not None:
            if not np.allclose(frame(run, sliced), original, rtol=0, atol=1e-4):
                raise ValueError("切片改变了验收工程的位置或方向")
            with ZipFile(sliced) as z:
                part = receipt["parts"][0]
                plates.check_objects(
                    _xml(z, "Metadata/slice_info.config"),
                    {1: {part["object_name"]: str(part["object_id"])}},
                )
                if [n for n in z.namelist() if n.lower().endswith(".gcode")] != [
                    "Metadata/plate_1.gcode"
                ]:
                    raise ValueError("正式单盘工程的刀路清单不一致")
                profile, slots = printer_profile(
                    json.loads(_read(z, "Metadata/project_settings.config"))
                )
                if profile != receipt["profile"] or slots != receipt["filament_slots"]:
                    raise ValueError("切片后的设备或耗材与验收工程不一致")
        return original
    except (
        ImportError,
        OSError,
        IndexError,
        KeyError,
        TypeError,
        AttributeError,
        BadZipFile,
        ParseError,
    ) as exc:
        raise ValueError(
            "无法复核正式单色工程，请检查模型、工程和 assembly 依赖"
        ) from exc


def draft(exe, files, value, run, manifest, config):
    import numpy as np

    material = manifest["agent_design"]["body_filament"]
    profile = value["profile"]
    if material["material"] != profile["material"]:
        raise ValueError("计划耗材与设备预设不一致")
    mesh, _ = preflight.load_mesh(safe(run, "agent/body.stl"))
    mesh.apply_transform(value["screen"]["transform"])
    bed = np.array(profile["bed_mm"])
    if np.any(mesh.extents > bed + 1e-5):
        raise ValueError("模型超出打印范围")
    mesh.apply_translation([*((bed - mesh.extents)[:2] / 2), 0] - mesh.bounds[0])
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("machine", "process"):
            (work / ("template_" + name + ".json")).write_bytes(files[name])
        filament = dict(
            json.loads(files["filament"]),
            filament_colour=[material["color_hex"].upper()],
        )
        (work / "filament.json").write_text(json.dumps(filament))
        source, blank, project = [
            work / name for name in ("input.3mf", "blank.3mf", "model.3mf")
        ]
        write_3mf(source, {"part-001": mesh})
        plates.studio(exe, work, source, blank, ["filament"], slicing=False)
        plates.assign(blank, project, {"part-001": 1})
        data = receipt_draft(run, manifest, config, project)
        receipt = data["receipt"]
        if (
            len(data["project_objects"]) != 1
            or len(receipt["parts"]) != 1
            or receipt["profile"]["printer_model"] != profile["printer"]
            or receipt["profile"]["nozzle_diameter_mm"] != [profile["nozzle"]]
        ):
            raise ValueError("生成工程与设备或零件清单不一致")
        receipt["parts"][0].update(data["project_objects"][0])
        verify(run, manifest, project, receipt)
        if project.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("工程超过草稿大小上限")
        return project.read_bytes(), receipt

"""Build Studio diagnostic projects with explicit plate membership or face colors."""

import json
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED
from xml.etree import ElementTree as ET

from . import experiment, preflight
from .package_receipt import _metadata, _xml, project_inventory
from ..parts.package import write_3mf


def check_objects(doc, expected):
    found = {}
    for plate in doc.findall("plate"):
        number = int(_metadata(plate)["index"])
        if number in found:
            raise ValueError("盘号重复")
        found[number] = {}
        for obj in plate.findall("object"):
            name = obj.attrib["name"]
            if name in found[number] or obj.get("skipped") != "false":
                raise ValueError("重复或未切片的零件")
            found[number][name] = obj.attrib["identify_id"]
    if found != expected:
        raise ValueError("切片零件与排盘位置不一致")


def studio(exe, folder, source, target, filaments, *, slicing, arrange=False):
    prefix = "" if slicing else "template_"
    args = [
        str(exe),
        "--datadir",
        str(folder / "settings"),
        "--load-settings",
        ";".join(str(folder / (prefix + k + ".json")) for k in ("machine", "process")),
        "--load-filaments",
        ";".join(str(folder / (k + ".json")) for k in filaments),
        "--orient",
        "0",
        "--arrange",
        "1" if arrange else "0",
    ]
    if slicing:
        args.extend(["--estimate-mode", "--slice", "0"])
    args.extend(["--export-3mf", str(target), str(source)])
    try:
        subprocess.run(
            args,
            cwd=folder,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            timeout=180,
            check=True,
        )
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        raise ValueError("工程生成或切片失败，请检查模板和目标设备预设") from exc


def assign(blank, project, names):
    config = "Metadata/model_settings.config"
    with ZipFile(blank) as src, ZipFile(project, "w", ZIP_DEFLATED) as dst:
        doc = _xml(src, config)
        ids = {_metadata(o)["name"]: o.attrib["id"] for o in doc.findall("object")}
        if len(ids) != len(doc.findall("object")) or set(ids) != set(names):
            raise ValueError("模板零件与排盘不一致")
        for old in doc.findall("plate"):
            doc.remove(old)
        expected = {}
        for n in sorted(set(names.values())):
            node = ET.SubElement(doc, "plate")
            for k, v in dict(
                plater_id=n,
                locked="false",
                plater_name=f"Plate {n}",
                filament_map_mode="Auto For Flush",
                filament_maps="1",
                filament_volume_maps="0",
            ).items():
                ET.SubElement(node, "metadata", key=k, value=str(v))
            expected[n] = {}
            for name, plate in names.items():
                if plate != n:
                    continue
                expected[n][name] = ident = ids[name]
                instance = ET.SubElement(node, "model_instance")
                for key, value in dict(
                    object_id=ident, instance_id="0", identify_id=ident
                ).items():
                    ET.SubElement(instance, "metadata", key=key, value=value)
        for name in src.namelist():
            dst.writestr(
                name,
                ET.tostring(doc, encoding="utf-8")
                if name == config
                else src.read(name),
            )
    objects = project_inventory(project)["objects"]
    if len(objects) != len(names) or any(
        o["slot"] != 1 or names.get(o["object_name"]) != o["plate"] for o in objects
    ):
        raise ValueError("模板分盘或耗材配置不一致")
    return expected


def build(exe, files, profile, parts, folder, destination):
    import numpy as np

    width, depth, height = profile["bed_mm"]
    if len(parts) not in (1, 2):
        raise ValueError("当前仅支持一至两盘")
    meshes = {}
    names = {}
    for n, group in enumerate(parts, 1):
        for key, mesh in group.items():
            name = f"P{n}-{key}"
            if np.any(mesh.bounds[0] < -1e-4) or np.any(
                mesh.bounds[1] > np.array([width, depth, height]) + 1e-4
            ):
                raise ValueError("零件超出设备打印空间")
            names[name] = n
            meshes[name] = mesh.copy().apply_translation([(n - 1) * width * 1.2, 0, 0])
    for key, data in files.items():
        (folder / (key + ".json")).write_bytes(data)
    source, blank, project = [
        folder / f"{key}.3mf" for key in ("parts", "blank", "project")
    ]
    write_3mf(source, meshes)
    studio(exe, folder, source, blank, ["filament"], slicing=False)
    expected = assign(blank, project, names)
    studio(exe, folder, project, destination, ["filament"], slicing=True)
    row = preflight.slice_summary(destination)
    experiment.verify(
        row, profile, json.loads(files["process"])["sparse_infill_pattern"]
    )
    if len(row["plates"]) != len(parts):
        raise ValueError("工程存在未切片的盘")
    with ZipFile(destination) as z:
        check_objects(_xml(z, "Metadata/slice_info.config"), expected)
        doc = _xml(z, "Metadata/model_settings.config")
        if len(_xml(z, "3D/3dmodel.model").findall(".//{*}item")) != len(names):
            raise ValueError("工程对象数量异常")
        if len(doc.findall("object")) != len(names) or len(doc.findall("plate")) != len(
            expected
        ):
            raise ValueError("工程对象或盘数发生变化")
        by_id = {
            ident: name
            for objects in expected.values()
            for name, ident in objects.items()
        }
        for obj in doc.findall("object"):
            if (
                by_id.pop(obj.get("id"), None) != _metadata(obj).get("name")
                or _metadata(obj).get("extruder") != "1"
                or len(obj.findall("part")) != 1
                or _metadata(obj.find("part")).get("extruder", "0") not in ("0", "1")
            ):
                raise ValueError("工程对象耗材槽已变化")
        seen = set()
        for node in doc.findall("plate"):
            meta = _metadata(node)
            n = int(meta["plater_id"])
            ids = [
                _metadata(instance)["object_id"]
                for instance in node.findall("model_instance")
            ]
            if (
                n in seen
                or n not in expected
                or sorted(ids) != sorted(expected[n].values())
                or meta["gcode_file"] != f"Metadata/plate_{n}.gcode"
            ):
                raise ValueError("工程盘号、实例与刀路不匹配")
            seen.add(n)
    for n, objects in expected.items():
        plate = next(
            (p for p in row["plates"] if p["member"] == f"Metadata/plate_{n}.gcode"),
            None,
        )
        if (
            not plate
            or len(plate["materials"]) != 1
            or plate["materials"][0]["material"] != profile["material"]
            or not plate["materials"][0]["object"]
        ):
            raise ValueError("逐盘材料与预设不一致")
        plate["objects"] = list(objects)
        for name, ident in objects.items():
            frame = experiment.model_frame(
                destination, meshes[name], np.eye(4), object_id=ident
            )
            if not np.allclose(frame, np.eye(4), atol=1e-4, rtol=0):
                raise ValueError("工程改变了排盘位置")
    return row


def templates(root, profile, files):
    from ..core.artifact import safe
    from hashlib import sha256

    folder = safe(root, "profiles/delivery")
    keys = ("template_machine", "template_process")
    if not all(safe(folder, key + ".json").is_file() for key in keys):
        return False
    for key in keys:
        files[key] = safe(folder, key + ".json").read_bytes()
        profile["presets"][key] = sha256(files[key]).hexdigest()
    return True


def color_trials(exe, files, profile, source, colors, folder, paint, check):
    if not 2 <= len(colors) <= 4:
        raise ValueError("需要两至四种设计颜色")
    for name, data in files.items():
        (folder / (name + ".json")).write_bytes(data)
    slots = []
    for i, color in enumerate(colors):
        name = f"slot{i}"
        slots.append(name)
        (folder / (name + ".json")).write_text(
            json.dumps(dict(json.loads(files["filament"]), filament_colour=[color]))
        )
    stl = folder / "body.stl"
    stl.write_bytes(source)
    blank = folder / "blank.3mf"
    studio(exe, folder, stl, blank, slots, slicing=False, arrange=True)
    painted = folder / "painted.3mf"
    painted.write_bytes(paint(blank.read_bytes()))
    process = json.loads(files["process"])
    initial = profile["layer"]
    alternative = round(min(initial * 1.2, profile["nozzle"] * 0.6), 3)
    if alternative <= initial:
        alternative = round(initial * 0.8, 3)
    if alternative <= 0 or initial == alternative:
        raise ValueError("无法生成不同的层高候选")
    rows = []
    for i, layer in enumerate((initial, alternative)):
        (folder / "process.json").write_text(
            json.dumps(dict(process, layer_height=str(layer)))
        )
        target = folder / f"{i}.3mf"
        studio(exe, folder, painted, target, slots, slicing=True)
        row = check(target.read_bytes())
        row["mode"] = "color_trial"
        experiment.verify(
            row, dict(profile, layer=layer), process["sparse_infill_pattern"]
        )
        if any(
            m["material"] != profile["material"] for m in row["plates"][0]["materials"]
        ):
            raise ValueError("多色工程材料不匹配")
        rows.append(row)
    return rows

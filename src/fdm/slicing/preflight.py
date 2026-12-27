"""Optional local estimates on a copy of a verified millimetre mesh."""

import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError
from ..core.artifact import safe, sha
from ..core.runtime import config, location
from ..parts.assembly import libraries, number, solid
from ..parts.orientation import rank
from .audit import audit_3mf
from .motion import supports_bambu_controls
from ..validators import support
from .package_receipt import _xml, _metadata, printer_profile, _read


def settings(root):
    """Resolve only workspace-controlled settings. Never accept executable paths over HTTP."""
    folder = safe(root, "profiles/delivery")
    if not folder.is_dir():
        return None, {}, None
    files = {
        n: safe(folder, n + ".json").read_bytes()
        for n in ("machine", "process", "filament")
    }
    machine, process, filament = (json.loads(files[k]) for k in files)

    def scalar(x):
        if isinstance(x, list) and len(x) == 1:
            return x[0]
        return x

    def numeric(x, high):
        x = scalar(x)
        if type(x) not in (str, int, float):
            raise ValueError("请配置单喷嘴和单种耗材预设")
        return number(float(x), 0.001, high)

    xs, ys = zip(
        *(map(float, p.split("x")) for p in machine["printable_area"]), strict=True
    )
    for i in (*xs, *ys):
        number(i, -5000, 5000)
    bed = [number(max(a) - min(a), 1, 5000) for a in (xs, ys)] + [
        numeric(machine["printable_height"], 5000)
    ]
    material = scalar(filament["filament_type"])
    model = machine.get("printer_model") or machine["name"]
    if any(not isinstance(x, str) or not x.strip() for x in (material, model)):
        raise ValueError("请确认机型和耗材名称")
    exe = location(root, config(root).get("bambu_studio_exe", "")).resolve()
    profile = dict(
        printer=model,
        bed_mm=bed,
        nozzle=numeric(machine["nozzle_diameter"], 5),
        material=material,
        layer=numeric(process["layer_height"], 5),
        support=str(scalar(process.get("enable_support"))) in ("1", "true", "True"),
        presets={k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
        executable=sha(exe) if exe.is_file() else None,
    )
    return profile, files, exe


def load_mesh(path):
    _, _, tm = libraries()
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("快速预检仅支持 64 MiB 以内的 STL")
    mesh = tm.load_mesh(path, file_type="stl")
    if len(mesh.faces) > 300000:
        raise ValueError("快速预检仅支持 30 万面以内的 STL")
    return mesh, solid(mesh)


def thickness(mesh, body):
    """Sample inward rays from faces, rejecting tangential hits and open rays."""
    _, np, _ = libraries()
    if not hasattr(body, "ray_cast"):
        return []
    length = float(np.linalg.norm(mesh.extents)) + 1
    values = []
    for i in np.linspace(0, len(mesh.faces) - 1, min(len(mesh.faces), 256), dtype=int):
        p, n = mesh.triangles_center[i], mesh.face_normals[i]
        hits = body.ray_cast(p - n * 1e-4, p - n * length)
        if hits and np.dot(n, hits[0].normal) < -0.5:
            values.append(float(np.linalg.norm(hits[0].position - p)))
    return values


def prepare(screen, profile, constraints):
    """Use explicit load and finish directions. Never infer them from dimensions."""
    if not isinstance(constraints, dict) or set(constraints) - {
        "load_axis",
        "finish_face",
        "joint",
    }:
        raise ValueError("未知制造约束")
    axis, face, joint = (
        constraints.get(k) for k in ("load_axis", "finish_face", "joint")
    )
    if (
        axis not in (None, "X", "Y", "Z")
        or face not in (None, "+X", "-X", "+Y", "-Y", "+Z", "-Z")
        or joint not in (None, "allowed", "forbidden")
    ):
        raise ValueError("无效的载荷轴、外观面或连接约束")
    locked = screen.get("locked", False)
    decision = dict(action="review", constraints=constraints, reasons=[])
    reasons = decision["reasons"]
    rows = screen["orientations"]
    for r in rows:
        r["across_layers"] = bool(axis and r["up"][1] == axis)
        r["finish_down"] = bool(face and r["up"][1] == face[1] and r["up"] != face)
    if not screen["up"]:
        if screen["bed_mm"] and screen.get("oversize"):
            if joint == "allowed" and not locked:
                decision["action"] = "split"
                reasons.append("六向均超出平台，允许连接，先拆分后重新验证接头和尺寸。")
            else:
                reasons.append(
                    "平台不足，无法确认拆分后仍满足连接约束，请调整设备或设计。"
                )
        return decision
    if locked:
        reasons.append("装配和运动间隙依赖原始方向，保留 +Z，禁止直接拆分。")
    else:
        best = min(
            (r for r in rows if r["eligible"]),
            key=lambda r: (
                r["across_layers"],
                r["finish_down"],
                r["support_proxy_mm3"],
                -r["contact_mm2"],
                r["size_mm"][2],
            ),
        )
        screen.update(
            up=best["up"],
            transform=best["transform"],
            support_mm2=round(best["projected_support_mm2"], 2),
        )
        reasons.append(
            "优先避免沿层间受拉和外观面朝下，再按支撑体积估值、接触面积和高度排序。"
        )
    best = next(r for r in rows if r["up"] == screen["up"])
    reasons.append(
        f"支撑体积粗估 {best['support_proxy_mm3']:.1f} mm³，仅用于比较成本。"
    )
    if not axis or not face:
        reasons.append("未指定的载荷轴或外观面不参与排序，强度和表面质量待核对。")
    thin = screen["wall_proxy_mm"] is None or screen["wall_proxy_mm"] < 2 * (
        profile["nozzle"] if profile else 0.4
    )
    if thin:
        reasons.append("壁厚采样不足或存在薄壁，优先复核或加厚。")
    elif best["across_layers"] or best["finish_down"]:
        reasons.append("推荐方向仍有层间受力或外观面风险，请复核。")
    elif screen["bridge_span_mm"] or screen["support_mm2"] > 0:
        decision["support_only"] = not locked and not screen["bridge_span_mm"]
        reasons.append("存在桥接或悬垂，先复核支撑和可拆性，避免破坏连接。")
    else:
        decision["action"] = "one_piece"
        reasons.append("可放入平台，初筛建议一体打印，无需新增接头。")
    return decision


def screen(path, profile, goal, bridge):
    mesh, body = load_mesh(path)
    bed = goal.get("bed")
    if profile:
        bed = (
            [min(a, b) for a, b in zip(bed, profile["bed_mm"], strict=True)]
            if bed
            else profile["bed_mm"]
        )
    distances = thickness(mesh, body)
    issues = []
    result = dict(
        size_mm=mesh.extents.round(4).tolist(),
        bed_mm=bed,
        wall_samples=len(distances),
        wall_proxy_mm=round(min(distances), 4) if distances else None,
        warnings=issues,
        bridge_span_mm=bridge,
        locked="teeth" in goal or mesh.body_count > 1,
        up=None,
        orientations=[],
    )
    if not distances:
        issues.append("未取得有效壁厚样本，请复核截面。")
    if not bed:
        issues.append("缺少可用打印空间。")
        return result
    nozzle = profile["nozzle"] if profile else 0.4
    if not profile:
        issues.append("未配置切片预设，按 0.4 mm 喷嘴初筛。")
    if distances and min(distances) < nozzle * 2:
        issues.append("局部采样厚度小于两倍喷嘴直径，请复核薄壁或加厚。")
    if bridge:
        issues.append("上跨连接臂有桥接风险，检查下垂及活动间隙，避免支撑粘连。")
    # Only compare geometry. Do not publish proxy mass or cost as slicer measurements.
    result["oversize"] = any(
        x > y + 1e-5
        for x, y in zip(sorted(mesh.extents.tolist()), sorted(bed), strict=True)
    )
    try:
        rows, best = rank(
            mesh,
            dict(
                bed_mm=bed,
                nozzle_mm=nozzle,
                overhang_deg=45,
                model_fraction=1,
                support_fraction=1,
            ),
            dict(density_g_cm3=1, price_per_kg=0),
        )
    except ValueError as exc:
        issues.append(str(exc))
        return result
    if "teeth" in goal or mesh.body_count > 1:
        best = rows[0]
        issues.append("多实体保留装配方向，核对独立零件和间隙。")
    result["orientations"] = [
        {
            k: r[k]
            for k in (
                "up",
                "size_mm",
                "eligible",
                "fits",
                "transform",
                "contact_mm2",
                "projected_support_mm2",
                "support_proxy_mm3",
            )
        }
        for r in rows
    ]
    if not best["eligible"]:
        issues.append("原装配方向无法放置，请重新评估尺寸或拆件。")
        return result
    result.update(
        up=best["up"],
        transform=best["transform"],
        support_mm2=round(best["projected_support_mm2"], 2),
    )
    return result


def slice_copy(exe, files, path, pose, *, archive=None):
    mesh, _ = load_mesh(path)
    mesh.apply_transform(pose)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for key, data in files.items():
            (folder / (key + ".json")).write_bytes(data)
        mesh.export(folder / "part.stl")
        sliced = folder / "estimate.3mf"
        args = [
            str(exe),
            "--datadir",
            str(folder / "settings"),
            "--load-settings",
            str(folder / "machine.json") + ";" + str(folder / "process.json"),
            "--load-filaments",
            str(folder / "filament.json"),
            "--orient",
            "0",
            "--arrange",
            "1",
            "--slice",
            "0",
            "--export-3mf",
            str(sliced),
            str(folder / "part.stl"),
        ]
        try:
            subprocess.run(
                args,
                cwd=folder,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                timeout=180,
                check=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                "诊断切片失败或超时，请核对 Bambu Studio 和本地预设。"
            ) from exc
        result = slice_summary(sliced)
        if len(result["plates"]) != 1 or len(result["plates"][0]["materials"]) != 1:
            raise ValueError("单色试算只支持单盘、单耗材")
        if archive is not None:
            import shutil
            from .experiment import model_frame

            result["plate_to_model"] = model_frame(sliced, mesh, pose)
            shutil.copyfile(sliced, archive)
        return dict(
            result, mode="single_material", oriented_stl_sha256=sha(folder / "part.stl")
        )


def slice_summary(sliced):
    """Read the actual embedded process settings and bind costs to deposited plates."""
    try:
        audit = audit_3mf(sliced, None)
        if not audit["basic_toolpath_ok"]:
            raise ValueError("切片没有足够有效沉积层")
        with ZipFile(sliced) as archive:
            names = archive.namelist()
            if len(names) != len({n.casefold() for n in names}):
                raise ValueError("重复的工程文件")
            settings = json.loads(_read(archive, "Metadata/project_settings.config"))
            printer, slots = printer_profile(settings)
            layer = number(float(settings["layer_height"]), 0.001, 5)
            info = _xml(archive, "Metadata/slice_info.config")
            plates = []
            remaining = {p["member"]: p for p in audit["gcode_files"]}
            machine = supports_bambu_controls(archive)
            warnings = []
            for plate in info.findall("./plate"):
                meta = _metadata(plate)
                member = "Metadata/plate_" + meta["index"] + ".gcode"
                if meta.get("outside") != "false" or member not in remaining:
                    raise ValueError("模型超出平台或切片盘号不匹配")
                motion = remaining.pop(member)
                materials = {}
                for item in plate.findall("./filament"):
                    i = int(item.get("id", ""))
                    if not 1 <= i <= len(slots) or i in materials:
                        raise ValueError("重复或未知的耗材槽")
                    slot = slots[i - 1]
                    if (
                        item.get("color", "").upper() != slot["color_hex"]
                        or item.get("type") != slot["material"]
                    ):
                        raise ValueError("切片与配置的耗材颜色或材料不同")
                    materials[i] = dict(
                        slot,
                        grams=number(float(item.get("used_g", "")), 0, 1e7),
                        object=item.get("used_for_object") == "true",
                    )
                grams = number(float(meta["weight"]), 0.001, 1e7)
                if not materials or abs(
                    sum(v["grams"] for v in materials.values()) - grams
                ) > 0.02 * len(materials):
                    raise ValueError("耗材用量与盘总重不一致")
                warnings.extend(w.attrib for w in plate.findall("./warning"))
                nozzles = printer["nozzle_diameter_mm"]
                used = {"true": True, "false": False}.get(meta.get("support_used"))
                flags = {
                    item.get("used_for_support") for item in plate.findall("./filament")
                }
                if not flags <= {"true", "false"} or used != ("true" in flags):
                    access = support.unknown("盘与耗材的支撑记录缺失或不一致。")
                elif (
                    len(nozzles) != 1
                    or motion["positive_extrusion_moves"] > support.MAX_SEGMENTS
                ):
                    access = support.unknown("支撑检查限单喷嘴、每盘 25 万个沉积动作。")
                else:
                    with archive.open(member) as stream:
                        access = support.assess(stream, machine, used, nozzles[0])

                plates.append(
                    dict(
                        member=member,
                        support_access=access,
                        materials=list(materials.values()),
                        grams=grams,
                        seconds=number(float(meta["prediction"]), 0.001, 1e9),
                    )
                )
            if remaining or not plates:
                raise ValueError("切片缺少对应的盘信息")
    except (
        BadZipFile,
        ParseError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
    ) as exc:
        raise ValueError("切片信息缺失或异常") from exc
    return dict(
        estimate_only=True,
        pattern=settings.get("sparse_infill_pattern"),
        support={"0": False, "1": True}.get(str(settings.get("enable_support"))),
        printer=printer,
        layer_mm=layer,
        total_g=sum(p["grams"] for p in plates),
        time_s=sum(p["seconds"] for p in plates),
        plates=plates,
        warning=warnings,
        audit=audit,
        ams_mapping_verified=False,
    )


def assembly_layout(project, run_id, *, separate=False):
    """Shelf packing of the verified, already oriented part envelopes in mm."""
    from .estimate import verified_plan

    run, plan = verified_plan(project, run_id)
    _, _, tm = libraries()
    parts = []
    width, depth, height = plan["printer"]["bed_mm"]
    for part in plan["parts"]:
        path = safe(run / "orient", part["file"])
        mesh = tm.load_mesh(path, file_type="stl", process=False)
        sizes = [float(v) for v in mesh.extents]
        if (
            any(
                a > b + 1e-5 for a, b in zip(sizes, [width, depth, height], strict=True)
            )
            or sha(path) != part["sha256"]
        ):
            raise ValueError("拆件尺寸超限或文件有变更")
        parts.append(
            dict(
                name=part["name"],
                path="orient/" + part["file"],
                up=part["selected"],
                size_mm=sizes,
            )
        )
    # Keep the chosen orientation. Start a new shelf or plate when the next box does not fit.
    spacing = 5
    plates = [[]]
    x = y = row = 0
    for part in sorted(parts, key=lambda p: -p["size_mm"][1]):
        dx, dy, _ = part["size_mm"]
        if x + dx > width + 1e-5:
            x, y, row = 0, y + row + spacing, 0
        if y + dy > depth + 1e-5 or (separate and plates[-1]):
            plates.append([])
            x = y = row = 0
        plates[-1].append(dict(part, x_mm=x, y_mm=y))
        x += dx + spacing
        row = max(row, dy)
    for plate in plates:
        offset_x = (width - max(p["x_mm"] + p["size_mm"][0] for p in plate)) / 2
        offset_y = (depth - max(p["y_mm"] + p["size_mm"][1] for p in plate)) / 2
        for p in plate:
            p["x_mm"] += offset_x
            p["y_mm"] += offset_y
    return dict(
        plates=plates,
        bed_mm=[width, depth, height],
        spacing_mm=spacing,
        estimate_only=True,
        profile_verified=plan["printer"]["profile_verified"]
        and plan["filament"]["profile_verified"],
        material=plan["filament"]["material"],
    )

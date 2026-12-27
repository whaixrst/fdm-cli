"""One on-demand manufacturing view per Run. Diagnostics never grant release authority."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile
from xml.parsers.expat import ExpatError

from . import common as C, dialogue, harness, planetary
from .artifact import checked_artifacts, safe, sha
from .delivery_policy import MANUFACTURING
from .runtime import load_run, lock, config
from .run_view import analysis_detail, plan_detail
from .stage_transactions import pending_transactions
from ..parts.assembly import number
from ..slicing import preflight, experiment, plates
from ..validators.frozen_evidence import verify_frozen_evidence
from ..validators.gate import report
from ..validators import support

FITS = {"tight": "偏紧", "loose": "偏松", "fits": "符合预期", "other": "其他问题"}


def inventory(project, run, m, pipe):
    files = []
    verify_frozen_evidence(run, m, pipe)
    if pending_transactions(run) or set(m["stages"]) != set(pipe["stages"]):
        raise ValueError("请先恢复未完成的阶段提交或检查流程")
    for name, row in m["stages"].items():
        if row["status"] not in ("done", "approved", "awaiting_review") or not row.get(
            "artifacts"
        ):
            continue
        checked_artifacts(run, name, row["artifacts"])
        for item in row["artifacts"]:
            files.append(
                dict(
                    source="artifact",
                    path=item["path"],
                    sha256=item["sha256"],
                    status=row["status"],
                )
            )
    mesh = None
    design = None
    if m.get("agent_design"):
        folder, rec = harness.evidence(project, run.name)
        plan = rec["plan"]
        last = rec["trace"][-1]
        if (
            plan["id"] != m["agent_design"]["id"]
            or not last["checks"]
            or not all(v is True for v in last["checks"].values())
        ):
            raise ValueError("设计与复测记录不一致")
        for name, digest in m["agent_design"]["files"].items():
            files.append(
                dict(
                    source="design",
                    path=name,
                    sha256=digest,
                    status=m["stages"]["generate"]["status"],
                )
            )
        mesh = folder / "body.stl"
        design = dict(
            id=plan["id"],
            slice_risk=plan.get("dependencies", {}).get("slice_risk"),
            goal=plan["goal"],
            program=last["program"],
            checks=last["checks"],
            samples=last.get("samples"),
            bridge=last.get("bridge_span_mm"),
            size_mm=last["size_mm"],
        )
    elif (
        any(item["path"] == "cad/model.stl" for item in files)
        and pipe["stages"]["cad"]["kind"] == "cad"
        and m["stages"]["cad"]["status"] == "done"
    ):
        mesh = safe(run, "cad/model.stl")
    return files, mesh, design


def _cache(project, token):
    return safe(project, "session/diagnostics/" + token + ".json")


def _experiment(project, token):
    return safe(project, "session/diagnostics/" + token + ".rounds")


def _comparison(project, token):
    folder = _experiment(project, token)
    if not folder.exists():
        return None
    record = C.load(safe(folder, "result.json"))
    result = record["result"]
    if (
        record["digest"] != harness.digest(result)
        or result["baseline"] != token
        or len(result["rounds"]) != 2
    ):
        raise ValueError("切片对比与当前版本不匹配")
    for i, row in enumerate(result["rounds"]):
        experiment.check_archive(
            safe(folder, f"{i}.3mf"), row["audit"]["sliced_sha256"]
        )
    return result


def optimize(root, project, run_id, baseline, confirmed):
    if confirmed is not True:
        raise ValueError("请单独确认两轮本地试算")
    with lock(safe(project, "session/diagnostics")):
        value, path, presets, exe = _snapshot(root, project, run_id)
        if not value["can_diagnose"] or baseline != value["baseline"]:
            raise ValueError("版本、模型或预设已变化")
        if value["comparison"]:
            return value["comparison"]
        target = _experiment(project, baseline)
        with TemporaryDirectory(dir=target.parent) as tmp:
            folder = Path(tmp) / "rounds"
            folder.mkdir()
            result = experiment.compare(exe, presets, path, value, folder)
            C.dump(
                folder / "result.json",
                dict(result=result, digest=harness.digest(result)),
            )
            with lock(root):
                if inspect(root, project, run_id)["baseline"] != baseline:
                    raise ValueError("试算期间版本已改变，结果已丢弃")
                folder.rename(target)
        return result


def _prepared_dir(project, baseline):
    return safe(project, "session/diagnostics/" + baseline + ".prepared")


def _prepared(project, baseline, mode):
    folder = _prepared_dir(project, baseline)
    if not folder.exists():
        return None
    saved = C.load(safe(folder, "result.json"))
    result = saved["result"]
    if (
        saved["digest"] != harness.digest(result)
        or result["baseline"] != baseline
        or result["mode"] != mode
        or len(result["rounds"]) != (2 if mode == "colors" else 1)
    ):
        raise ValueError("制造试算记录不一致")
    for index, row in enumerate(result["rounds"]):
        experiment.check_archive(
            safe(folder, f"{index}.3mf"), row["audit"]["sliced_sha256"]
        )
    return result


def prepare(root, project, run_id, baseline, confirmed):
    if confirmed is not True:
        raise ValueError("需要确认本地工程试算")
    with lock(safe(project, "session/diagnostics")):
        value, path, files, exe = _snapshot(root, project, run_id)
        mode = value["prepare_mode"]
        if value["baseline"] != baseline or not mode:
            raise ValueError("预设不完整或版本已改变")
        if value["prepared"]:
            return value["prepared"]
        target = _prepared_dir(project, baseline)
        with TemporaryDirectory(dir=target.parent) as tmp:
            work = Path(tmp)
            folder = work / "output"
            folder.mkdir()
            if mode == "plates":
                groups = [
                    _placed(project, run_id, value, i + 1)
                    for i in range(len(value["layout"]["plates"]))
                ]
                rows = [
                    plates.build(
                        exe, files, value["profile"], groups, work, folder / "0.3mf"
                    )
                ]
            else:
                from .gear_handoff import paint
                from ..validators.motion import read_parts, measure, validate_report

                design, _ = harness.evidence(project, run_id)
                goal = value["design"]["goal"]
                motion = measure(design, goal)
                validate_report(goal, motion)
                if not all(motion["checks"].values()):
                    raise ValueError("装配间隙或运动复测未通过")
                _, colors = read_parts(design)
                rows = plates.color_trials(
                    exe,
                    files,
                    value["profile"],
                    path.read_bytes(),
                    sorted(set(colors.values())),
                    work,
                    lambda blank: paint(project, run_id, blank)[0],
                    lambda data: compare_slice(
                        root, project, run_id, baseline, data, frame_only=True
                    ),
                )
                for i in range(len(rows)):
                    rows[i]["preparation"] = support.recommend(
                        value["screen"], rows[i]["plates"]
                    )
                    (work / f"{i}.3mf").rename(folder / f"{i}.3mf")
            result = dict(
                baseline=baseline,
                mode=mode,
                rounds=rows,
                manufacturing=False,
                physical_print_verified=False,
            )
            if mode == "colors":
                result["lowest_changes"] = min(
                    range(2),
                    key=lambda i: (
                        support.priority(rows[i]),
                        len(rows[i]["warning"]),
                        rows[i]["color_cost"]["changes"],
                        rows[i]["time_s"],
                    ),
                )
                result["motion"] = {
                    k: motion[k]
                    for k in ("samples", "collisions", "under_gap", "bearings")
                }
                result["gap_mm"] = value["design"]["goal"]["gap"]
            C.dump(
                folder / "result.json",
                dict(result=result, digest=harness.digest(result)),
            )
            with lock(root):
                if inspect(root, project, run_id)["baseline"] != baseline:
                    raise ValueError("试算期间版本已改变，结果已丢弃")
                folder.rename(target)
        return result


def prepared_bytes(root, project, run_id, baseline, index, digest):
    value = inspect(root, project, run_id)
    result = value["prepared"]
    if (
        not result
        or value["baseline"] != baseline
        or type(index) is not int
        or not 0 <= index < len(result["rounds"])
    ):
        raise ValueError("试算版本已变化")
    path = safe(_prepared_dir(project, baseline), f"{index}.3mf")
    from hashlib import sha256

    data = path.read_bytes()
    if (
        digest != result["rounds"][index]["audit"]["sliced_sha256"]
        or sha256(data).hexdigest() != digest
    ):
        raise ValueError("下载工程与试算记录不一致")
    return data


def toolpath(root, project, run_id, baseline, source, index, plate, start=0):
    value = inspect(root, project, run_id)
    if baseline != value["baseline"] or type(index) is not int or index < 0:
        raise ValueError("请重新核对当前工程")
    if source == "comparison" and value["comparison"] and index < 2:
        row = value["comparison"]["rounds"][index]
        path = safe(_experiment(project, baseline), f"{index}.3mf")
    elif (
        source == "prepared"
        and value["prepared"]
        and index < len(value["prepared"]["rounds"])
    ):
        row = value["prepared"]["rounds"][index]
        path = safe(_prepared_dir(project, baseline), f"{index}.3mf")
    elif source == "production" and index < len(value["slices"]):
        row = value["slices"][index]
        path = safe(load_run(project, run_id)[0], row["path"])
    else:
        raise ValueError("没有对应的切片记录")
    files = row["audit"]["gcode_files"]
    if type(plate) is not int or not 0 <= plate < len(files):
        raise ValueError("未知盘号")
    file = files[plate]
    heights = file["printing_z_mm"]
    if type(start) is not int or not 0 <= start < len(heights):
        raise ValueError("未知沉积层")
    page_size = 20 if file["positive_extrusion_moves"] > 250000 else len(heights)
    rows = experiment.preview(
        path, row["audit"], plate, heights=set(heights[start : start + page_size])
    )
    if row.get("plate_to_model"):
        experiment.locate(rows, row["plate_to_model"])
    if inspect(root, project, run_id)["baseline"] != baseline:
        raise ValueError("预览期间版本已改变")
    return dict(
        layers=rows,
        start=start,
        page_size=page_size,
        total=len(heights),
        sha256=row["audit"]["sliced_sha256"],
    )


def _snapshot(root, project, run_id):
    state = dialogue.conversation(project, limit=None)
    if state["binding"]["run_id"] != run_id:
        raise ValueError("活动版本已变化，请重新打开交付中心")
    run, m, pipe = load_run(project, run_id)
    files, path, design = inventory(project, run, m, pipe)
    goal = design["goal"] if design else {}
    profile = screen = exe = None
    presets = {}
    warnings = []
    mode = None
    layout = None
    assembly = (
        pipe["stages"].get("orient", {}).get("kind") == "assembly"
        and m["stages"]["orient"]["status"] == "done"
    )
    if assembly:
        layout = preflight.assembly_layout(
            project,
            run_id,
            separate=config(root).get("delivery_separate_plates") is True,
        )
    try:
        if path or layout:
            profile, presets, exe = preflight.settings(root)
            if (
                profile
                and profile["executable"]
                and (layout or (design and design["samples"]))
            ):
                if plates.templates(root, profile, presets):
                    if layout:
                        if (
                            len(layout["plates"]) <= 2
                            and layout["material"] == profile["material"]
                        ):
                            mode = "plates"
                        else:
                            warnings.append("分盘试算需相同耗材且不超过两盘。")
                    else:
                        mode = "colors"
                else:
                    warnings.append(
                        "自动生成工程需要 template_machine.json 和 template_process.json。"
                    )
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
    ) as exc:
        warnings.append("未能读取完整切片预设，请检查 profiles/delivery。" + str(exc))
    if path:
        try:
            screen = preflight.screen(path, profile, goal, design and design["bridge"])
        except (ValueError, RuntimeError, IndexError, TypeError) as exc:
            warnings.append("无法进行 STL 预检。" + str(exc))
    if screen:
        rules = safe(project, "manufacturing.json")
        preparation = preflight.prepare(
            screen, profile, C.load(rules) if rules.is_file() else {}
        )
        screen["preparation"] = preparation
    token = harness.digest(["diagnostics.v2", state["binding"], files, profile, screen])
    if screen or layout:
        token = harness.digest(["support-access.v1", token])
    if layout or mode:
        token = harness.digest(["prepared.v1", token, layout, mode])
    cache = _cache(project, token)
    diagnostic = None
    if cache.is_file():
        saved = C.load(cache)
        if saved["baseline"] != token or saved["digest"] != harness.digest(
            saved["result"]
        ):
            raise ValueError("试算记录与版本不匹配")
        diagnostic = saved["result"]
    gate = report(run, m)
    checks = gate["checks"]
    analysis = analysis_detail(run, m, pipe)
    plan = plan_detail(run, m, pipe)
    for item in [analysis, plan]:
        if item:
            item.pop("path", None)
    trials = [
        dict(id=row["id"], at=row["at"], **row["print_feedback"])
        for row in state["messages"]
        if row.get("print_feedback") and row["binding"]["run_id"] == run_id
    ]
    production = []
    for name, cfg in pipe["stages"].items():
        if cfg.get("kind") != "bambu" or m["stages"][name]["status"] != "done":
            continue
        for spec in cfg.get("outputs", []):
            if spec.get("role") != "sliced-project":
                continue
            relative = name + "/" + spec["path"]
            if not any(f["path"] == relative for f in files):
                continue
            try:
                production.append(
                    dict(
                        preflight.slice_summary(safe(run, relative)),
                        path=relative,
                        plate_to_model=checks.get("plate_to_body"),
                    )
                )
            except (ValueError, OSError) as exc:
                warnings.append("无法提取本版切片统计。" + str(exc))
    if dialogue.conversation(project)["context_id"] != state["context_id"]:
        raise ValueError("检查期间版本或对话已更新")
    value = dict(
        schema="fdm.delivery.v1",
        run=run_id,
        project=m["project"],
        route=m["route"],
        context_id=state["context_id"],
        baseline=token,
        manifest_sha256=state["binding"]["manifest_sha256"],
        files=files,
        design=design,
        screen=screen,
        profile=profile,
        slices=production,
        layout=layout,
        warnings=warnings,
        analysis=analysis,
        plan=plan,
        gate=gate,
        manufacturing=bool(gate["ok"] and gate["validation_grade"] == MANUFACTURING),
        slice_verified=bool(
            checks.get("bambu_execution")
            and (checks.get("slice_evidence") or checks.get("recolor_evidence"))
        ),
        review=m["stages"]
        .get("review", m["stages"].get(C.STAGES[-1], {}))
        .get("status"),
        diagnostic=diagnostic,
        comparison=_comparison(project, token),
        body_filament=m.get("agent_design", {}).get("body_filament"),
        can_draft=bool(
            m.get("agent_design", {}).get("body_filament")
            and screen
            and screen["up"]
            and profile
            and profile["executable"]
            and m["stages"]["parts"]["status"] == "done"
            and m["stages"]["package"]["status"] in ("pending", "awaiting_review")
            and not m["stages"]["package"].get("artifacts")
        ),
        prepare_mode=mode,
        prepared=_prepared(project, token, mode),
        can_diagnose=bool(
            screen and screen["up"] and profile and profile["executable"]
        ),
        trials=trials,
        physical_print_verified=False,
    )
    return value, path, presets, exe


def inspect(root, project, run_id):
    value = _snapshot(root, project, run_id)[0]
    if value["design"] and (risk := value["design"].get("slice_risk")):
        from .slice_risk import compare

        value["risk_recheck"] = compare(project, value, risk)
        if dialogue.conversation(project)["context_id"] != value["context_id"]:
            raise ValueError("复测期间版本或对话已变化")
    return value


def production_draft(root, project, run_id, baseline, confirmed):
    from .v3 import require_dependencies
    from ..slicing.production import draft

    if confirmed is not True:
        raise ValueError("生成正式工程草稿需要明确确认")
    with lock(safe(project, "session/diagnostics")):
        value, _, files, exe = _snapshot(root, project, run_id)
        if value["baseline"] != baseline or not value["can_draft"]:
            raise ValueError("请核对活动版本、耗材和零件检查结果")
        run, m, pipe = load_run(project, run_id)
        require_dependencies(run, m, pipe, "package")
        result = draft(exe, files, value, run, m, pipe["stages"]["package"])
        with lock(root):
            if inspect(root, project, run_id)["baseline"] != baseline:
                raise ValueError("制备期间模型或预设有变化，工程已丢弃")
        return result


def diagnose(root, project, run_id, baseline, confirmed):
    if confirmed is not True:
        raise ValueError("需要单独确认本地诊断切片")
    with lock(safe(project, "session/diagnostics")):
        value, path, presets, exe = _snapshot(root, project, run_id)
        if not value["can_diagnose"] or baseline != value["baseline"]:
            raise ValueError("版本或预设已变化，或缺少可切片的 STL 和本地配置")
        if value["diagnostic"]:
            return value["diagnostic"]
        result = preflight.slice_copy(exe, presets, path, value["screen"]["transform"])
        profile = value["profile"]
        if (
            result["printer"]["printer_model"] != profile["printer"]
            or result["layer_mm"] != profile["layer"]
            or result["printer"]["nozzle_diameter_mm"] != [profile["nozzle"]]
            or result["plates"][0]["materials"][0]["material"] != profile["material"]
        ):
            raise ValueError("切片器实际使用的设置与预设不一致")
        with lock(root):
            if inspect(root, project, run_id)["baseline"] != baseline:
                raise ValueError("试算期间版本或设备配置已改变，结果已丢弃")
            result["preparation"] = support.recommend(value["screen"], result["plates"])
            C.dump(
                _cache(project, baseline),
                dict(baseline=baseline, result=result, digest=harness.digest(result)),
            )
        return result


def compare_slice(
    root, project, run_id, baseline, data, *, preview=False, frame_only=False
):
    """Inspect an operator-supplied slice without importing it or certifying its origin."""
    from importlib.util import find_spec

    if not find_spec("trimesh"):
        raise ValueError("请安装 fdm-workbench[assembly]")
    from .gear_handoff import check_placement, matching_slots
    from ..validators.motion import read_parts
    from ..recolor import _load
    from ..regions import facet_slots

    if len(data) > 32 * 1024 * 1024:
        raise ValueError("仅支持 32 MiB 以内的工程")
    before = inspect(root, project, run_id)
    if (
        baseline != before["baseline"]
        or not before["design"]
        or not before["design"]["samples"]
    ):
        raise ValueError("请在当前版本的装配中重新选择切片")
    folder, record = harness.evidence(project, run_id)
    parts, colors = read_parts(folder)
    if sha(folder / "body.3mf") != record["trace"][-1]["hashes"]["body.3mf"]:
        raise ValueError("装配文件已变化")
    with TemporaryDirectory() as temp:
        path = Path(temp) / "comparison.3mf"
        path.write_bytes(data)
        try:
            _, _, triangles, vertices, faces, palette = _load(path, allow_sliced=True)
            check_placement(path)
            expected = matching_slots(parts, colors, vertices, faces, palette)
            if expected != facet_slots(triangles, palette):
                raise ValueError("切片的逐面配色与当前版本不同")
            result = preflight.slice_summary(path)
            if len(result["plates"]) == 1:
                result["color_cost"] = experiment.color_cost(path, result)
                if preview or frame_only:
                    import numpy as np
                    import trimesh

                    frame = experiment.model_frame(
                        path, trimesh.util.concatenate(list(parts.values())), np.eye(4)
                    )
                    result["plate_to_model"] = frame
                if preview:
                    result["layers"] = experiment.preview(path, result["audit"], 0)
                    experiment.locate(result["layers"], frame)
        except (TypeError, KeyError, IndexError, ExpatError, BadZipFile) as exc:
            raise ValueError("无效的多色工程") from exc
    used = {
        v["slot"]
        for plate in result["plates"]
        for v in plate["materials"]
        if v["object"] and v["grams"] > 0
    }
    if len(result["plates"]) != 1 or used != set(expected) or len(used) < 2:
        raise ValueError("请提供单盘、耗材与配色一致的多色切片")
    if inspect(root, project, run_id)["baseline"] != baseline:
        raise ValueError("核对期间版本已更新")
    return dict(
        result,
        mode="external_comparison",
        baseline=baseline,
        run=run_id,
        matched_faces=len(expected),
        manufacturing=False,
        physical_print_verified=False,
    )


def observation(payload):
    if not isinstance(payload, dict):
        raise ValueError("缺少试打数据")
    required = {
        "printer",
        "material",
        "layer",
        "nozzle",
        "fit",
        "note",
        "context_id",
        "baseline",
        "request_id",
    }
    if not required <= payload.keys() or payload.keys() - required - {
        "grams",
        "time_min",
        "gap_mm",
    }:
        raise ValueError("试打字段不完整或未知")
    for name in [
        "printer",
        "material",
        "note",
        "fit",
        "request_id",
        "context_id",
        "baseline",
    ]:
        if (
            not isinstance(payload[name], str)
            or not payload[name].strip()
            or len(payload[name]) > (1000 if name == "note" else 120)
        ):
            raise ValueError("请填写机型、耗材和实际观察")
    if payload["fit"] not in FITS:
        raise ValueError("请说明装配情况")
    for key, maximum in [
        ("layer", 5),
        ("nozzle", 5),
        ("grams", 1e7),
        ("time_min", 1e7),
        ("gap_mm", 1000),
    ]:
        if key in payload:
            number(payload[key], 0 if key == "gap_mm" else 0.001, maximum)
    return {k: v for k, v in payload.items() if k not in ("context_id", "request_id")}


def feedback(root, project, run_id, payload):
    data = observation(payload)
    with lock(root):
        state = dialogue.conversation(project, limit=None)
        for row in state["messages"]:
            if row["id"] == payload["request_id"]:
                if (
                    row.get("print_feedback", {}).get("input") == data
                    and row["binding"]["run_id"] == run_id
                    and row["context_id"] == payload["context_id"]
                ):
                    return row
                raise ValueError("请求编号已用于其他内容")
        if state["context_id"] != payload["context_id"]:
            raise ValueError("对话已更新，请重新检查版本")
        result = inspect(root, project, run_id)
        if result["baseline"] != data["baseline"] or not any(
            Path(f["path"]).suffix.lower() in {".stl", ".3mf", ".glb", ".step", ".obj"}
            for f in result["files"]
        ):
            raise ValueError("缺少模型或交付条件已变化")
        trial = dict(
            input=data,
            fit=data["fit"],
            profile=result["profile"],
            manifest_sha256=result["manifest_sha256"],
            design=result["design"],
            artifacts={f["path"]: f["sha256"] for f in result["files"]},
            physical_print_verified=False,
        )
        estimate = result["diagnostic"]
        if estimate:
            trial["estimate"] = dict(
                grams=estimate["total_g"],
                time_s=estimate["time_s"],
                sliced_sha256=estimate["audit"]["sliced_sha256"],
                mode=estimate["mode"],
            )
        trial["slices"] = [
            dict(
                sha256=s["audit"]["sliced_sha256"],
                printer=s["printer"],
                layer_mm=s["layer_mm"],
                plates=s["plates"],
            )
            for s in result["slices"]
        ]
        if result["profile"]:
            trial["differences"] = [
                k
                for k in ("material", "printer", "layer", "nozzle")
                if data[k] != result["profile"][k]
            ]
        if result["layout"]:
            trial["layout"] = result["layout"]
        if estimate and not trial.get("differences"):
            if "grams" in data:
                trial["estimate"]["delta_g"] = round(
                    data["grams"] - estimate["total_g"], 3
                )
            if "time_min" in data:
                trial["estimate"]["delta_s"] = round(
                    data["time_min"] * 60 - estimate["time_s"], 2
                )
        trial["advice"] = advice(trial)
        text = (
            "试打反馈 · "
            + FITS[data["fit"]]
            + " · "
            + data["printer"]
            + " / "
            + data["material"]
            + "\n"
            + data["note"]
        )
        return dialogue._append(
            project,
            payload["request_id"],
            payload["context_id"],
            text,
            "user",
            "print_feedback",
            print_feedback=trial,
        )


def advice(trial):
    if trial.get("differences"):
        return "实测设置与诊断预设不同，请先核对机型、材料、层高和喷嘴。"
    return {
        "tight": "先检查首层外扩、桥接下垂和孔轴实测间隙。若确认是配合问题，可增加设计间隙试打。",
        "loose": "检查轴孔尺寸偏差及材料收缩。若确认是配合问题，可减小间隙试打。",
        "fits": "保留本版参数与实际工艺，结论只适用于本次试打。",
        "other": "请定位缺陷层和区域，对照切片预览及模型后再修订。",
    }[trial["fit"]]


def trial_plan(root, project, state, token):
    last = state["messages"][-1] if state["messages"] else {}
    trial = last.get("print_feedback", {})
    if (
        not trial
        or last["id"] != token
        or last["binding"] != state["binding"]
        or trial.get("differences")
        or trial["fit"] not in ("tight", "loose")
    ):
        raise ValueError("请选择当前版本最新且条件匹配的偏紧或偏松反馈")
    if (
        inspect(root, project, state["binding"]["run_id"])["baseline"]
        != trial["input"]["baseline"]
    ):
        raise ValueError("试打对应的模型或切片配置已变化")
    _, rec = harness.evidence(project, state["binding"]["run_id"])
    goal = rec["plan"]["goal"]
    if trial["design"]["goal"] != goal or rec["plan"]["schema"] != planetary.SCHEMA:
        raise ValueError("试打与参数化齿轮不匹配")
    delta = 0.05 if trial["fit"] == "tight" else -0.05
    gap = round(goal["gap"] + delta, 5)
    if not 0.2 <= gap <= 0.5:
        raise ValueError("调整将超出已支持间隙范围，请重新评估结构")
    return dict(
        planetary.proposal("", dict(goal, gap=gap)),
        trial_id=token,
        previous_gap=goal["gap"],
    )


def _placed(project, run_id, snapshot, index):
    from hashlib import sha256
    from io import BytesIO
    from ..parts.assembly import libraries, solid

    _, np, tm = libraries()
    hashes = {i["path"]: i["sha256"] for i in snapshot["files"]}
    run, _, _ = load_run(project, run_id)
    parts = {}
    for i, part in enumerate(snapshot["layout"]["plates"][index - 1], 1):
        data = safe(run, part["path"]).read_bytes()
        if sha256(data).hexdigest() != hashes[part["path"]]:
            raise ValueError("排盘期间零件已变化")
        mesh = tm.load_mesh(BytesIO(data), file_type="stl")
        solid(mesh)
        position = np.array([part["x_mm"], part["y_mm"], 0.0])
        mesh.apply_translation(position - mesh.bounds[0])
        if not np.allclose(
            mesh.bounds, [position, position + part["size_mm"]], atol=1e-5, rtol=0
        ):
            raise ValueError("零件位置或尺寸与排盘计划不一致")
        parts[f"{i:02} {part['name']}"] = mesh
    return parts


def plate_bytes(root, project, run_id, baseline, index):
    from io import BytesIO
    from ..parts.package import write_3mf

    snapshot = inspect(root, project, run_id)
    layout = snapshot["layout"]
    if (
        snapshot["baseline"] != baseline
        or not layout
        or type(index) is not int
        or not 1 <= index <= len(layout["plates"])
    ):
        raise ValueError("排盘版本或盘号已变化")
    parts = _placed(project, run_id, snapshot, index)
    output = BytesIO()
    write_3mf(output, parts)
    if dialogue.conversation(project)["context_id"] != snapshot["context_id"]:
        raise ValueError("导出期间版本已更新")
    return output.getvalue()


def command(args):
    root = C.workspace()
    project = C.project(root, args.project)
    if args.plate:
        baseline, index, filename = args.plate
        dest = Path(filename)
        if dest.suffix.lower() != ".3mf" or dest.resolve().is_relative_to(
            project.resolve()
        ):
            raise ValueError("请在项目外选择新 3MF 文件")
        data = plate_bytes(root, project, args.run, baseline, int(index))
        with dest.open("xb") as stream:
            stream.write(data)
        result = dict(plate=int(index), file=str(dest), estimate_only=True)
    elif args.compare_slice:
        baseline, path = args.compare_slice
        result = compare_slice(
            root, project, args.run, baseline, Path(path).read_bytes()
        )
    elif args.production_draft:
        token, name = args.production_draft
        dest = Path(name)
        if dest.resolve().is_relative_to(project.resolve()) or dest.exists():
            raise ValueError("请选择项目外的新目录")
        data, result = production_draft(root, project, args.run, token, True)
        dest.mkdir()
        (dest / "model.3mf").write_bytes(data)
        C.dump(dest / "package-receipt.json", result)
    elif args.guide_risk:
        from .slice_risk import guide

        result = guide(root, project, args.run, C.load(Path(args.guide_risk)))
    elif args.feedback:
        result = feedback(root, project, args.run, C.load(Path(args.feedback)))
    elif args.prepare:
        result = prepare(root, project, args.run, args.prepare, True)
    elif args.optimize:
        result = optimize(root, project, args.run, args.optimize, True)
    elif args.diagnose:
        result = diagnose(root, project, args.run, args.diagnose, True)
    else:
        result = inspect(root, project, args.run)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


def register(sp):
    p = sp.add_parser(
        "delivery", help="Inspect delivery evidence, estimate a print or record a trial"
    )
    p.add_argument("project")
    p.add_argument("--run", required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--plate",
        nargs=3,
        metavar=("BASELINE", "INDEX", "NEW_3MF"),
        help="Export a numbered plate as independent unsliced meshes",
    )
    group.add_argument(
        "--compare-slice",
        nargs=2,
        metavar=("BASELINE", "SLICED_3MF"),
        help="Compare a sliced multicolor assembly without importing it",
    )
    group.add_argument(
        "--guide-risk",
        metavar="JSON",
        help="Send a verified diagnostic layer to the mechanical design dialogue",
    )
    group.add_argument(
        "--production-draft",
        nargs=2,
        metavar=("BASELINE", "NEW_DIR"),
        help="Create a single-body Studio project and an unsigned receipt for review",
    )
    group.add_argument("--feedback", metavar="JSON")
    group.add_argument(
        "--prepare",
        metavar="BASELINE",
        help="Confirm a local plate or color slicing trial",
    )
    group.add_argument(
        "--optimize",
        metavar="BASELINE",
        help="Confirm two local single-material slicing trials",
    )
    group.add_argument(
        "--diagnose",
        metavar="BASELINE",
        help="Confirm local single-material diagnostic slicing for this exact baseline",
    )
    p.set_defaults(fn=command)

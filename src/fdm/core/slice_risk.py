"""Carry a verified mechanical slice observation across a direct design revision."""

from . import dialogue, harness
from .artifact import safe, sha
from .runtime import lock, load_run
from ..slicing import experiment, preflight


def _paths(project, value, index):
    from .delivery import _experiment

    if type(index) is not int or index not in (0, 1) or not value["comparison"]:
        raise ValueError("请先完成两轮单色试算")
    row = value["comparison"]["rounds"][index]
    files = row["audit"]["gcode_files"]
    if len(files) != 1 or not row.get("plate_to_model"):
        raise ValueError("仅支持可回映的单盘试算")
    archive = safe(_experiment(project, value["baseline"]), f"{index}.3mf")
    rows = experiment.preview(archive, row["audit"], 0)
    if sum(len(r["segments"]) for r in rows) != files[0]["positive_extrusion_moves"]:
        raise ValueError("沉积路径不完整")
    return row, rows


def guide(root, project, run_id, payload):
    from .delivery import inspect

    keys = {"baseline", "context_id", "index", "layer", "request_id", "archive"}
    if (
        not isinstance(payload, dict)
        or set(payload) != keys
        or type(payload["layer"]) is not int
        or type(payload["index"]) is not int
    ):
        raise ValueError("请指定当前试算轮次和异常层")
    with lock(root):
        state = dialogue.conversation(project, limit=None)
        for message in state["messages"]:
            if message["id"] == payload["request_id"]:
                prior = message.get("slice_risk", {})
                if prior.get("input") == payload and prior.get("run") == run_id:
                    return message
                raise ValueError("请求编号已用于其他内容")
        if (
            state["text_kind"] != "mechanical"
            or state["context_id"] != payload["context_id"]
        ):
            raise ValueError("请刷新通用机械项目后再指定异常层")
        value = inspect(root, project, run_id)
        if value["baseline"] != payload["baseline"] or not value["design"]:
            raise ValueError("模型或试算已变化")
        row, rows = _paths(project, value, payload["index"])
        if row["audit"]["sliced_sha256"] != payload["archive"]:
            raise ValueError("异常层来源工程已变化，请重新预览")
        layer = payload["layer"]
        if not 1 <= layer <= len(rows):
            raise ValueError("未知沉积层")
        selected = rows[layer - 1]
        inverse = row["plate_to_model"]
        experiment.locate([selected], inverse)
        if "region_mm" not in selected:
            raise ValueError("该层没有可定位的桥接或悬垂")
        margin = value["profile"]["nozzle"]
        region = [
            [round(x + sign * margin, 4) for x in side]
            for side, sign in zip(selected["region_mm"], (-1, 1))
        ]
        before = experiment.regional_metrics(rows, inverse, region)
        risk = dict(
            input=payload,
            run=run_id,
            manifest=value["manifest_sha256"],
            design=value["design"]["id"],
            profile=value["profile"],
            up=value["screen"]["up"],
            pattern=row["pattern"],
            row_digest=harness.digest(row),
            archive=row["audit"]["sliced_sha256"],
            gcode=row["audit"]["gcode_files"][0]["sha256"],
            z=selected["z"],
            region_mm=region,
            before=before,
        )
        text = f"请在保持原验收条件下减少第 {layer} 层附近的桥接或悬垂，模型 XYZ 区域 {region} mm。当前区域有 {before['risk']} 段风险刀路。请提出修订计划并在新版同区复切。"
        return dialogue._append(
            project,
            payload["request_id"],
            payload["context_id"],
            text,
            "user",
            "slice_risk",
            slice_risk=risk,
        )


def verify_source(project, risk):
    from .delivery import _comparison

    run, _, _ = load_run(project, risk["run"])
    if (
        sha(safe(run, "manifest.json")) != risk["manifest"]
        or harness.evidence(project, risk["run"])[1]["plan"]["id"] != risk["design"]
    ):
        raise ValueError("原版模型或清单已变化")
    saved = _comparison(project, risk["input"]["baseline"])
    if (
        not saved
        or harness.digest(saved["rounds"][risk["input"]["index"]]) != risk["row_digest"]
    ):
        raise ValueError("原版试算已变化")


def attach(project, state, base, spec, root):
    last = next((m for m in reversed(state["messages"]) if m["role"] == "user"), None)
    if (
        not last
        or not (risk := last.get("slice_risk"))
        or risk["run"] != base["run_id"]
    ):
        return
    if last["binding"] != state["binding"] or spec["goal"] != base["goal"]:
        raise ValueError("异常层修订需要保持原版本和验收条件，请重新指定修改方向")
    verify_source(project, risk)
    if root and preflight.settings(root)[0] != risk["profile"]:
        raise ValueError("原版切片预设已变化，请重新定位")
    spec["dependencies"]["slice_risk"] = risk


def compare(project, value, risk):
    result = dict(
        source=risk,
        run=value["run"],
        status="pending",
        manufacturing=False,
        physical_verified=False,
    )
    try:
        verify_source(project, risk)
        if (
            value["profile"] != risk["profile"]
            or not value["screen"]
            or value["screen"]["up"] != risk["up"]
        ):
            raise ValueError("设备、预设或打印方向变化，无法同条件对照")
        if not value["comparison"]:
            return result
        row, rows = _paths(project, value, risk["input"]["index"])
        if row["pattern"] != risk["pattern"]:
            raise ValueError("填充工艺已变化")
        after = experiment.regional_metrics(
            rows, row["plate_to_model"], risk["region_mm"]
        )
        result.update(
            status="measured",
            after=after,
            archive=row["audit"]["sliced_sha256"],
            gcode=row["audit"]["gcode_files"][0]["sha256"],
        )
    except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
        result.update(status="unavailable", reason=str(exc))
    return result

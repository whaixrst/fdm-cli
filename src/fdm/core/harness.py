"""Bounded design sessions. Only a confirmed plan can publish a review Run."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from . import (
    visual_plan,
    mechanical,
    planetary,
    assistant,
    capabilities,
    common as C,
    dialogue,
)
from .artifact import entries, safe, sha
from .project import create_run
from .runtime import lock, now, load_run
from .session import runs
from .solid_worker import validate
from .templates import template_json

CHECKS = {"valid", "dimensions", "bed", "cells", "stl", "glb"}
FILES = ("body.step", "body.stl", "body.glb", "record.json")


def digest(value):
    # Browser JSON serializes 180.0 as 180. Normalize integral numbers on both sides.
    def normalize(obj):
        if isinstance(obj, dict):
            return {k: normalize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [normalize(v) for v in obj]
        return int(obj) if type(obj) is float and obj.is_integer() else obj

    return hashlib.sha256(
        json.dumps(normalize(value), sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def goal_from(text, params):
    def number(key, pattern, default):
        if key in params:
            return params[key]
        found = re.findall(pattern, text)
        return float(found[-1]) if found else default

    width = number(
        "width", r"宽(?:度)?(?:为|改为|改成)?\s*([\d.]+)\s*(?:毫米|mm)", None
    )
    depth = number("depth", r"深(?:度)?(?:为)?\s*([\d.]+)\s*(?:毫米|mm)", 100)
    height = number("height", r"高(?:度)?(?:为)?\s*([\d.]+)\s*(?:毫米|mm)", 60)
    wall = number("wall", r"壁厚(?:为)?\s*([\d.]+)\s*(?:毫米|mm)", 2)
    counts = re.findall(r"([一二两三四五六七八]|\d+)\s*个?(?:隔层|分格|格)", text)
    cells = params.get("cells")
    if cells is None and counts:
        token = counts[-1].replace("两", "二")
        cells = int(token) if token.isdecimal() else "一二三四五六七八".index(token) + 1
    bed = params.get("bed")

    def valid(x, a, b):
        return type(x) in (float, int) and a <= x <= b

    if (
        not isinstance(bed, list)
        or len(bed) != 3
        or not all(valid(x, 1, 2000) for x in bed)
    ):
        raise ValueError("请填写打印机可用宽、深、高（毫米）")
    if not all(valid(x, 20, 450) for x in (width, depth, height)) or not valid(
        wall, 1.6, 6
    ):
        raise ValueError("请明确宽深高 20–450 mm，壁厚 1.6–6 mm")
    if (
        type(cells) is not int
        or not 1 <= cells <= 8
        or (width - wall) / cells - wall < 10
    ):
        raise ValueError("请明确 1–8 个分格，每格净宽至少 10 mm")
    if any(x > y for x, y in zip([width, depth, height], bed)):
        raise ValueError("超出可用打印范围，请调整目标或打印机")
    return dict(
        width=width, depth=depth, height=height, wall=wall, cells=cells, bed=bed
    )


def compile_box(goal):
    w, d, h, t, n = (goal[k] for k in ("width", "depth", "height", "wall", "cells"))
    step = (w - t) / n
    return [["box", 0, 0, 0, w, d, h]] + [
        ["cut", t + i * step, t, t, step - t, d - 2 * t, h] for i in range(n)
    ]


def assemble_box(goal):
    w, d, h, t, n = (goal[k] for k in ("width", "depth", "height", "wall", "cells"))
    return [
        ["box", 0, 0, 0, w, d, t],
        ["add", 0, 0, t, w, t, h - t],
        ["add", 0, d - t, t, w, t, h - t],
    ] + [["add", i * (w - t) / n, t, t, t, d - 2 * t, h - t] for i in range(n + 1)]


def suggest(options, goal):
    if not options:
        raise ValueError("请先配置本地模型")
    model = assistant.local_model(options)
    response = assistant._json(
        options,
        "/api/chat",
        dict(
            model=model,
            stream=False,
            format="json",
            messages=[
                dict(
                    role="system",
                    content='生成等宽并排敞口收纳盒。只返回 {"program":[["box",x,y,z,w,d,h],["cut",x,y,z,w,d,h],...]}，原点在外侧左下角，Z 向上。wall 也是底厚。数值均为毫米，最多16条。',
                ),
                dict(role="user", content=json.dumps(goal)),
            ],
            options=dict(temperature=0, num_predict=1024),
        ),
    )
    message = response.get("message")
    if (
        response.get("done") is not True
        or not isinstance(message, dict)
        or message.get("tool_calls")
        or not isinstance(message.get("content"), str)
        or response.get("done_reason") == "length"
    ):
        raise ValueError("模型未返回完整程序")
    value = json.loads(message["content"])
    if not isinstance(value, dict) or set(value) != {"program"}:
        raise ValueError("只接受实体程序")
    return value["program"], model


def organizer_proposal(root, text, params):
    if not isinstance(params, dict) or set(params) - {
        "bed",
        "width",
        "depth",
        "height",
        "wall",
        "cells",
        "program",
        "local",
        "attempts",
    }:
        raise ValueError("无效设计参数")
    goal = goal_from(text, params)
    source = "rules"
    if params.get("local") is True:
        program, model = suggest(assistant.settings(root), goal)
        source = "ollama/" + model
    elif "program" in params:
        program, source = params["program"], "external"
    else:
        program = compile_box(goal)
    validate(program)
    return dict(
        schema="fdm.organizer.v1",
        goal=goal,
        program=program,
        planner=source,
        actions=["solid.build", "solid.measure"],
        checks=sorted(CHECKS),
    )


def diagnosis(project, token):
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
        raise ValueError("无效的失败报告")
    path = safe(project, "harness/diagnoses/" + token + ".json")
    if not path.is_file():
        raise ValueError("找不到失败报告")
    report = C.load(path)
    if (
        digest(report) != token
        or report["context_id"] != dialogue.conversation(project)["context_id"]
    ):
        raise ValueError("失败报告已变化或过期")
    return report


def save_diagnosis(project, record):
    plan = record["plan"]
    fields = (
        "program",
        "failed",
        "collisions",
        "under_gap",
        "out_of_reach",
        "first_failure",
        "samples",
        "bearings",
        "bounds",
        "probes",
        "minimum_mm",
        "translation",
    )
    report = dict(
        context_id=plan["context_id"],
        plan_id=plan["id"],
        goal=plan["goal"],
        trace=[{k: r[k] for k in fields if k in r} for r in record["trace"]],
    )
    token = digest(report)
    C.dump(safe(project, "harness/diagnoses/" + token + ".json"), report)
    C.dump(
        safe(project, "harness/latest-failure.json"),
        dict(
            id=token,
            context_id=plan["context_id"],
            failed=report["trace"][-1]["failed"],
        ),
    )
    return token


def local_offset(root, goal, trace):
    options = assistant.settings(root)
    if not options:
        raise ValueError("请先配置本地模型")
    model = assistant.local_model(options)
    response = assistant._json(
        options,
        "/api/chat",
        dict(
            model=model,
            stream=False,
            format=dict(
                type="object",
                properties=dict(offset=dict(type="number", minimum=0.02, maximum=1)),
                required=["offset"],
                additionalProperties=False,
            ),
            messages=[
                dict(
                    role="system",
                    content="提出新的齿轮包络偏移量，单位毫米。仅返回 offset。间隙不足或碰撞时增大偏移，超出接近范围时减小。目标间隙上方留约 0.07 mm 余量。不可改变目标或重复失败方案。",
                ),
                dict(
                    role="user", content=json.dumps(dict(goal=goal, observations=trace))
                ),
            ],
            options=dict(temperature=0, num_predict=128),
        ),
    )
    msg = response.get("message")
    if (
        response.get("done") is not True
        or response.get("done_reason") == "length"
        or not isinstance(msg, dict)
        or msg.get("tool_calls")
        or not isinstance(msg.get("content"), str)
    ):
        raise ValueError("本地模型返回不完整")
    data = json.loads(msg["content"])
    if not isinstance(data, dict) or set(data) != {"offset"}:
        raise ValueError("模型只能调整包络偏移")
    return dict(teeth=goal["teeth"], offset=data["offset"]), "ollama/" + model


def redesign(root, project, params):
    if set(params) - {"revision_of", "local", "program", "attempts"} or (
        "program" in params and params.get("local")
    ):
        raise ValueError("修订只允许给出新程序，不得改变规格")
    report = diagnosis(project, params["revision_of"])
    goal = report["goal"]
    trace = report["trace"]
    if set(trace[-1]["failed"]) - {"clearance", "motion", "engagement"}:
        raise ValueError("该失败无法仅通过偏移量修正")
    if params.get("local") is True:
        program, source = local_offset(root, goal, trace)
    elif "program" in params:
        program, source = params["program"], "external"
    else:
        program, source = planetary.program_for(goal), "rules"
    spec = planetary.proposal("", dict(goal, program=program))
    if any(program == step["program"] for step in trace):
        raise ValueError("不能重复已失败的程序")
    return dict(spec, planner=source, revision_of=params["revision_of"])


def paint_plan(project, state, color):
    from .selection import read_selection, load_surface, resolve

    last = state["messages"][-1]
    run = state["binding"]["run_id"]
    if (
        not run
        or last["role"] != "user"
        or not last.get("selection_id")
        or last["binding"] != state["binding"]
    ):
        raise ValueError("请先选择本版零件，发送改色要求")
    _, parent = evidence(project, run)
    meta, _, _, data = load_surface(project, run)
    picked = resolve(meta, read_selection(project, last["selection_id"]), data)
    if not picked.get("parts") or picked["parts"] != last["selection"].get("parts"):
        raise ValueError("零件选区已变化")
    goal = parent["plan"]["goal"]
    if not goal.get("colors"):
        raise ValueError("旧版没有零件配色记录，请先重新建模")
    colors = dict(goal["colors"])
    for part in picked["parts"]:
        colors[part] = color
    previous = parent["trace"][-1]
    spec = planetary.proposal(
        "", dict(goal, colors=colors, program=previous["program"])
    )
    if spec["goal"] == goal:
        raise ValueError("所选零件颜色没有变化")
    return dict(
        spec,
        planner="selection",
        paint=dict(
            parent=run,
            parts=picked["parts"],
            color=color,
            selection_id=last["selection_id"],
            geometry=previous["hashes"]["body.stl"],
        ),
    )


def design_inputs(project, run_id):
    """Only verified inputs may seed a new plan, never prior approval or gate results."""
    from .changes import scope

    _, manifest, pipe = load_run(project, run_id)
    if manifest.get("agent_design", {}).get("schema") != mechanical.SCHEMA:
        return None
    _, record = evidence(project, run_id)
    return dict(
        run_id=run_id,
        goal=record["plan"]["goal"],
        program=record["trace"][-1]["program"],
        recheck=scope(pipe, "generate")[1],
    )


def mechanical_spec(project, state, params, root=None):
    if set(params) - {"goal", "program", "revision_of", "repairs"}:
        raise ValueError("机械计划含未知字段")
    goal, program = params.get("goal"), params.get("program")
    mechanical.validate(goal, program)
    spec = mechanical.contract(goal)
    repairs = params.get("repairs", [])
    if not isinstance(repairs, list) or len(repairs) > 2:
        raise ValueError("最多两次预授权修正")
    tried = [program]
    for item in repairs:
        if (
            not isinstance(item, dict)
            or set(item) != {"on", "program"}
            or item["on"] not in spec["checks"]
            or item["program"] in tried
        ):
            raise ValueError("需要不同的修订程序和明确的触发条件")
        mechanical.validate(goal, item["program"])
        tried.append(item["program"])
    run_id = state["binding"]["run_id"]
    if run_id and (base := design_inputs(project, run_id)):
        spec["dependencies"] = dict(
            run_id=run_id,
            reusable_instructions=[
                i
                for i, (old, new) in enumerate(zip(base["program"], program))
                if old == new
            ],
            changed_constraints=sorted(
                k
                for k in goal.keys() | base["goal"].keys()
                if goal.get(k) != base["goal"].get(k)
            ),
            recheck=base["recheck"],
        )
        from .slice_risk import attach

        attach(project, state, base, spec, root)
    latest = safe(project, "harness/latest-failure.json")
    previous = C.load(latest) if latest.is_file() else {}
    if previous.get("context_id") == state["context_id"] or "revision_of" in params:
        if params.get("revision_of") != previous.get("id"):
            raise ValueError("需要引用当前失败报告")
        report = diagnosis(project, params.get("revision_of"))
        if report["goal"] != goal or any(
            r["program"] in tried for r in report["trace"]
        ):
            raise ValueError("修订不能更换验收目标或重复失败程序")
        spec["revision_of"] = previous["id"]
    return dict(spec, program=program, repairs=repairs)


def plan(root, ident, params):
    if not isinstance(params, dict):
        raise ValueError("无效设计参数")
    project = C.project(root, ident)
    state = dialogue.conversation(project, limit=0)
    text = "\n".join(
        m["text"]
        for m in state["messages"]
        if m["role"] == "user" and not m.get("print_feedback")
    )
    filament = "body_filament" in params
    if filament:
        if state["text_kind"] not in ("organizer", "mechanical"):
            raise ValueError("仅支持无配色的收纳盒或机械实体")
        params = dict(params)
        body = params.pop("body_filament")
        body_mapping(body)
    attempts = params.get("attempts", 2)
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError("最多允许三次建模")
    if state["text_kind"] == "planetary":
        if "trial_id" in params:
            from .delivery import trial_plan

            if set(params) != {"trial_id"}:
                raise ValueError("试打调整只能引用反馈编号")
            spec = trial_plan(root, project, state, params["trial_id"])
        elif "revision_of" in params:
            spec = redesign(root, project, params)
        elif "paint_selection" in params:
            if set(params) != {"paint_selection"}:
                raise ValueError("改色不允许同时调整结构")
            attempts = 1
            spec = paint_plan(project, state, params["paint_selection"])
        else:
            options = dict(params)
            local = options.pop("local", False)
            spec = planetary.proposal(text, options)
            if local is True:
                if "program" in options:
                    raise ValueError("请只选择一种规划方式")
                spec["program"], spec["planner"] = local_offset(root, spec["goal"], [])
                planetary.validate(spec["program"])
    elif not state["text_kind"]:
        spec = visual_plan.proposal(project, params)
    elif state["text_kind"] == "mechanical":
        spec = mechanical_spec(project, state, params, root)
        attempts = len(spec["repairs"]) + 1
    elif state["text_kind"] == "organizer":
        spec = organizer_proposal(root, text, params)
    else:
        raise ValueError("需要收纳盒、行星齿轮或通用机械项目")
    if filament:
        spec["body_filament"] = body
    proposal = dict(
        **spec,
        context_id=state["context_id"],
        project=ident,
        attempts=attempts,
        seconds=90,
        workflow=("hybrid" if "base" in spec["goal"] else "generative")
        if spec["schema"] == visual_plan.SCHEMA
        else "parametric",
    )
    token = digest(proposal)
    with lock(root):
        if dialogue.conversation(project)["context_id"] != proposal["context_id"]:
            raise ValueError("需求已变化，请重新规划")
        C.dump(safe(project, "harness/plans/" + token + ".json"), proposal)
        if proposal["planner"] == "external":
            C.dump(safe(project, "harness/external.json"), dict(proposal, id=token))
    return dict(proposal, id=token)


def external(project):
    path = safe(project, "harness/external.json")
    if not path.is_file():
        raise ValueError("暂无外部 Agent 的计划")
    proposal = C.load(path)
    verify(project, proposal)
    return proposal


def verify(project, proposal, root=None, *, resuming=False):
    if not isinstance(proposal, dict):
        raise ValueError("请先生成计划")
    token = digest({k: v for k, v in proposal.items() if k != "id"})
    path = safe(project, "harness/plans/" + token + ".json")
    if (
        proposal.get("id") != token
        or not path.is_file()
        or digest(C.load(path)) != token
        or proposal.get("schema")
        not in (
            "fdm.organizer.v1",
            planetary.SCHEMA,
            mechanical.SCHEMA,
            visual_plan.SCHEMA,
        )
    ):
        raise ValueError("计划无效或已变化")
    if dialogue.conversation(project)["context_id"] != proposal["context_id"]:
        raise ValueError("需求或项目版本已变化，请重新规划")
    if proposal["schema"] == visual_plan.SCHEMA:
        return visual_plan.verify(project, proposal)
    if C.load(safe(project, "pipeline.json")) != template_json(
        "workspace", "workflows/pipelines/operators.v3.json"
    ):
        raise ValueError("需要标准模型优化流程")
    if proposal["schema"] == mechanical.SCHEMA:
        path = safe(project, "harness/control/" + token + ".json")
        if path.is_file() and not resuming and C.load(path).get("action") != "resume":
            raise ValueError("计划已暂停或撤销")
        state = dialogue.conversation(project)
        if state["text_kind"] != "mechanical":
            raise ValueError("机械设计类型不匹配")
        spec = mechanical_spec(
            project,
            state,
            {
                k: proposal[k]
                for k in ("goal", "program", "revision_of", "repairs")
                if k in proposal
            },
            root,
        )
        if (
            any(proposal.get(k) != v for k, v in spec.items())
            or proposal.get("dependencies") != spec.get("dependencies")
            or proposal.get("seconds") != 90
            or proposal.get("workflow") != "parametric"
            or proposal.get("attempts") != 1 + len(spec["repairs"])
        ):
            raise ValueError("机械验收或授权范围已变化")
        return
    gear = proposal["schema"] == planetary.SCHEMA
    if (
        proposal.get("seconds") != 90
        or type(proposal.get("attempts")) is not int
        or not 1 <= proposal["attempts"] <= 3
        or proposal["workflow"] != "parametric"
        or C.load(safe(project, "design.json")).get("text_kind")
        != ("planetary" if gear else "organizer")
    ):
        raise ValueError("设计契约不匹配")
    if gear:
        spec = planetary.proposal(
            "", dict(proposal["goal"], program=proposal["program"])
        )
        if (
            "revision_of" in proposal
            and diagnosis(project, proposal["revision_of"])["goal"] != proposal["goal"]
        ):
            raise ValueError("修订目标不匹配")
        if "trial_id" in proposal:
            if root is None:
                raise ValueError("核对试打反馈需要指定工作空间")
            from .delivery import trial_plan

            expected = trial_plan(
                root, project, dialogue.conversation(project), proposal["trial_id"]
            )
            if any(proposal[k] != v for k, v in expected.items()):
                raise ValueError("试打基线已变化")
        if "paint" in proposal:
            expected = paint_plan(
                project, dialogue.conversation(project), proposal["paint"]["color"]
            )
            if any(
                expected[key] != proposal[key] for key in ("program", "paint", "goal")
            ):
                raise ValueError("改色基线已变化")
        if any(proposal[k] != spec[k] for k in ("actions", "goal", "checks")):
            raise ValueError("运动验收标准已变化")
    else:
        if (
            proposal.get("actions") != ["solid.build", "solid.measure"]
            or proposal.get("checks") != sorted(CHECKS)
            or goal_from("", proposal["goal"]) != proposal["goal"]
        ):
            raise ValueError("设计契约不匹配")
        validate(proposal["program"])
    workflows = capabilities.workflows()
    contracts = workflows["parametric"]
    phases = [contracts[2]]
    if gear:
        if proposal["goal"]["carrier"]:
            phases.append(workflows["modification"][2])
        phases.append(workflows["colorization"][2])
    phases.append(contracts[3])
    if any(
        name not in phase["allowed"]
        for name, phase in zip(proposal["actions"], phases, strict=True)
    ):
        raise ValueError("超出阶段授权")


def attempt(folder, goal, program, timeout):
    gear = "diameter" in goal
    if "bounds" in goal:
        mechanical.validate(goal, program)
    else:
        (planetary.validate if gear else validate)(program)
    env = {
        k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "LANG") if k in os.environ
    }
    env.update(HOME=str(folder), TMPDIR=str(folder), OPENBLAS_NUM_THREADS="1")
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-m", "fdm.core.solid_worker"],
            cwd=folder,
            env=env,
            input=json.dumps(dict(program=program, goal=goal)).encode(),
            timeout=timeout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("已达到建模时间上限") from exc
    if proc.returncode:
        raise ValueError("实体工作进程失败，请检查依赖和建模指令")
    report = C.load(folder / "report.json")
    checks = report.get("checks")
    if gear:
        from ..validators.motion import validate_report

        validate_report(goal, report)
    elif "bounds" in goal:
        mechanical.validate_report(goal, report)
    elif (
        not isinstance(checks, dict)
        or set(checks) != CHECKS
        or any(type(v) is not bool for v in checks.values())
    ):
        raise ValueError("复测证据不完整")
    return dict(
        report,
        program=program,
        failed=[k for k, v in checks.items() if not v],
        hashes={f: sha(folder / f) for f in (planetary.FILES if gear else FILES)[:-1]},
    )


def evidence(project, run_id):
    run, m, _ = load_run(project, run_id)
    hashes = m.get("agent_design", {}).get("files", {})
    folder = safe(
        run,
        "inputs/agent"
        if m.get("agent_design", {}).get("schema") == planetary.SCHEMA
        else "agent",
    )
    files = (
        planetary.FILES
        if m.get("agent_design", {}).get("schema") == planetary.SCHEMA
        else FILES
    )
    if set(hashes) != set(files) or any(
        not safe(folder, f).is_file() or sha(safe(folder, f)) != hashes[f]
        for f in files
    ):
        raise ValueError("模型证据缺失或已变化")
    if (
        not safe(run, "generate/source.glb").is_file()
        or sha(safe(run, "generate/source.glb")) != hashes["body.glb"]
    ):
        raise ValueError("当前模型与设计证据不一致")
    record = C.load(folder / "record.json")
    if m.get("agent_design", {}).get("schema") == mechanical.SCHEMA:
        plan = record["plan"]
        last = record["trace"][-1]
        mechanical.validate_report(plan["goal"], last)
        if (
            not all(last["checks"].values())
            or plan["id"] != m["agent_design"]["id"]
            or digest({k: v for k, v in plan.items() if k != "id"}) != plan["id"]
            or last["hashes"] != {k: hashes[k] for k in FILES[:-1]}
        ):
            raise ValueError("机械复测与产物不一致")
    return folder, record


def replay(project, token):
    for path in reversed(runs(project)):
        if C.load(path).get("agent_design", {}).get("id") == token:
            return dict(evidence(project, path.parent.name)[1], run_id=path.parent.name)


def pipeline_plan(root, ident, run_id):
    from dataclasses import replace
    from .run_service import plan_execution

    if not isinstance(run_id, str) or not run_id:
        raise ValueError("必须指定版本")
    project = C.project(root, ident)
    state = dialogue.conversation(project)
    if state["binding"]["run_id"] != run_id:
        raise ValueError("请重新选择活动版本")
    request = plan_execution(root, ident, run_id)
    plan = dict(
        schema="fdm.pipeline-task.v1",
        project=ident,
        run=run_id,
        context_id=state["context_id"],
        baseline=request.base_sha256,
        until=request.until,
    )
    return dict(plan, id=digest(plan)), replace(request, context_id=state["context_id"])


def confirm_pipeline(root, ident, plan):
    if not isinstance(plan, dict):
        raise ValueError("需要完整流程计划")
    expected, request = pipeline_plan(root, ident, plan.get("run"))
    if plan != expected:
        raise ValueError("流程计划或上下文已变化")
    dispatch(root, ident, request, True)
    return dict(id=plan["id"], run_id=request.run, status="stopped_at_gate")


def dispatch(root, ident, request, confirmed, on_gate=None):
    """Only trusted scheduling code can construct a Pipeline execution request."""
    from . import run_service

    if confirmed is not True:
        raise ValueError("需要单独确认执行计划")
    if isinstance(request, run_service.ExecutionRequest):
        if request.project != ident:
            raise ValueError("执行项目不一致")
        return run_service.run_to_gate(root, request, on_gate)
    return _design(root, ident, request, confirmed)


def execute(root, ident, proposal, confirmed):
    if not isinstance(proposal, dict):
        raise ValueError("需要完整设计计划")
    return dispatch(root, ident, proposal, confirmed)


def control(root, ident, token, action):
    """Pause at a worker boundary. Resuming never starts work or approves results."""
    if (
        not isinstance(token, str)
        or not re.fullmatch("[0-9a-f]{64}", token)
        or action not in ("pause", "resume", "cancel")
    ):
        raise ValueError("无效计划控制请求")
    project = C.project(root, ident)
    with lock(root):
        plan_path = safe(project, "harness/plans/" + token + ".json")
        if not plan_path.is_file() or replay(project, token):
            raise ValueError("计划不存在或已创建版本")
        proposal = C.load(plan_path)
        if digest(proposal) != token or proposal["schema"] != mechanical.SCHEMA:
            raise ValueError("仅控制已保存的机械计划")
        path = safe(project, "harness/control/" + token + ".json")
        current = C.load(path)["action"] if path.is_file() else None
        if current == "cancel" or (action == "resume" and current != "pause"):
            raise ValueError("计划已撤销或不在暂停状态")
        if action == "resume":
            # Resuming must not silently revive a worker still finishing a paused attempt.
            with lock(safe(project, "harness")):
                verify(project, dict(proposal, id=token), root, resuming=True)
        result = dict(id=token, action=action)
        C.dump(path, result)
        return result


def _design(root, ident, proposal, confirmed):
    if (
        confirmed is not True
        or not isinstance(proposal, dict)
        or not isinstance(proposal.get("id"), str)
    ):
        raise ValueError("需要确认完整设计计划")
    project = C.project(root, ident)
    token = proposal["id"]
    if (
        digest({k: v for k, v in proposal.items() if k != "id"}) != token
        or proposal.get("project") != ident
    ):
        raise ValueError("设计计划不匹配")
    if not safe(project, "harness/plans/" + token + ".json").is_file():
        raise ValueError("找不到已保存的计划")
    # Serialize CAD work across processes without blocking dialogue and other projects.
    with lock(safe(project, "harness")):
        if proposal.get("schema") == visual_plan.SCHEMA:
            return visual_plan.execute(root, project, proposal)
        return _execute(root, ident, project, proposal)


def _execute(root, ident, project, proposal):
    token = proposal["id"]
    with lock(root):
        old = replay(project, token)
        if old:
            return old
        verify(project, proposal, root)
    for name in proposal["actions"]:
        if capabilities.check(name)["available"] is not True:
            if proposal["schema"] == mechanical.SCHEMA:
                raise ValueError(
                    f"缺少 {name} 依赖，请安装 fdm-workbench[cad,reference]"
                )
            raise ValueError(
                "请安装 fdm-workbench[assembly]"
                if name.startswith("gear.")
                else "请安装 fdm-workbench[cad,reference]"
            )
    goal = proposal["goal"]
    program = proposal["program"]
    deadline = time.monotonic() + proposal["seconds"]
    trace = []
    with TemporaryDirectory() as tmp:
        for i in range(proposal["attempts"]):
            folder = Path(tmp) / str(i)
            folder.mkdir()
            report = attempt(
                folder, goal, program, max(0.01, deadline - time.monotonic())
            )
            if (
                "paint" in proposal
                and report["hashes"]["body.stl"] != proposal["paint"]["geometry"]
            ):
                raise ValueError("改色过程中几何发生变化，未提交")
            trace.append(report)
            if not report["failed"]:
                break
            if i + 1 == proposal["attempts"]:
                break
            if "bed" in report["failed"] and "dimensions" not in report["failed"]:
                break
            tried = [step["program"] for step in trace]
            if proposal["schema"] == mechanical.SCHEMA:
                repair = proposal["repairs"][i]
                if repair["on"] not in report["failed"]:
                    break
                report["repair"] = repair["on"]
                program = repair["program"]
                with lock(root):
                    verify(project, proposal, root)
            elif proposal["schema"] == planetary.SCHEMA:
                choices = [planetary.program_for(goal)]
                program = next((p for p in choices if p not in tried), None)
                if program is None or set(report["failed"]) - {
                    "clearance",
                    "motion",
                    "engagement",
                }:
                    break
                report["repair"] = "按冻结间隙重算三颗行星轮的扫掠包络"
            elif compile_box(goal) not in tried:
                program = compile_box(goal)
                report["repair"] = "按冻结外廓、壁厚和分格重新计算切除区域"
            elif assemble_box(goal) not in tried:
                program = assemble_box(goal)
                report["repair"] = "改用底板与独立侧板、隔板的并集构建"
            else:
                break
        record = dict(
            plan=proposal,
            trace=trace,
            status="blocked" if report["failed"] else "awaiting_review",
        )
        with lock(root):
            old = replay(project, token)
            if old:
                return old
            verify(project, proposal, root)
            if time.monotonic() > deadline:
                raise ValueError("设计执行超时")
            if report["failed"]:
                if proposal["schema"] in (planetary.SCHEMA, mechanical.SCHEMA):
                    record["diagnosis_id"] = save_diagnosis(project, record)
                C.dump(safe(project, "harness/failed/" + token + ".json"), record)
                return record
            run = create_run(root, ident, locked=True, agent_design=(folder, record))
            return dict(record, run_id=run.name)


def body_mapping(filament):
    from ..parts.contracts import stage_config

    return stage_config(
        dict(material_map={"__unassigned__": "body"}, filaments={"body": filament})
    )


def configure(pipe, record):
    goal = record["plan"]["goal"]
    size = (
        max(record["trace"][-1]["size_mm"])
        if "bounds" in goal
        else goal["diameter"]
        if "diameter" in goal
        else max(goal[k] for k in ("width", "depth", "height"))
    )
    stages = pipe["stages"]
    if "body_filament" in record["plan"]:
        stages["parts"].update(body_mapping(record["plan"]["body_filament"]))
    stages["analyze"]["manufacturability"]["target_max_dimension_mm"] = size
    stages["plan"]["policy"]["manufacturability"]["target_max_dimension_mm"] = size
    return size


def stage(staging, manifest, folder, record):
    gear = record["plan"]["schema"] == planetary.SCHEMA
    dest = staging / ("inputs/agent" if gear else "agent")
    dest.mkdir()
    for name, expected in record["trace"][-1]["hashes"].items():
        shutil.copyfile(folder / name, dest / name)
        if sha(dest / name) != expected:
            raise ValueError("候选已变化")
    C.dump(dest / "record.json", record)
    manifest["agent_design"] = dict(
        id=record["plan"]["id"],
        schema=record["plan"]["schema"],
        files={
            f: sha(dest / f)
            for f in (
                planetary.FILES
                if record["plan"]["schema"] == planetary.SCHEMA
                else FILES
            )
        },
    )
    if "body_filament" in record["plan"]:
        manifest["agent_design"]["body_filament"] = record["plan"]["body_filament"]
    if gear:
        manifest["agent_design"]["colors"] = record["plan"]["goal"]["colors"]
        manifest["inputs"].extend(
            dict(path="inputs/agent/" + name, sha256=value)
            for name, value in manifest["agent_design"]["files"].items()
        )
    mesh = staging / "generate/source.glb"
    shutil.copyfile(dest / "body.glb", mesh)
    manifest["stages"]["generate"].update(
        status="awaiting_review",
        artifacts=entries(staging, "generate"),
        manual_override=False,
        imported_at=now(),
        last_import_files={"source.glb": sha(mesh)},
    )
    manifest["status"] = "blocked"
    C.dump(staging / "manifest.json", manifest)


def add_commands(sp):
    path = sp.add_parser("capability", help="Inspect tool contracts and dependencies")
    path.add_argument("action", choices=["list", "describe", "check", "workflows"])
    path.add_argument("name", nargs="?")
    path.set_defaults(
        fn=lambda a: print(
            json.dumps(capabilities.discover(a.action, a.name), ensure_ascii=False)
        )
    )
    path = sp.add_parser("harness", help="Plan or confirm a parametric design")
    path.add_argument("project")
    group = path.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", metavar="PARAMETERS_JSON")
    group.add_argument("--pipeline-plan", metavar="RUN")
    group.add_argument("--confirm-pipeline", metavar="PIPELINE_PLAN_JSON")
    group.add_argument("--confirm", metavar="PLAN_JSON")
    group.add_argument("--inspect", metavar="RUN")
    for action in ("pause", "resume", "cancel"):
        group.add_argument("--" + action, metavar="PLAN_ID")
    path.add_argument(
        "--paint-blank",
        metavar="BLANK_3MF",
        help="With --inspect, transfer colors to a copy of an unsliced project",
    )
    path.add_argument("--output", metavar="NEW_3MF")
    path.set_defaults(fn=command)


def command(args):
    root = C.workspace()
    if args.paint_blank or args.output:
        from .gear_handoff import paint

        if not (
            args.inspect
            and args.paint_blank
            and args.output
            and Path(args.output).suffix.lower() == ".3mf"
        ):
            raise ValueError(
                "请提供 --inspect RUN --paint-blank BLANK --output NEW.3mf"
            )
        project = C.project(root, args.project)
        target = Path(args.output)
        if target.resolve().is_relative_to(project.resolve()):
            raise ValueError("请在项目目录之外保存工程副本")
        data, result = paint(project, args.inspect, Path(args.paint_blank).read_bytes())
        with target.open("xb") as stream:
            stream.write(data)
    elif args.pipeline_plan:
        result, _ = pipeline_plan(root, args.project, args.pipeline_plan)
    elif args.confirm_pipeline:
        import contextlib

        with contextlib.redirect_stdout(sys.stderr):
            result = confirm_pipeline(
                root, args.project, C.load(Path(args.confirm_pipeline))
            )
    elif args.pause or args.resume or args.cancel:
        action = next(k for k in ("pause", "resume", "cancel") if getattr(args, k))
        result = control(root, args.project, getattr(args, action), action)
    elif args.plan:
        result = plan(root, args.project, C.load(Path(args.plan)))
    elif args.confirm:
        result = execute(root, args.project, C.load(Path(args.confirm)), True)
    else:
        result = evidence(C.project(root, args.project), args.inspect)[1]
    print(json.dumps(result, ensure_ascii=False, indent=2))

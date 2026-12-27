"""Discoverable operations. Discovery never grants execution authority."""

from importlib.util import find_spec
from shutil import which

# Description, dependency probes, output type, verifier.
DELIVERY = {
    "delivery.production_draft": (
        ["project", "run", "baseline", "new_dir"],
        "confirm_draft",
        "unsigned project and receipt",
    ),
    "delivery.guide_risk": (
        [
            "project",
            "run",
            "baseline",
            "context_id",
            "index",
            "layer",
            "request_id",
            "archive",
        ],
        "user_input",
        "project dialogue",
    ),
    "delivery.inspect": (["project", "run"], "read_only", "none"),
    "delivery.diagnose": (
        ["project", "run", "baseline"],
        "confirm_diagnostic",
        "local estimate cache",
    ),
    "delivery.compare": (
        ["project", "run", "baseline", "sliced_3mf"],
        "read_only",
        "none",
    ),
    "delivery.feedback": (
        ["project", "run", "context_id", "baseline", "request_id", "observation"],
        "user_input",
        "project dialogue",
    ),
}
TOOLS = {
    "delivery.production_draft": (
        "生成待核对的单件工程和回执草稿",
        ["trimesh", "manifold3d", "config:delivery"],
        "unsigned project",
        "production.verify",
    ),
    "delivery.guide_risk": (
        "提交单色切片异常层供机械修订",
        ["numpy"],
        "slice_risk",
        "regional_metrics",
    ),
    "delivery.inspect": ("复核交付清单与风险", [], "fdm.delivery.v1", "gate.report"),
    "delivery.diagnose": (
        "单色 STL 诊断切片",
        ["trimesh", "manifold3d", "config:delivery"],
        "estimate",
        "slice_summary",
    ),
    "delivery.compare": (
        "比较装配与多色切片",
        ["trimesh"],
        "comparison",
        "compare_slice",
    ),
    "delivery.feedback": ("记录本版试打反馈", [], "observation", "observation"),
    "gear.carrier": (
        "构造轴、外圈止挡和保持架",
        ["manifold3d"],
        "assembly",
        "gear.motion",
    ),
    "gear.color": ("按零件分配材料色", ["trimesh"], "3MF", "gear.motion"),
    "gear.envelope": (
        "生成非圆行星轮和运动包络",
        ["manifold3d", "trimesh", "skimage", "PIL"],
        "3MF/STL/GLB",
        "gear.motion",
    ),
    "gear.motion": (
        "复核双色装配、运动与间隙",
        ["manifold3d", "trimesh"],
        "checks",
        "all_true",
    ),
    "cad": (
        "生成或复测变径件",
        ["cadquery"],
        "STEP/STL/measurements",
        "verify_dimensions",
    ),
    "recolor": ("按区域配色", ["numpy", "PIL"], "3MF", "verify_color_result"),
    "assembly": ("装配拆分", ["trimesh", "manifold3d"], "parts", "pipeline"),
    **{
        "mesh." + key: (
            label,
            ["manifold3d", "trimesh"],
            "GLB",
            "solid_and_protected_surface",
        )
        for key, label in (
            ("move", "移动零件"),
            ("scale", "缩放零件"),
            ("delete", "删除零件"),
            ("union", "融合实体"),
            ("chamfer", "长方体顶边倒角"),
        )
    },
    "mesh.drill": (
        "平板加厚和双通孔",
        ["manifold3d", "trimesh"],
        "GLB",
        "protected_volume",
    ),
    "visual.mount": (
        "精确双孔底座",
        ["manifold3d", "trimesh"],
        "GLB",
        "joint_and_holes",
    ),
    "visual.color": (
        "按参考方向投影配色并回读",
        ["trimesh", "PIL", "skimage"],
        "GLB",
        "face_colors",
    ),
    "visual.build": (
        "按冻结参考图生成轮廓候选",
        ["trimesh", "PIL", "skimage"],
        "GLB",
        "visual.compare",
    ),
    "visual.compare": (
        "多方向轮廓复测与差异定位",
        ["trimesh", "PIL", "skimage"],
        "views",
        "per_view_iou",
    ),
    "silhouette": ("轮廓建模", ["trimesh", "PIL", "skimage"], "GLB", "pipeline"),
    "blender": ("网格处理", ["exe:blender"], "mesh", "pipeline"),
    "bambu": ("切片", ["exe:bambu-studio"], "3MF", "verify_slice_evidence"),
    "comfy": ("生成模型", ["config:comfy"], "GLB", "pipeline"),
    "command": (
        "工作流配置的外部工具",
        ["config:command"],
        "stage artifacts",
        "pipeline",
    ),
    "dfam": ("可制造性分析和修正", ["exe:blender"], "mesh/report", "pipeline"),
    "parts": ("拆件", ["exe:blender"], "parts", "pipeline"),
    "slice-audit": ("复核切片", [], "report", "verify_slice_evidence"),
    "csg.build": (
        "组合长方体与圆柱体",
        ["cadquery", "trimesh"],
        "STEP/STL/GLB",
        "csg.measure",
    ),
    "csg.measure": (
        "复测实体、间隙、尺寸与探针",
        ["cadquery", "trimesh"],
        "checks",
        "all_true",
    ),
    "csg.translate": ("滑动间隙和卡扣瞬时干涉", ["cadquery"], "samples", "translation"),
    "csg.rotate": ("绕竖轴采样最小间距", ["cadquery"], "samples", "motion"),
    "solid.build": (
        "受限实体程序建模",
        ["cadquery", "trimesh"],
        "STEP/STL/GLB",
        "solid.measure",
    ),
    "solid.measure": (
        "复测尺寸、分格、实体与打印空间",
        ["cadquery", "trimesh"],
        "checks",
        "all_true",
    ),
}


def describe(name):
    if name not in TOOLS:
        raise ValueError("未知能力")
    description, deps, output, validator = TOOLS[name]
    if name in DELIVERY:
        required, permission, effects = DELIVERY[name]
        return dict(
            id=name,
            version=1,
            description=description,
            dependencies=deps,
            inputs="fdm delivery",
            input_contract=dict(type="object", required=required),
            outputs=output,
            validator=validator,
            permission=permission,
            effects=effects,
            recovery="recheck baseline",
        )
    design = name.startswith(("solid.", "gear.", "csg.", "visual.", "mesh."))
    return dict(
        id=name,
        version=1,
        description=description,
        dependencies=deps,
        inputs=(
            {
                "gear.carrier": "gear profiles + dimensions",
                "gear.color": "solids + palette",
                "gear.envelope": "planetary.v1",
                "gear.motion": "goal + 3MF/STL/GLB",
                "csg.build": "fdm.csg.v1",
                "csg.measure": "goal + STEP/STL/GLB",
                "csg.rotate": "rotation + STEP",
                "csg.translate": "slide + STEP",
                "visual.build": "fdm.visual.v1",
                "visual.compare": "frozen masks + GLB",
                "visual.color": "frozen views + GLB + palette",
                "visual.mount": "appearance + base",
                "mesh.drill": "selected surface + hole dimensions",
                "solid.build": "box-program.v1",
                "solid.measure": "goal + STEP/STL/GLB",
            }.get(
                name,
                "selection + millimetre instruction"
                if name.startswith("mesh.")
                else "AdapterContext",
            )
        ),
        input_contract=(
            dict(
                type="array",
                minItems=1,
                maxItems=16,
                first="box",
                subsequent=["add", "cut"],
                columns=["op", "x", "y", "z", "width", "depth", "height"],
                units="mm",
                coordinate_range=[-500, 500],
                size_range=[0.5, 500],
            )
            if name == "solid.build"
            else dict(
                type="object", required=["goal", "body.step", "body.stl", "body.glb"]
            )
            if name == "solid.measure"
            else dict(type="object", teeth=[12, 15, 18], offset_mm=[0.02, 1])
            if name == "gear.envelope"
            else dict(
                type="object", required=["goal", "body.3mf", "body.stl", "body.glb"]
            )
            if name == "gear.motion"
            else dict(type="object", required=["profiles", "goal"])
            if name == "gear.carrier"
            else dict(type="object", required=["solids", "colors"])
            if name == "gear.color"
            else dict(
                type="object",
                required=["goal", "program"],
                units="mm",
                operations=["box", "cut", "cylinder", "bore"],
            )
            if name == "csg.build"
            else dict(
                type="object", required=["goal", "body.step", "body.stl", "body.glb"]
            )
            if name in ("csg.measure", "csg.rotate", "csg.translate")
            else dict(
                type="object",
                required=["selection", "source.glb", "diameter", "pitch", "thickness"],
            )
            if name == "mesh.drill"
            else dict(
                type="object",
                required=["selection", "source.glb", "instruction"],
                units="mm",
            )
            if name.startswith("mesh.")
            else dict(type="object", required=["source.glb", "base"], units="mm")
            if name == "visual.mount"
            else dict(type="object", required=["views", "source.glb", "palette"])
            if name == "visual.color"
            else dict(type="object", required=["views", "source.glb", "min_iou"])
            if name == "visual.compare"
            else dict(type="object", required=["views", "depth", "min_iou"])
            if name.startswith("visual.")
            else dict(type="AdapterContext", options="frozen pipeline stage")
        ),
        outputs=output,
        validator=validator,
        permission="design" if design else "pipeline",
        effects="temporary files"
        if design
        else "configured adapter and stage artifacts",
        recovery="bounded rebuild"
        if design
        else ("resume by prompt_id only" if name == "comfy" else "explicit retry"),
    )


def check(name):
    info = describe(name)
    probes = {}
    for dep in info["dependencies"]:
        if dep.startswith("config:"):
            probes[dep] = None
        elif dep.startswith("exe:"):
            probes[dep] = True if which(dep[4:]) else None
        else:
            probes[dep] = find_spec(dep) is not None
    values = list(probes.values())
    return dict(
        info,
        probes=probes,
        available=False if False in values else None if None in values else True,
    )


def invoke(name, permission, action):
    info = describe(name)
    if permission != info["permission"]:
        raise ValueError("当前授权不能调用此能力")
    if permission == "design" and check(name)["available"] is not True:
        if name == "visual.mount" or name.startswith("mesh."):
            raise ValueError("请安装 fdm-workbench[assembly]")
        raise ValueError("请安装 fdm-workbench[cad,reference]")
    return action()


def workflows():
    routes = {
        "generative": ["comfy", "silhouette", "visual.build"],
        "parametric": ["csg.build", "solid.build", "cad", "gear.envelope"],
        "colorization": ["recolor", "gear.color", "visual.color"],
        "modification": [
            "blender",
            "assembly",
            "gear.carrier",
            *(key for key in TOOLS if key.startswith("mesh.")),
        ],
        "hybrid": ["cad", "blender", "recolor", "visual.build", "visual.mount"],
    }

    def phase(name, inputs, output, allowed, gate, failure="stop"):
        return dict(
            phase=name,
            inputs=inputs,
            output=output,
            allowed=allowed,
            gate=gate,
            failure=failure,
        )

    return {
        key: [
            phase("goal", "brief", "confirmed intent", [], "human"),
            phase("engineering", "intent", "constraints", [], "confirmed dimensions"),
            phase(
                "modeling", "constraints", "candidate", tools, "artifacts", "diagnose"
            ),
            phase(
                "verification",
                "candidate",
                "checks",
                [
                    "solid.measure",
                    "gear.motion",
                    "csg.measure",
                    "csg.rotate",
                    "csg.translate",
                ]
                if key == "parametric"
                else ["visual.compare", "dfam"]
                if key in ("generative", "hybrid")
                else ["dfam"],
                "all checks and human review",
                "return to modeling",
            ),
            phase(
                "optimization",
                "reviewed mesh",
                "parts",
                ["dfam", "parts", "delivery.inspect"],
                "manufacturability",
            ),
            phase(
                "slicing",
                "parts",
                "toolpath",
                [
                    "bambu",
                    "slice-audit",
                    "delivery.diagnose",
                    "delivery.compare",
                    "delivery.guide_risk",
                    "delivery.production_draft",
                ],
                "slice evidence",
            ),
            phase(
                "trial",
                "toolpath",
                "observations",
                ["delivery.feedback"],
                "human trial",
            ),
        ]
        for key, tools in routes.items()
    }


def discover(action="list", name=None):
    if action == "list":
        return [describe(k) for k in TOOLS]
    if action == "workflows":
        return workflows()
    if action in ("check", "describe"):
        return (check if action == "check" else describe)(name)
    raise ValueError("未知查询")


def guidance(design, session, manifest, pipe):
    """Read-only domain view. Never override the existing Run decision or authorize a tool."""
    route = manifest.get("route", design.get("route"))
    kind = design.get("text_kind")
    if (
        manifest.get("assembly_base")
        or manifest.get("spatial_edit")
        or manifest.get("geometry_repair")
    ):
        workflow = "modification"
    elif route == "recolor":
        workflow = "colorization"
    elif route == "hybrid":
        workflow = "hybrid"
    elif route == "parametric" or kind in (
        "organizer",
        "planetary",
        "mechanical",
        "engineering",
    ):
        workflow = "parametric"
    else:
        workflow = "generative"
    decision = session["next"]
    stage = decision.get("stage") or session["progress"].get("current_stage")
    config = pipe.get("stages", {}).get(stage, {})
    rec = manifest.get("stages", {}).get(stage, {})
    if not session["active_run"]:
        phase = "engineering" if workflow == "parametric" else "goal"
    elif stage in ("01_views", "source", "color-plan"):
        phase = "engineering"
    elif stage in ("package", "slice", "slice-audit", "06_package", "07_slice"):
        phase = "slicing"
    elif stage in ("parts", "plan", "manufacture", "05_parts", "03_mesh"):
        phase = "optimization"
    elif (
        stage in ("analyze", "review", "measure", "verify", "08_review")
        or rec.get("status") == "awaiting_review"
        or not stage
    ):
        phase = "verification"
    else:
        phase = "modeling"
    contract = next(row for row in workflows()[workflow] if row["phase"] == phase)
    tool = config.get("kind")
    missing = []
    if decision["action"] == "plan_design":
        missing = ["打印空间和已确认的设计计划"]
    elif decision["action"] == "inspect_invalid_evidence":
        missing = ["有效的冻结证据"]
    elif not session["active_run"]:
        missing = ["核对工程参数" if workflow == "parametric" else "创建版本"]
    elif stage:
        if not rec.get("artifacts"):
            missing = [
                item["path"]
                for item in config.get("outputs", [])
                if isinstance(item, dict) and "path" in item
            ]
            if not missing:
                missing = ["阶段产物"]
        if tool == "manual" or rec.get("status") == "awaiting_review":
            missing.append("人工审核")
    elif decision["action"] == "validate_run":
        missing = ["最终复核"]
    return dict(
        workflow=workflow,
        phase=phase,
        stage=stage,
        gate=contract["gate"],
        missing=missing,
        adapter=tool if tool in TOOLS else None,
        action=decision["action"],
        authorized=False,
    )

"""Discoverable operations. Discovery never grants execution authority."""

from importlib.util import find_spec
from shutil import which

# Description, dependency probes, output type, verifier.
TOOLS = {
    "cad": (
        "生成或复测变径件",
        ["cadquery"],
        "STEP/STL/measurements",
        "verify_dimensions",
    ),
    "recolor": ("按区域配色", ["numpy", "PIL"], "3MF", "verify_color_result"),
    "assembly": ("装配拆分", ["trimesh", "manifold3d"], "parts", "pipeline"),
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
    design = name.startswith("solid.")
    return dict(
        id=name,
        version=1,
        description=description,
        dependencies=deps,
        inputs=(
            {
                "solid.build": "box-program.v1",
                "solid.measure": "goal + STEP/STL/GLB",
            }.get(name, "AdapterContext")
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
        raise ValueError("请安装 fdm-workbench[cad,reference]")
    return action()


def workflows():
    routes = {
        "generative": ["comfy", "silhouette"],
        "parametric": ["solid.build", "cad"],
        "colorization": ["recolor"],
        "modification": ["blender", "assembly"],
        "hybrid": ["cad", "blender", "recolor"],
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
                ["solid.measure"] if key == "parametric" else ["dfam"],
                "all checks and human review",
                "return to modeling",
            ),
            phase(
                "optimization",
                "reviewed mesh",
                "parts",
                ["dfam", "parts"],
                "manufacturability",
            ),
            phase(
                "slicing",
                "parts",
                "toolpath",
                ["bambu", "slice-audit"],
                "slice evidence",
            ),
            phase("trial", "toolpath", "observations", [], "human trial"),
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

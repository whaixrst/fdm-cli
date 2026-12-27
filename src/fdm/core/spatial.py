"""Reviewable, version-bound spatial edits. Text alone never authorizes a write."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import common as C, dialogue
from .artifact import entries, safe, sha
from .project import create_run, REQUEST_ID
from .runtime import load_run, lock, now
from .selection import (
    load_surface,
    read_selection,
    resolve,
    reducer_surface,
    geometry_surface,
)
from .surface import surface_glb


def model(project, run):
    meta, glb, _, _ = load_surface(project, run)
    return dict(meta, glb=b64encode(glb).decode("ascii"))


def diameter_change(project, meta, target, text):
    from .cad import prepare

    key = target.get("parameter")
    if key not in ("bore_a", "bore_b"):
        raise ValueError("请直接点选 A 或 B 端内壁，当前仅支持修改内径")
    match = re.fullmatch(
        r"(?:请|帮我)?(?:把|将)?(?:这里|这个孔|此处|该孔)?的?(?:内径|直径)?"
        r"(扩大|增加|加大|减小|缩小|减少|改为|调整为|设为)(\d+(?:\.\d{1,3})?)(?:mm|毫米)",
        text,
    )
    if not match:
        raise ValueError(
            "请指定内径变化，如「直径增加0.3毫米」。壁厚保持不变，外径会随之变化。"
        )
    op, value = match.groups()
    previous = meta["parameters"][key]
    amount = float(value)
    if op in ("缩小", "减小", "减少"):
        amount *= -1
    final = round(amount if op in ("改为", "调整为", "设为") else previous + amount, 3)
    end = key[-1].upper()
    spec = prepare(project, f"{end}端内径改为{final:.3f}mm", meta["run"])
    wall = spec["parameters"]["wall"]
    summary = (
        f"{end} 端内径 {previous:g} → {final:g} mm · 外径 {previous + 2 * wall:g} → "
        f"{final + 2 * wall:g} mm · 壁厚保持 {wall:g} mm，过渡段联动，另一端不变"
    )
    return spec, summary, reducer_surface(spec["parameters"])[0]


def paint_change(source, meta, data, faces, text):
    from ..regions import resolve_regions, SCHEMA

    match = re.fullmatch(
        r"(?:请)?(?:把|将)?(?:这里|选区|这部分)?(?:改成|改为|换成|涂成|变成)?"
        r"(槽[1-8]|#[0-9a-fA-F]{6}|[红绿蓝黑白黄紫橙]色?)(?:[，,]?(?:其余|其他|其它)(?:地方)?(?:不动|保持不变|不变))?",
        text,
    )
    if not match:
        raise ValueError("请指定唯一颜色，例如「这里改成蓝色」或选择可用耗材")
    color = match[1]
    colors = meta["colors"]
    if color.startswith("槽"):
        slot = int(color[1])
    else:
        import colorsys

        def name(rgb):
            h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in bytes.fromhex(rgb[1:])))
            if v < 0.20:
                return "黑"
            if s < 0.15:
                return "白" if v > 0.85 else None
            return next(
                label
                for top, label in [
                    (15, "红"),
                    (40, "橙"),
                    (70, "黄"),
                    (165, "绿"),
                    (195, None),
                    (255, "蓝"),
                    (305, "紫"),
                    (345, None),
                    (361, "红"),
                ]
                if h * 360 < top
            )

        matches = [
            i + 1
            for i, c in enumerate(colors)
            if (
                c.lower() == color.lower()
                if color.startswith("#")
                else name(c) == color[0]
            )
        ]
        if len(matches) != 1:
            raise ValueError("没有唯一匹配的耗材，请选择下方实际颜色")
        slot = matches[0]
    if slot > len(colors):
        raise ValueError("工程中没有这个耗材槽")
    if all(data["slots"][i] == slot for i in faces):
        raise ValueError("选区已是这个颜色，请换一个颜色或重新选区")
    if len(faces) == meta["count"]:
        raise ValueError("局部改色需要保留未选区域，请缩小选区")
    if meta["kind"] == "mesh":
        import numpy as np
        from .visual_color import decode

        points = data["vertices"][data["faces"]].reshape(-1, 3)
        expected = np.array(data["slots"]) - 1
        expected[faces] = slot - 1
        mesh = surface_glb(points, colors, expected)
        if not np.array_equal(decode(mesh, points, colors), expected):
            raise ValueError("未选区域的面色发生变化")
        return (
            mesh,
            f"修改 {len(faces)} 个面的颜色为 {colors[slot - 1]}，保护其余面及全部几何",
            mesh,
        )
    plan = dict(
        schema=SCHEMA,
        source_sha256=meta["source"],
        regions=[dict(name="视窗选区", faces=faces, slot=slot)],
    )
    slots, report = resolve_regions(source, plan)
    summary = (
        f"槽 {slot} · {colors[slot - 1]} · 将改变 {report['changed_faces']} 面，"
        f"保护其余 {report['protected_faces']} 面，几何不变"
    )
    return plan, summary, surface_glb(data["points"], colors, [i - 1 for i in slots])


def smooth_change(source, data, faces, text):
    from ..validators.appearance import smooth_vertices, read_mesh
    from .mesh_edit import replace_geometry, verify_resources, displace
    import numpy as np

    offset = re.fullmatch(
        r"(?:这里|选区)?沿法线(外移|内移)([0-9]+(?:\.[0-9]+)?)%", text
    )
    if (
        not offset
        and not text.startswith("每单位")
        and not re.fullmatch(
            r"(?:请)?(?:把|将)?(?:这里|选区|这部分)?(?:再|局部)?平滑(?:一下|一点)?",
            text,
        )
    ):
        raise ValueError(
            "请说明要平滑、沿法线偏移还是修改零件。偏移需给方向和百分比，整件操作需注明每单位1毫米。"
        )
    raw = source.read_bytes()
    doc = json.loads(raw[20 : 20 + int.from_bytes(raw[12:16], "little")])
    if text.startswith("每单位") and (
        len(doc["meshes"]) != 1
        or len(doc["meshes"][0]["primitives"]) != 1
        or doc.get("materials")
        or sum("mesh" in n for n in doc["nodes"]) != 1
        or set(doc["meshes"][0]["primitives"][0]["attributes"]) - {"POSITION", "NORMAL"}
    ):
        raise ValueError("该操作会重新导出几何，仅支持无材质单网格")
    if text.startswith("每单位"):
        from .solid_edit import operation, modify

        name, _ = operation(text)
        if name == "drill":
            from .mount import modify
        from .capabilities import invoke

        return invoke("mesh." + name, "design", lambda: modify(data, faces, text))
    v, f = data["vertices"], data["faces"]
    keep = np.ones(len(f), dtype=bool)
    keep[faces] = False
    movable = np.zeros(len(v), dtype=bool)
    movable[f[faces].ravel()] = True
    movable[f[keep].ravel()] = False
    edges = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    edges, counts = np.unique(edges, axis=0, return_counts=True)
    movable[edges[counts != 2].ravel()] = False
    if offset:
        amount = float(offset[2]) / 100 * (1 if offset[1] == "外移" else -1)
        updated = displace(v, f, movable, amount)
        detail = f"沿法线{offset[1]}最长边的 {offset[2]}%"
    else:
        updated, _, report = smooth_vertices(v, f, movable, f[keep])
        detail = f"平滑 {report['moved_vertices']} 个内部顶点"
    with TemporaryDirectory() as folder:
        path = Path(folder) / "source.glb"
        path.write_bytes(replace_geometry(raw, v, f, updated))
        actual, indices = read_mesh(path)
        if (
            not np.array_equal(f, indices)
            or not np.array_equal(actual, updated)
            or not np.array_equal(actual[f[keep]], v[f[keep]])
        ):
            raise ValueError("输出网格或保护区复测未通过")
        mesh = path.read_bytes()
        verify_resources(raw, mesh)
    summary = f"{detail} · {int(keep.sum())} 个保护面位置不变，保留原材质与纹理资源"
    return mesh, summary, geometry_surface(updated, f)


def _candidate(project, token):
    state = dialogue.conversation(project)
    messages = state["messages"]
    row = messages[-1] if messages else {}
    instruction = row.get("text", "")
    if (
        len(messages) >= 2
        and row.get("role") == "agent"
        and row.get("kind") == "proposal"
        and row.get("target") is None
        and row.get("reply_to") == messages[-2]["id"]
        and row.get("binding") == state["binding"]
    ):
        row = messages[-2]
    if (
        token != state["context_id"]
        or row.get("role") != "user"
        or not row.get("selection")
        or row["binding"] != state["binding"]
    ):
        raise ValueError("需求或版本已变化，请重新选择并发送")
    meta, original, source, data = load_surface(project, state["binding"]["run_id"])
    selection = read_selection(project, row["selection_id"])
    if meta.get("mount"):
        raise ValueError(
            "此选区关联安装底座，请让 Agent 重排混合建模计划，重新检查连接和双孔，不能直接变形"
        )
    if meta.get("parts"):
        raise ValueError("已记录所选齿轮。请在上方重新生成设计计划，复测联动间隙。")
    target = resolve(meta, selection)
    text = re.sub(r"\s+", "", instruction).rstrip("。")
    if "外径" in row["text"] and meta["kind"] == "cad":
        raise ValueError(
            "当前操作会联动改变外径，无法同时锁定外径和壁厚，请先核对修改要求"
        )
    if meta["kind"] == "paint":
        _, manifest, _ = load_run(project, meta["run"])
        if manifest["stages"]["source"]["status"] != "approved":
            raise ValueError("请先在阶段详情确认原始 3MF，再生成改色分支")
    if meta["kind"] == "cad":
        change, summary, glb = diameter_change(project, meta, target, text)
    elif meta["kind"] == "paint" or "slots" in data:
        change, summary, glb = paint_change(
            source, meta, data, selection["faces"], text
        )
    else:
        _, parent, pipeline = load_run(project, meta["run"])
        if (
            parent.get("agent_design")
            or pipeline["stages"]["generate"]["kind"] != "manual"
        ):
            raise ValueError("请将选区和要求交给 Agent 重排设计计划，复测原有约束")
        change, summary, glb = smooth_change(source, data, selection["faces"], text)
    receipt = dict(
        context_id=token,
        message=row["id"],
        selection=row["selection_id"],
        parent=meta["run"],
        source=meta["source"],
        path=meta["path"],
        kind=meta["kind"],
        change=sha256(change).hexdigest()
        if isinstance(change, bytes)
        else dialogue._hash(change),
        preview=sha256(glb).hexdigest(),
        summary=summary,
    )
    if meta["kind"] == "mesh" and text.startswith("每单位"):
        from ..validators.spatial import screen_solids

        config = pipeline["stages"].get("analyze", {}).get("manufacturability")
        screening = screen_solids(data, change, config)
        from .solid_edit import operation

        receipt["tool"] = "mesh." + operation(text)[0]
        receipt["topology_changed"] = True
    if meta["kind"] == "mesh" and "slots" in data:
        from .visual_color import review_revision

        receipt["face_color"] = True
        receipt["review"] = review_revision(project, meta["run"], data, change)
    from ..validators.spatial import compare

    receipt["comparison"] = compare(
        original,
        glb,
        selection.get("protected", []),
        receipt.get("topology_changed", False),
        "mm" if meta["kind"] == "cad" or text.startswith("每单位") else "模型单位",
    )
    if receipt.get("topology_changed"):
        receipt["comparison"]["screening"] = screening
    if dialogue.conversation(project)["context_id"] != token:
        raise ValueError("生成候选时设计发生变化，请重新选择")
    return receipt, change, glb


def preview(project, token):
    receipt, _, glb = _candidate(project, token)
    return dict(
        id=dialogue._hash(receipt),
        kind=receipt["kind"],
        topology_changed=receipt.get("topology_changed", False),
        tool=receipt.get("tool"),
        comparison=receipt["comparison"],
        summary=receipt["summary"],
        glb=b64encode(glb).decode("ascii"),
    )


def stage_mesh(project, staging, manifest, mesh):
    """Publish the checked mesh with its fresh Run, before the staging rename."""
    edit = manifest["spatial_edit"]
    _, parent, pipe = load_run(project, edit["parent"])
    stage = pipe["stages"]["generate"]
    if (
        stage["kind"] != "manual"
        or manifest["pipeline_sha256"] != parent["pipeline_sha256"]
        or manifest["design_sha256"] != parent["design_sha256"]
        or manifest["inputs"] != parent["inputs"]
    ):
        raise ValueError("局部编辑需要相同设计、素材和手动 GLB 流程")
    path = safe(staging, "generate/source.glb")
    path.write_bytes(mesh)
    if sha(path) != edit["change"]:
        raise ValueError("编辑后模型已变化")
    manifest["stages"]["generate"].update(
        status="awaiting_review",
        artifacts=entries(staging, "generate"),
        manual_override=False,
        imported_at=now(),
        last_import_files={"source.glb": edit["change"]},
    )
    manifest["status"] = "blocked"
    C.dump(staging / "manifest.json", manifest)


def apply(workspace, ident, request):
    from .execution import approve, execute, import_artifacts
    from .session import runs
    from ..adapters.cad import verify_dimensions
    from ..adapters.recolor import verify_color_result

    rid = request.get("request_id")
    if (
        request.get("confirmed") is not True
        or not isinstance(rid, str)
        or not REQUEST_ID.fullmatch(rid)
    ):
        raise ValueError("请明确确认本次修改")
    with lock(workspace):
        project = C.project(workspace, ident)
        for path in runs(project):
            old = C.load(path)
            if old.get("creation_request_id") == rid:
                if old.get("spatial_edit", {}).get("request") != dialogue._hash(
                    request
                ):
                    raise ValueError("重复请求的内容不同")
                if not old.get("edit_verified"):
                    raise ValueError("已生成版本但复核未结束，请查看该版本的执行记录")
                return path.parent.name
        receipt, change, _ = _candidate(project, request["context_id"])
        if dialogue._hash(receipt) != request["proposal"]:
            raise ValueError("候选已过期")
        receipt["request"] = dialogue._hash(request)
        options = dict(request_id=rid, locked=True, spatial_edit=receipt)
        kind = receipt["kind"]
        if kind == "cad":
            options.update(
                cad_request=change["request"],
                cad_parent=receipt["parent"],
                cad_confirmation=change,
            )
        elif kind == "paint":
            if request.get("approve_paint") is not True or any(
                not isinstance(request.get(k), str) or not request[k].strip()
                for k in ("by", "note")
            ):
                raise ValueError("请核对源工程与改色预览，填写审核人和意见")
            base = dict(
                run_id=receipt["parent"],
                sha256=dialogue.conversation(project)["binding"]["manifest_sha256"],
            )
            if receipt["path"] == "recolor/model.3mf":
                base["painted"] = True
            options.update(route="recolor", recolor_base=base)
        elif receipt.get("face_color"):
            from .visual_color import revise

            options.update(
                candidate_id=revise(
                    project,
                    receipt["parent"],
                    receipt["source"],
                    change,
                    receipt["summary"],
                    receipt["review"],
                )
            )
        else:
            options.update(edited_mesh=change)
        child = create_run(workspace, ident, **options)
        args = SimpleNamespace(project=ident, run=child.name)
        flags = dict(locked=True, workspace=workspace)
        if kind == "cad":
            args.target = "measure"
            execute(args, **flags)
            verify_dimensions(child, C.load(child / "manifest.json"))
        elif kind == "paint":
            source = child / "source/source.3mf"
            if sha(source) != receipt["source"]:
                raise ValueError("源工程已变化")
            args.by, args.note = request["by"], request["note"]
            args.stage = "source"
            approve(args, **flags)
            args.stage = "color-plan"
            with TemporaryDirectory() as folder:
                plan = Path(folder) / "color-plan.json"
                C.dump(plan, change)
                args.files = [str(plan)]
                import_artifacts(args, **flags)
            approve(args, **flags)
            args.target = "recolor"
            execute(args, **flags)
            verify_color_result(
                child,
                C.load(child / "manifest.json"),
                source,
                child / "color-plan/color-plan.json",
                child / "recolor/model.3mf",
                child / "recolor/color-report.json",
            )
        manifest = C.load(child / "manifest.json")
        manifest["edit_verified"] = True
        C.dump(child / "manifest.json", manifest)
        return child.name

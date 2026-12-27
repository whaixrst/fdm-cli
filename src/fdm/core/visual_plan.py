"""Registered multi-view reconstruction. Successful plans publish drafts only."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import capabilities, candidates, common as C, dialogue
from .artifact import safe, sha
from .runtime import lock
from ..adapters.base import AdapterContext
from ..adapters.registry import get_adapter
from ..adapters.silhouette import check_views, masks
from ..validators.appearance import compare, read_mesh

SCHEMA = "fdm.visual.v1"


def proposal(project, params):
    from .harness import digest

    if set(params) == {"mount_selection"}:
        from .mount import revision

        goal, info, previous = revision(project, params["mount_selection"])
        plan = proposal(project, goal)
        if (
            previous["references"] != plan["references"]
            or previous["design"] != plan["design"]
        ):
            raise ValueError("原参考图或设计已经变化，请重新规划")
        return dict(plan, revision=info, planner="selection")
    if "base" in params:
        from .mount import validate

        validate(params["base"])
        if "palette" in params:
            raise ValueError("底座合并暂不支持面色，请分开核对")
    if "palette" in params:
        from .visual_color import validate

        validate(params["palette"])
    if set(params) - {"palette", "base", "regions"} != {"views", "depth", "min_iou"}:
        raise ValueError("请指定参考方向、初稿厚度比例和各视图最低轮廓重合率")
    if not isinstance(params["views"], list) or not all(
        isinstance(v, str) for v in params["views"]
    ):
        raise ValueError("参考方向无效")
    views = sorted(check_views(params["views"]))
    from ..validators.projection import validate_regions

    validate_regions(params.get("regions", []), views, params.get("palette"))
    design = C.load(safe(project, "design.json"))
    if (
        design["route"] != "reconstruction"
        or design.get("text_kind")
        or "front" not in views
        or not {"left", "right"}.intersection(views)
        or type(params["min_iou"]) not in (int, float)
        or not 0 < params["min_iou"] <= 1
        or type(params["depth"]) not in (int, float)
        or not 0.05 <= params["depth"] <= 1
    ):
        raise ValueError("需要参考图项目、正面与侧面、5%–100% 厚度及有效重合率")
    refs = {}
    for name in views:
        path = safe(project, f"references/original/{name}.png")
        if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("缺失或过大的参考图 " + name)
        refs[name] = sha(path)
    return dict(
        schema=SCHEMA,
        goal=dict(params, views=views),
        references=refs,
        design=digest(design),
        actions=["visual.build", "visual.compare"]
        + (
            ["visual.color"]
            if "palette" in params
            else ["visual.mount"]
            if "base" in params
            else []
        ),
        checks=["per_view_iou", "human_review"]
        + (["region_coverage"] if params.get("regions") else [])
        + (
            ["face_colors"]
            if "palette" in params
            else ["joint_and_holes"]
            if "base" in params
            else []
        ),
        planner="external",
    )


def verify(project, plan):
    from .harness import digest

    expected = proposal(
        project,
        {"mount_selection": plan["revision"]["selection"]}
        if "revision" in plan
        else plan["goal"],
    )
    if (
        any(plan.get(k) != v for k, v in expected.items())
        or plan["attempts"] != 2
        or plan["workflow"]
        != ("hybrid" if "base" in expected["goal"] else "generative")
        or plan["seconds"] != 90
        or plan["project"] != C.load(project / "design.json")["id"]
        or plan["context_id"] != dialogue.conversation(project)["context_id"]
        or digest({k: v for k, v in plan.items() if k != "id"}) != plan["id"]
    ):
        raise ValueError("参考图、约束或设计版本已变化")


def failure(project, context_id):
    path = safe(project, "harness/visual-failure.json")
    if path.is_file():
        row = C.load(path)
        if row["plan"]["context_id"] == context_id:
            try:
                verify(project, row["plan"])
            except (ValueError, OSError):
                return None
            return row


def execute(root, project, plan):
    from .harness import verify as verify_plan
    import time

    goal = plan["goal"]
    views = goal["views"]
    deadline = time.monotonic() + plan["seconds"]
    with lock(root):
        verify_plan(project, plan)
        base = safe(project, candidates.ROOT)
        base.mkdir(parents=True, exist_ok=True)
        saved = safe(project, "harness/visual/" + plan["id"] + ".json")
        if saved.is_file():
            saved_result = C.load(saved)
            folder, row = candidates.read(project, saved_result["id"])
            if row["origin"]["plan"] != plan:
                raise ValueError("候选与当前计划不匹配")
            return dict(
                status="candidate",
                id=folder.name,
                trace=row["origin"]["trace"],
                paint=row["origin"].get("paint"),
                base=row["origin"].get("base"),
            )
    with TemporaryDirectory(dir=base) as tmp:
        folder = Path(tmp) / "draft"
        inputs = folder / "inputs"
        (inputs / "original").mkdir(parents=True)
        from .harness import digest

        design = C.load(safe(project, "design.json"))
        if digest(design) != plan["design"]:
            raise ValueError("设计已变化")
        C.dump(folder / "design.json", design)
        for name in views:
            source = safe(project, f"references/original/{name}.png")
            copy = inputs / "original" / (name + ".png")
            shutil.copyfile(source, copy)
            if sha(copy) != plan["references"][name]:
                raise ValueError("参考图内容已变化")
        refs = masks(inputs, views)
        trace = []
        paint = None
        for engine in ("extrude", "hull"):
            options = dict(operation=engine, views=views)
            if engine == "extrude":
                options["depth"] = goal["depth"]
            if time.monotonic() > deadline:
                raise ValueError("已达到建模时间上限")
            ctx = AdapterContext(root, project, folder, ".", options, {}, {})
            capabilities.invoke(
                "visual.build", "design", lambda: get_adapter("silhouette").execute(ctx)
            )
            vertices, faces = read_mesh(folder / "source.glb")
            quality = capabilities.invoke(
                "visual.compare",
                "design",
                lambda: compare(folder, vertices, faces, refs, registered=True),
            )
            failed = [v for v in views if quality["views"][v]["iou"] < goal["min_iou"]]
            trace.append(
                dict(
                    engine=engine,
                    views=quality["views"],
                    failed_views=failed,
                    source_sha256=sha(folder / "source.glb"),
                )
            )
            if not failed and "palette" in goal:
                from .visual_color import project as color

                paint = capabilities.invoke(
                    "visual.color",
                    "design",
                    lambda: color(
                        folder,
                        views,
                        vertices,
                        faces,
                        goal["palette"],
                        goal.get("regions", []),
                    ),
                )
                read_mesh(folder / "source.glb")
                trace[-1]["paint"] = paint
                if paint["failed_regions"]:
                    failed = True
            if not failed:
                break
        mount = None
        if not failed and "base" in goal:
            from .mount import combine

            try:
                mount = capabilities.invoke(
                    "visual.mount",
                    "design",
                    lambda: combine(folder, vertices, faces, goal["base"]),
                )
                if "revision" in plan:
                    from .mount import check_revision

                    check_revision(project, folder, plan["revision"])
            except ValueError as exc:
                trace[-1]["mount_failure"] = str(exc)
                failed = True
            if mount:
                quality["triangles"] = len(read_mesh(folder / "source.glb")[1])
                quality["projection"] = "appearance_before_mount"
        with lock(root):
            verify_plan(project, plan)
            if time.monotonic() > deadline:
                raise ValueError("已达到建模时间上限")
            if failed:
                result = dict(status="blocked", plan=plan, trace=trace)
                C.dump(safe(project, "harness/visual-failure.json"), result)
                return result
            names = (
                ["design.json", "source.glb"]
                + [f"inputs/original/{v}.png" for v in views]
                + [v + ".png" for v in views]
            )
            record = dict(
                schema=candidates.SCHEMA,
                project=plan["project"],
                views=views,
                origin=dict(
                    engine="visual",
                    plan=plan,
                    trace=trace,
                    base=mount,
                    paint=paint,
                    palette=goal.get("palette"),
                ),
                registered=mount is None,
                quality=quality,
                files={name: sha(folder / name) for name in names},
            )
            C.dump(folder / "candidate.json", record)
            key = sha(folder / "candidate.json")
            dest = safe(base, key)
            if dest.exists():
                candidates.read(project, key)
            else:
                folder.rename(dest)
            C.dump(saved, dict(id=key))
            safe(project, "harness/visual-failure.json").unlink(missing_ok=True)
            return dict(
                status="candidate", id=key, trace=trace, paint=paint, base=mount
            )

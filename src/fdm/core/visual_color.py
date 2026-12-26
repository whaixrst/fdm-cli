"""Face colours for registered visual drafts. No slicer/material assignment."""

import re
from .surface import surface_glb
from ..adapters.silhouette import dependencies, SIZE


def validate(palette):
    if (
        not isinstance(palette, list)
        or not 2 <= len(palette) <= 8
        or not all(
            isinstance(c, str) and re.fullmatch("#[a-fA-F0-9]{6}", c) for c in palette
        )
        or len(set(c.upper() for c in palette)) != len(palette)
    ):
        raise ValueError("需要 2–8 个不同的 #RRGGBB 颜色")


def decode(raw, points, palette):
    """Accept only the exact flat triangle encoding, including positions and colours."""
    import numpy as np

    validate(palette)
    if len(raw) < points.nbytes:
        raise ValueError("缺少面色")
    colors = np.frombuffer(raw[-points.nbytes :], dtype="<f4").reshape(-1, 3, 3)[:, 0]
    rgb = np.array([list(bytes.fromhex(c[1:])) for c in palette]) / 255
    linear = np.where(
        rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4
    ).astype("<f4")
    slots = np.full(len(colors), -1)
    for index, color in enumerate(linear):
        slots[(colors == color).all(axis=1)] = index
    if (slots < 0).any() or surface_glb(points, palette, slots) != raw:
        raise ValueError("配色文件的几何或颜色不一致")
    return slots


def project(folder, views, vertices, faces, palette, regions=()):
    from ..validators.projection import AXES, frontmost, evaluate

    np, _, Image, _ = dependencies()
    tri = vertices[faces]
    centers = tri.mean(1)
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    evidence = {}
    rgb = np.array([list(bytes.fromhex(c[1:])) for c in palette])
    best = np.full(len(faces), -np.inf)
    slots = np.zeros(len(faces), dtype=int)
    for view in ["front", *(v for v in views if v != "front")]:
        axis, sign = AXES[view]
        facing = sign * normals[:, axis]
        u = centers[:, 2 - axis] * (-1 if view in ("back", "right") else 1)
        xy = np.clip(
            ((np.column_stack((u, -centers[:, 1])) + 0.5) * SIZE).astype(int),
            0,
            SIZE - 1,
        )
        with Image.open(folder / "inputs" / "original" / (view + ".png")) as image:
            pixels = np.asarray(
                image.convert("RGBA").resize((SIZE, SIZE), Image.Resampling.BOX)
            )
        visible, owners = frontmost(tri, view)
        evidence[view] = (owners, pixels, int(((facing > 0) & ~visible).sum()))
        pixels = pixels[xy[:, 1], xy[:, 0]]
        use = visible & (facing > 0) & (facing > best) & (pixels[:, 3] >= 128)
        best[use] = facing[use]
        slots[use] = ((pixels[use, None, :3] - rgb) ** 2).sum(2).argmin(1)
        if view == "front":
            initial = slots.copy()
    if not np.isfinite(best).any():
        raise ValueError("无可用配色投影")
    path = folder / "source.glb"
    points = tri.reshape(-1, 3)
    # Independently read the initial coat before correcting mismatched faces.
    path.write_bytes(surface_glb(points, palette, initial))
    before = decode(path.read_bytes(), points, palette)
    mask = before != slots
    if mask.any():
        before[mask] = slots[mask]
        path.write_bytes(surface_glb(points, palette, before))
    after = decode(path.read_bytes(), points, palette)
    if not np.array_equal(after, slots):
        raise ValueError("投影面色复测未通过")
    reports = {}
    for view, (owners, pixels, hidden) in evidence.items():
        report = evaluate(
            owners, after, pixels, rgb, [r for r in regions if r["view"] == view]
        )
        reports[view] = dict(report, occluded_faces=hidden)
    return dict(
        missing_views=sorted(set(AXES) - set(views)),
        views=reports,
        failed_regions=[
            r
            for report in reports.values()
            for r in report.get("regions", [])
            if not r["passed"]
        ],
        corrected_faces=int(mask.sum()),
        counts=np.bincount(after, minlength=len(palette)).tolist(),
        unmapped=int((~np.isfinite(best)).sum()),
        palette=palette,
    )


def review_revision(project, run_id, data, mesh):
    """Repeat any named coverage checks using the parent candidate's frozen views."""
    from .runtime import load_run
    from . import candidates
    from ..validators.projection import frontmost, evaluate, validate_regions

    _, manifest, _ = load_run(project, run_id)
    folder, record = candidates.read(project, manifest["candidate_id"])
    origin = record["origin"]
    regions = origin.get(
        "regions", origin.get("plan", {}).get("goal", {}).get("regions", [])
    )
    if not regions:
        return {}
    palette = origin["palette"]
    validate_regions(regions, record["views"], palette)
    np, _, Image, _ = dependencies()
    tri = data["vertices"][data["faces"]]
    slots = decode(mesh, tri.reshape(-1, 3), palette)
    rgb = np.array([list(bytes.fromhex(c[1:])) for c in palette])
    results = []
    for view in sorted({r["view"] for r in regions}):
        with Image.open(folder / "inputs" / "original" / (view + ".png")) as image:
            pixels = np.asarray(
                image.convert("RGBA").resize((SIZE, SIZE), Image.Resampling.BOX)
            )
        _, owners = frontmost(tri, view)
        report = evaluate(
            owners, slots, pixels, rgb, [r for r in regions if r["view"] == view]
        )
        for r in report["regions"]:
            if not r["passed"]:
                raise ValueError(
                    f"{view} 的「{r['name']}」改色后覆盖率不足，请调整选区或重新规划"
                )
            results.append(r)
    return dict(regions=regions, region_results=results)


def revise(project, run_id, source, mesh, summary, review):
    from tempfile import TemporaryDirectory
    from pathlib import Path
    import shutil
    from . import candidates, common as C
    from .runtime import load_run
    from .artifact import safe, sha

    _, manifest, _ = load_run(project, run_id)
    key = manifest["candidate_id"]
    base, record = candidates.read(project, key)
    if record["files"]["source.glb"] != source:
        raise ValueError("源候选已变化")
    root = safe(project, candidates.ROOT)
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp) / "draft"
        folder.mkdir()
        for name, digest in record["files"].items():
            if name == "source.glb":
                continue
            path = safe(folder, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(safe(base, name), path)
            if sha(path) != digest:
                raise ValueError("源候选已变化")
        (folder / "source.glb").write_bytes(mesh)
        record["files"]["source.glb"] = sha(folder / "source.glb")
        record["origin"] = dict(
            engine="visual",
            color_parent=key,
            **review,
            summary=summary,
            palette=record["origin"]["palette"],
        )
        C.dump(folder / "candidate.json", record)
        token = sha(folder / "candidate.json")
        dest = safe(root, token)
        if dest.exists():
            candidates.read(project, token)
        else:
            folder.rename(dest)
        return token

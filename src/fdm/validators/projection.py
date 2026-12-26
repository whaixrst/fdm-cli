"""Orthographic visibility and region checks on registered, Y-up draft meshes."""

from ..adapters.silhouette import SIZE

AXES = {"front": (2, 1), "back": (2, -1), "left": (0, -1), "right": (0, 1)}


def frontmost(tri, view):
    """Intersect projected face centres and pixel centres with nearby triangles."""
    import numpy as np

    axis, sign = AXES[view]
    xy = tri[:, :, [2 - axis, 1]].astype(float)
    xy *= [-1 if view in ("back", "right") else 1, -1]
    xy = (xy + 0.5) * SIZE
    z = tri[:, :, axis].astype(float) * sign
    centers = xy.mean(axis=1)
    grid = np.indices((SIZE, SIZE))[::-1].reshape(2, -1).T + 0.5
    queries = np.vstack([centers, grid])
    cells = np.floor(queries).astype(int).clip(0, SIZE - 1)
    bins = cells[:, 1] * SIZE + cells[:, 0]
    order = bins.argsort()
    counts = np.bincount(bins, minlength=SIZE**2)
    first = counts.cumsum() - counts
    lo = np.floor(xy.min(axis=1)).astype(int).clip(0, SIZE - 1)
    hi = np.floor(xy.max(axis=1)).astype(int).clip(0, SIZE - 1)
    width, height = (hi - lo + 1).T
    a, b, c = xy.transpose(1, 0, 2)

    def cross(u, v):
        return u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]

    ab, ac = b - a, c - a
    det = cross(ab, ac)
    sizes = np.where(abs(det) > 1e-12, width * height, 0)
    if sizes.sum() > 3000000:
        raise ValueError("投影过于复杂，请先简化网格")
    ids = np.repeat(np.arange(len(tri)), sizes)
    offset = np.arange(len(ids)) - np.repeat(sizes.cumsum() - sizes, sizes)
    keys = (lo[ids, 1] + offset // width[ids]) * SIZE + lo[ids, 0] + offset % width[ids]
    weights = counts[keys]
    if weights.sum() > 12000000:
        raise ValueError("投影重叠过多，请先简化网格")
    depth = np.full(len(queries), -np.inf)
    owners = np.full(len(queries), -1)
    # Bound the temporary point/triangle arrays even on dense views.
    ends = weights.cumsum()
    start = 0
    while start < len(ids):
        stop = int(
            np.searchsorted(
                ends, (ends[start - 1] if start else 0) + 250000, side="right"
            )
        )
        stop = max(start + 1, stop)
        w = weights[start:stop]
        i = np.repeat(ids[start:stop], w)
        q = order[
            np.repeat(first[keys[start:stop]], w)
            + np.arange(len(i))
            - np.repeat(w.cumsum() - w, w)
        ]
        start = stop
        p = queries[q] - a[i]
        u = cross(p, ac[i]) / det[i]
        v = cross(ab[i], p) / det[i]
        inside = (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8)
        q, i, u, v = (x[inside] for x in (q, i, u, v))
        d = z[i, 0] * (1 - u - v) + z[i, 1] * u + z[i, 2] * v
        np.maximum.at(depth, q, d)
        near = d == depth[q]
        owners[q[near]] = i[near]
    visible = np.isfinite(depth[: len(tri)]) & (z.mean(1) >= depth[: len(tri)] - 1e-7)
    return visible, owners[len(tri) :].reshape(SIZE, SIZE)


def validate_regions(regions, views, palette):
    if not isinstance(regions, list) or len(regions) > 24:
        raise ValueError("每次最多 24 个验收区域")
    seen = set()
    for r in regions:
        if (
            not palette
            or not isinstance(r, dict)
            or set(r) != {"name", "view", "box", "slot", "minimum"}
            or not isinstance(r["name"], str)
            or not 0 < len(r["name"].strip()) <= 64
            or r["view"] not in views
            or (r["view"], r["name"]) in seen
            or type(r["slot"]) is not int
            or not 1 <= r["slot"] <= len(palette)
            or type(r["minimum"]) not in (float, int)
            or not 0 < r["minimum"] <= 1
            or not isinstance(r["box"], list)
            or len(r["box"]) != 4
            or not all(type(i) is int and 0 <= i <= SIZE for i in r["box"])
            or r["box"][0] >= r["box"][2]
            or r["box"][1] >= r["box"][3]
        ):
            raise ValueError("请核对区域名称、方向、96 格坐标、色号和覆盖率")
        seen.add((r["view"], r["name"]))


def evaluate(owners, slots, pixels, palette, regions):
    """Read back visible colours against reference pixels, counting missing geometry."""
    import numpy as np

    projected = np.where(owners >= 0, slots[owners], -1)
    ref = pixels[:, :, 3] >= 128
    expected = ((pixels[:, :, None, :3] - palette) ** 2).sum(axis=3).argmin(axis=2)
    mismatch = ref & (projected != expected)
    y, x = np.where(mismatch)
    report = dict(
        reference_pixels=int(ref.sum()),
        mismatch_pixels=len(x),
        mismatch_box=[int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1)]
        if len(x)
        else None,
    )
    for r in regions:
        x0, y0, x1, y1 = r["box"]
        patch = np.s_[y0:y1, x0:x1]
        target = ref[patch] & (expected[patch] == r["slot"] - 1)
        total = int(target.sum())
        matched = int((target & ~mismatch[patch]).sum())
        report.setdefault("regions", []).append(
            dict(
                **r,
                matched=matched,
                total=total,
                passed=bool(total and matched / total >= r["minimum"]),
            )
        )
    return report

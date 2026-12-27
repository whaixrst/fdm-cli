"""Conservative screening of straight support extraction from actual deposited paths."""

from math import isfinite
from ..slicing.motion import MAX_GCODE_BYTES, scan_plate

MAX_SEGMENTS = 250000
MAX_CELLS = 24_000_000


class Incomplete(ValueError):
    pass


def unknown(reason):
    return dict(status="unknown", reason=reason, directions=[], physical_verified=False)


def assess(stream, profile, used, nozzle):
    """Only classify fully labelled linear deposition. Keep missing evidence explicit."""
    if used is None or not isfinite(nozzle) or not 0.05 <= nozzle <= 2:
        return unknown("缺少有效喷嘴或支撑记录。")
    segments = []
    supports = 0
    arcs = False

    def add(z, start, end, tool, feature, motion):
        nonlocal supports, arcs
        if not feature or feature == "custom":
            raise Incomplete("沉积路径缺少有效类型。")
        if len(segments) >= MAX_SEGMENTS:
            raise Incomplete("沉积动作超过支撑分析上限。")
        support = feature.startswith("support")
        supports += support
        arcs |= motion != "1"
        segments.append((z, *start, *end, support))

    try:
        metrics, _ = scan_plate(stream, MAX_GCODE_BYTES, 15, profile, on_segment=add)
        if (
            not segments
            or len(segments) != metrics["positive_extrusion_moves"]
            or bool(supports) != used
        ):
            return unknown("支撑记录与可定位沉积路径不一致。")
        if not supports:
            return dict(
                status="none",
                reason="本盘未生成支撑，仍需核对桥接与悬垂。",
                directions=[],
                physical_verified=False,
            )
        if arcs:
            return unknown("本盘存在弧形沉积，不能按弦判定退出空间。")
        if supports == len(segments):
            return unknown("缺少可用于检查的模型路径。")
        return _grid(segments, nozzle)
    except Incomplete as exc:
        return unknown(str(exc))
    except ImportError:
        return unknown("需要安装 assembly 依赖才能检查支撑。")


def _grid(segments, nozzle):
    import numpy as np
    from PIL import Image, ImageDraw
    from scipy.ndimage import binary_fill_holes

    pitch = nozzle / 2
    levels = sorted({s[0] for s in segments})
    x0 = min(min(s[1], s[3]) for s in segments)
    y0 = min(min(s[2], s[4]) for s in segments)
    x1 = max(max(s[1], s[3]) for s in segments)
    y1 = max(max(s[2], s[4]) for s in segments)
    if not all(isfinite(v) and abs(v) <= 5000 for v in (x0, y0, x1, y1, *levels)):
        raise Incomplete("沉积坐标超出检查范围。")
    width, height = round((x1 - x0) / pitch) + 7, round((y1 - y0) / pitch) + 7
    if len(levels) * width * height > MAX_CELLS or len(levels) > 5000:
        raise Incomplete("模型超过支撑网格检查上限。")
    model = np.zeros((len(levels), height, width), dtype=bool)
    support = np.zeros_like(model)
    grouped = {z: [] for z in levels}
    for z, x, y, u, v, is_support in segments:
        grouped[z].append(
            (
                is_support,
                (
                    round((x - x0) / pitch) + 3,
                    round((y - y0) / pitch) + 3,
                    round((u - x0) / pitch) + 3,
                    round((v - y0) / pitch) + 3,
                ),
            )
        )
    for i, z in enumerate(levels):
        images = [Image.new("L", (width, height)) for _ in range(2)]
        pens = [ImageDraw.Draw(img) for img in images]
        for flag, line in grouped[z]:
            pens[flag].line(line, fill=1, width=3)
        model[i] = np.asarray(images[0])
        support[i] = np.asarray(images[1])
    # Support can have an independent layer height. Fill only the interval
    # below each printed layer of that material, never a gap larger than a nozzle.
    for mask in (model, support):
        occupied = np.flatnonzero(mask.any(axis=(1, 2)))
        for low, high in zip(occupied, occupied[1:]):
            if high > low + 1 and levels[high] - levels[low] <= nozzle + 1e-6:
                mask[low + 1 : high] = mask[high]
    active = np.flatnonzero(support.any(axis=(1, 2)))
    result = dict(
        pitch_mm=pitch,
        z_mm=[levels[active[0]], levels[active[-1]]],
        support_segments=sum(s[-1] for s in segments),
        directions=[],
        physical_verified=False,
    )
    # An enclosed void survives even after ignoring all other supports.
    enclosed = binary_fill_holes(model)
    if (support & enclosed & ~model).any():
        return dict(
            result,
            status="enclosed",
            reason="模型路径包围了部分支撑，存在封闭腔困料风险。",
        )
    del enclosed
    if (model & support).any():
        return dict(
            result,
            status="restricted",
            reason="支撑与模型在检查网格中接触，无法确认间隙。",
        )
    # For each axis, sweep obstacles towards the opposite end of the plate.
    for axis, name in enumerate("ZYX"):
        for sign, step in (("-", 1), ("+", -1)):
            obstacle = np.moveaxis(model, axis, 0)[::step]
            moving = np.moveaxis(support, axis, 0)[::step]
            if not (np.logical_or.accumulate(obstacle, axis=0) & moving).any():
                result["directions"].append(sign + name)
    if result["directions"]:
        return dict(
            result,
            status="straight_exit",
            reason="脱离平台后有候选直线退出方向，需另验夹持与剥离。",
        )
    return dict(
        result,
        status="restricted",
        reason="未找到全部支撑共同的直线退出方向，请检查能否分段拆除。",
    )


def recommend(screen, plates):
    """Refine the initial decision without mutating the frozen screen or unlocking a joint."""
    base = screen["preparation"]
    action = base["action"]
    statuses = {p.get("support_access", {}).get("status", "unknown") for p in plates}
    reasons = []
    if "enclosed" in statuses:
        if base["constraints"].get("joint") == "allowed" and not screen["locked"]:
            action = "split"
            reasons.append("支撑有困料风险，允许连接，建议拆分并重新验证接头。")
        else:
            action = "review"
            reasons.append(
                "支撑有困料风险，装配方向锁定或未允许连接，请调整支撑或设计后复切。"
            )
    elif not statuses or not statuses <= {"none", "straight_exit"}:
        action = "review"
        reasons.append("支撑退出条件未确认，请先复核。")
    elif "straight_exit" in statuses:
        if (
            base.get("support_only")
            and not screen["locked"]
            and statuses == {"straight_exit"}
        ):
            action = "one_piece"
            reasons.append(
                "仅悬垂待查，支撑存在直线退出方向，建议一体试打并核对剥离条件。"
            )
        else:
            reasons.append("有候选退出方向，保留薄壁、受力及桥接复核要求。")
    return dict(action=action, reasons=reasons, physical_verified=False)


def priority(row):
    # Avoid preferring a fast but enclosed support layout.
    statuses = {
        p.get("support_access", {}).get("status", "unknown") for p in row["plates"]
    }
    if "enclosed" in statuses:
        return 2
    return 0 if statuses and statuses <= {"straight_exit", "none"} else 1

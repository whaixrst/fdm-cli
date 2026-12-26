"""Paint an unsliced single-mesh project only after matching every triangle."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, BadZipFile

from .artifact import sha
from .harness import evidence
from .planetary import SCHEMA
from ..recolor import _load, _xml, _nodes, compile_paint
from ..validators.motion import read_parts


def matching_slots(parts, colors, vertices, faces, palette):
    import numpy as np

    slots = [c.upper() for c in palette]
    if len(set(slots)) != len(slots) or not set(colors.values()) <= set(slots):
        raise ValueError("请在工程中为每种零件颜色配置唯一的同色耗材槽")
    if sum(len(p.faces) for p in parts.values()) != len(faces):
        raise ValueError("工程面数与设计不一致，请使用本版 STL")
    mesh = np.asarray(vertices)[faces]
    offset = mesh[0, 0] - next(iter(parts.values())).triangles[0, 0]
    result = []
    for name, part in parts.items():
        start = len(result)
        stop = start + len(part.faces)
        if not np.allclose(
            mesh[start:stop] - offset, part.triangles, rtol=0, atol=2e-5
        ):
            raise ValueError("工程三角面顺序或坐标发生变化，请保留原始网格")
        result.extend([slots.index(colors[name]) + 1] * len(part.faces))
    return result


def paint(project, run_id, blank):
    import numpy as np

    folder, record = evidence(project, run_id)
    if record["plan"]["schema"] != SCHEMA:
        raise ValueError("需要带零件配色的齿轮设计")
    parts, colors = read_parts(folder)
    if sha(folder / "body.3mf") != record["trace"][-1]["hashes"]["body.3mf"]:
        raise ValueError("设计读取期间已变化")
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "blank.3mf"
        target = Path(tmp) / "painted.3mf"
        source.write_bytes(blank)
        try:
            _, _, triangles, vertices, faces, palette = _load(source)
            if any(t.hasAttribute("paint_color") for t in triangles):
                raise ValueError("请提供尚未涂色的空白工程")
            with ZipFile(source) as archive:
                for path in archive.namelist():
                    if not path.lower().endswith(".model"):
                        continue
                    doc = _xml(archive.read(path))
                    if (
                        doc.documentElement.getAttribute("unit")
                        not in ("", "millimeter")
                        or len(_nodes(doc, "component")) > 1
                    ):
                        raise ValueError("仅支持毫米单位、单实例工程")
                    for node in _nodes(doc, "item") + _nodes(doc, "component"):
                        if node.hasAttribute("transform"):
                            transform = np.array(
                                [
                                    float(x)
                                    for x in node.getAttribute("transform").split()
                                ]
                            ).reshape(4, 3)
                            rot = transform[:3]
                            if (
                                not np.isfinite(transform).all()
                                or not np.allclose(
                                    rot @ rot.T, np.eye(3), atol=1e-6, rtol=0
                                )
                                or np.linalg.det(rot) < 0
                                or not np.allclose(rot[2], [0, 0, 1], atol=1e-6, rtol=0)
                            ):
                                raise ValueError("请保留原始比例和打印方向")
            slots = matching_slots(parts, colors, vertices, faces, palette)
            report = compile_paint(source, target, slots)
        except (BadZipFile, KeyError, IndexError, TypeError) as exc:
            raise ValueError("无法读取工程") from exc
        return target.read_bytes(), dict(
            report, design_id=record["plan"]["id"], run_id=run_id
        )

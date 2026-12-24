"""Validate the development handbook, scoped rules and generated navigation."""

import ast
import re
import sys
from functools import lru_cache

import generate_dev_index as index

LINK = re.compile(r"\]\(([^)]+)\)")
REFERENCE = re.compile(r"`([\w./-]+\.py)::([\w.]+)`")


@lru_cache(None)
def names(path):
    return set(index.symbols(ast.parse(path.read_text(encoding="utf-8"))))


def problems(page, root):
    for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
        at = f"{page.relative_to(root)}:{number}"
        for link in LINK.findall(line):
            if link.startswith(("https://", "http://", "#")):
                continue
            target = (page.parent / link.split("#")[0]).resolve()
            if not target.is_relative_to(root) or not target.exists():
                yield f"{at} 无效链接 {link}"
        references = REFERENCE.findall(line)
        if page == root / "docs/dev/index.md" and line.startswith("| ["):
            if len(references) != 2 or not references[1][0].startswith("tests/"):
                yield f"{at} 任务行需要一个源码入口和一个测试入口"
        for filename, symbol in references:
            test = filename.startswith("tests/")
            base = root if test else root / "src/fdm"
            path = (base / filename).resolve()
            if not path.is_relative_to(base) or not path.is_file():
                yield f"{at} 文件不存在 {filename}"
                continue
            members = names(path)
            if symbol in members:
                continue
            if (
                test
                and symbol.startswith("test_")
                and any(n.endswith("." + symbol) for n in members)
            ):
                continue
            yield f"{at} 声明不存在 {filename}::{symbol}"


def main():
    root = index.ROOT
    pages = [
        root / "AGENTS.md",
        root / "tests/AGENTS.md",
        *sorted((root / "src/fdm").glob("*/AGENTS.md")),
        *sorted((root / "docs/dev").rglob("*.md")),
    ]
    errors = [error for page in pages for error in problems(page, root)]
    if not index.current(index.render()):
        errors.append("生成索引已过期，请运行 python scripts/generate_dev_index.py")
    if errors:
        sys.exit("\n".join(errors))
    print(f"开发文档检查通过，共 {len(pages)} 份，生成索引已同步")


if __name__ == "__main__":
    main()

"""Generate the local navigation index from the checkout, without running any command."""

import argparse
import ast
import json
import sys
from importlib.util import resolve_name
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PACKAGE = SRC / "fdm"
OUTPUT = ROOT / "docs/dev/generated/code.md"
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def symbols(tree):
    for node in tree.body:
        if isinstance(node, FUNCTIONS + (ast.ClassDef,)):
            yield node.name
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, FUNCTIONS):
                    yield f"{node.name}.{method.name}"


def dependencies(tree, module, modules):
    result = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(item.name for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = resolve_name(
                "." * node.level + (node.module or ""), module.rpartition(".")[0]
            )
            for item in node.names:
                candidate = f"{name}.{item.name}"
                result.add(candidate if candidate in modules else name)
    return sorted(result & modules)


def commands():
    # Capture the fully registered parser before argument processing or invocation.
    sys.path.insert(0, str(SRC))
    try:
        from fdm import cli
    finally:
        sys.path.pop(0)

    class Registered(Exception):
        pass

    def capture(parser, *args, **kwargs):
        raise Registered(parser)

    def walk(parser, prefix, inherited=None):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in sorted(action.choices.items()):
                    command = f"{prefix} {name}"
                    handler = child.get_default("fn") or inherited
                    if handler:
                        yield f"- `{command}` → `{handler.__module__}.{handler.__name__}`"
                    yield from walk(child, command, handler)

    with patch.object(cli._CommandParser, "parse_args", capture):
        try:
            cli.main([])
        except Registered as exc:
            return list(walk(exc.args[0], "fdm"))
    raise RuntimeError("CLI parser registration changed")


def link(path):
    name = path.relative_to(ROOT).as_posix()
    return f"[{name}](../../../{name})"


def render():
    lines = [
        "# 代码检索表",
        "",
        "由 scripts/generate_dev_index.py 生成。按关键词搜索，勿整篇加载或手改。",
        "",
        "## CLI 命令与直接处理函数",
        "",
        *commands(),
        "",
        "## 引擎注册",
        "",
    ]
    registry = PACKAGE / "adapters/registry.py"
    tree = ast.parse(registry.read_text(encoding="utf-8"))
    mapping = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "ADAPTERS" for t in node.targets)
    )
    for key, value in zip(mapping.keys, mapping.values):
        lines.append(f"- `{ast.literal_eval(key)}` → `{ast.unparse(value.func)}`")

    lines.extend(["", "## Pipeline 模板与声明顺序", ""])
    for path in sorted(
        (PACKAGE / "resources/templates/workspace/workflows/pipelines").glob("*.json")
    ):
        data = json.loads(path.read_text(encoding="utf-8"))
        lines.append(f"- {link(path)} · {data['schema']} · {', '.join(data['stages'])}")

    lines.extend(
        [
            "",
            "## Python 声明及包内导入",
            "",
            "列出顶层类、函数和直接方法。导入包括条件及函数内静态导入，不能据此推断运行顺序。",
            "",
        ]
    )
    files = sorted(PACKAGE.rglob("*.py"))
    modules = {".".join(p.relative_to(SRC).with_suffix("").parts) for p in files}
    for path in files:
        module = ".".join(path.relative_to(SRC).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = dependencies(tree, module, modules)
        lines.append(f"- {link(path)} · `{', '.join(symbols(tree)) or '—'}`")
        if imports:
            lines.append(f"  - 导入 `{', '.join(imports)}`")

    lines.extend(["", "## Web 自研静态文件与前端测试", ""])
    for path in sorted((PACKAGE / "web/static").iterdir()):
        if path.is_file() and path.suffix in {".js", ".css", ".html"}:
            lines.append(f"- {link(path)}")
    for path in sorted((ROOT / "tests").glob("*.test.cjs")):
        lines.append(f"- {link(path)}")

    lines.extend(["", "## Python 测试方法", ""])
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        names = symbols(ast.parse(path.read_text(encoding="utf-8")))
        lines.append(f"- {link(path)}")
        lines.extend(
            f"  - `{name}`" for name in names if name.split(".")[-1].startswith("test_")
        )
    return "\n".join(lines) + "\n"


def current(content):
    return OUTPUT.is_file() and OUTPUT.read_text(encoding="utf-8") == content


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not current(content):
            sys.exit("索引已过期，请运行 python scripts/generate_dev_index.py")
    else:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(content, encoding="utf-8", newline="\n")

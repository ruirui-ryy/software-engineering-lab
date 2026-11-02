"""Physical nonblank/noncomment source lines, excluding Python docstrings and tests."""

import ast
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
files = []
for path in sorted((root / "code").rglob("*")):
    if (
        path.suffix not in (".py", ".js", ".html", ".css")
        or "tests" in path.parts
        or "data" in path.parts
    ):
        continue
    source = path.read_text(encoding="utf-8")
    excluded = set()
    if path.suffix == ".py":
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    first = node.body[0]
                    excluded.update(range(first.lineno, first.end_lineno + 1))
    effective = sum(
        bool(line.strip())
        and index not in excluded
        and not line.lstrip().startswith(("#", "//", "<!--"))
        for index, line in enumerate(source.splitlines(), 1)
    )
    files.append(
        {
            "path": str(path.relative_to(root)).replace("\\", "/"),
            "physical_lines": len(source.splitlines()),
            "effective_lines": effective,
        }
    )
report = {
    "method": "物理非空非纯注释行，Python另排除模块/类/函数文档字符串；不含测试、工具、报告、依赖和自动GUI代码。SQL表结构为手写源代码，计入所在Python文件。CSS按实际物理行计数。",
    "files": files,
    "total_effective_lines": sum(item["effective_lines"] for item in files),
}
(root / "checks" / "source-metrics.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(report, ensure_ascii=False, indent=2))

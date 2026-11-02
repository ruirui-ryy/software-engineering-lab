"""Whitelist the hand-in archive, verify hashes, and test the extracted source."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
NAME = "实验3_241870077_张辰曦"


def main():
    members = {}

    def add(file, destination):
        members[f"{NAME}/{destination}"] = file.read_bytes()

    add(ROOT / "report" / "实验报告.pdf", "实验报告.pdf")
    for file in sorted((ROOT / "UML").iterdir()):
        if file.suffix in (".png", ".puml", ".md"):
            add(file, "UML/" + file.name)
    allowed = {".py", ".js", ".css", ".html", ".md", ".txt"}
    for file in sorted((ROOT / "code").rglob("*")):
        relative = file.relative_to(ROOT / "code")
        if (
            file.is_file()
            and file.suffix in allowed
            and not any(part in ("data", "__pycache__", ".venv") for part in relative.parts)
        ):
            add(file, "code/" + relative.as_posix())
    add(ROOT / "pyproject.toml", "code/pyproject.toml")
    docs = {
        "planning/plan.md": "实现假设与计划.md",
        "planning/ai-log.md": "AI辅助开发记录.md",
        "checks/verification.md": "验证说明.md",
        "checks/tests.txt": "tests.txt",
        "checks/ui-result.json": "ui-result.json",
        "checks/benchmark.json": "benchmark.json",
        "checks/benchmark-before.json": "benchmark-before.json",
        "checks/benchmark-queue-only.json": "benchmark-queue-only.json",
        "checks/restart.json": "restart.json",
        "checks/source-metrics.json": "source-metrics.json",
        "checks/style.txt": "style.txt",
        "checks/git-evidence.txt": "git-evidence.txt",
    }
    for source, name in docs.items():
        add(ROOT / source, "code/docs/" + name)
    readme = f"{NAME}/code/README.md"
    members[readme] += (
        "\n\n提交包补充：实现假设、AI过程和验证数据在docs/；"
        "仓库版的planning、checks目录在本包中对应docs内的说明及记录。"
        "源码统计不包含测试和工具。\n"
    ).encode()
    manifest = {
        name.removeprefix(NAME + "/"): hashlib.sha256(data).hexdigest()
        for name, data in members.items()
    }
    members[f"{NAME}/code/docs/manifest.json"] = json.dumps(
        manifest, ensure_ascii=False, indent=2
    ).encode("utf-8")
    output = ROOT / f"{NAME}.zip"
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert {name.split("/")[0] for name in names} == {NAME}
        assert {name.split("/")[1] for name in names} == {"实验报告.pdf", "UML", "code"}
        assert sum(name.endswith(".puml") for name in names) == 8
        assert sum(name.startswith(NAME + "/UML/") and name.endswith(".png") for name in names) == 8
        for name, expected in manifest.items():
            assert hashlib.sha256(archive.read(f"{NAME}/{name}")).hexdigest() == expected
        assert not any(
            name.endswith((".db", ".pyc", ".jar")) or "/node_modules/" in name for name in names
        )
        temp_root = ROOT / "code" / "data"
        temp_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_root) as temporary:
            # All generated names above are fixed relative whitelist paths.
            archive.extractall(temporary)
            extracted = Path(temporary) / NAME
            reader = PdfReader(extracted / "实验报告.pdf")
            assert len(reader.pages) == 6
            assert all(page.mediabox.height > page.mediabox.width for page in reader.pages)
            code = extracted / "code"
            compile_result = subprocess.run(
                [sys.executable, "-m", "compileall", "-q", "run.py", "ticketing", "tests"],
                cwd=code,
                capture_output=True,
                text=True,
            )
            assert compile_result.returncode == 0, compile_result.stderr
            tests = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                cwd=code,
                capture_output=True,
                text=True,
            )
            assert tests.returncode == 0, tests.stdout + tests.stderr
            assert "Ran 31 tests" in tests.stderr
            (ROOT / "checks" / "extracted-tests.txt").write_text(
                tests.stdout + tests.stderr, encoding="utf-8"
            )
            syntax = subprocess.run(
                ["node", "--check", "web/app.js"], cwd=code, capture_output=True, text=True
            )
            assert syntax.returncode == 0, syntax.stderr
    result = {
        "archive": output.name,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "bytes": output.stat().st_size,
        "members": len(members),
        "pdf_pages": 6,
        "uml_pairs": 8,
        "extracted_tests": 31,
        "hashes_verified": True,
        "excluded": ["runtime database", "caches", "third-party dependencies", "renderers"],
    }
    (ROOT / "checks" / "package-verification.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

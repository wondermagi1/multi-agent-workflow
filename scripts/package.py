"""把项目打成可交付的压缩包（用于转交组长或提交作业）。

用法：
    python scripts/package.py                 # 生成 se-obs-hw3-<日期>.zip
    python scripts/package.py --name 第11组作业三

只打包源码与文档，自动排除：__pycache__ / data / tmp / *.sqlite* / .git
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXCLUDE_DIRS = {"__pycache__", "data", "tmp", ".git", ".venv", "node_modules"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".sqlite", ".sqlite3", ".db", ".log"}
EXCLUDE_NAMES = {".DS_Store"}


def should_skip(path: Path) -> bool:
    if any(part in EXCLUDE_DIRS for part in path.parts):
        return True
    if path.suffix in EXCLUDE_SUFFIXES:
        return True
    if path.name in EXCLUDE_NAMES:
        return True
    return path.name.endswith(".sqlite-wal") or path.name.endswith(".sqlite-shm")


def collect() -> list[Path]:
    files = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if should_skip(rel):
            continue
        files.append(path)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="打包第11组作业三的可交付版本。")
    parser.add_argument("--name", default="", help="包名前缀，默认 se-obs-hw3")
    parser.add_argument("--out", default="", help="输出目录，默认项目上一级")
    args = parser.parse_args()

    prefix = args.name.strip() or "se-obs-hw3"
    stamp = datetime.now().strftime("%Y%m%d")
    out_dir = Path(args.out) if args.out else ROOT.parent
    target = out_dir / f"{prefix}-{stamp}.zip"

    files = collect()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, Path("se-obs-hw3") / path.relative_to(ROOT))

    size_kb = target.stat().st_size / 1024
    print(f"已生成 {target}")
    print(f"文件数 {len(files)}，大小 {size_kb:.1f} KB")

    # 交付内容自检（统一用 / 比较，Windows 的 zip 成员名也是 /）
    names = {(Path("se-obs-hw3") / p.relative_to(ROOT)).as_posix() for p in files}
    required = [
        "se-obs-hw3/README.md", "se-obs-hw3/app.py",
        "se-obs-hw3/workflow/engine.py", "se-obs-hw3/workflow/rules.py",
        "se-obs-hw3/workflow/permissions.py", "se-obs-hw3/workflow/events.py",
        "se-obs-hw3/workflow/store.py", "se-obs-hw3/workflow/blackboard.py",
        "se-obs-hw3/workflow/replay.py", "se-obs-hw3/workflow/provider.py",
        "se-obs-hw3/frontend/app.js", "se-obs-hw3/frontend/index.html",
        "se-obs-hw3/frontend/style.css",
        "se-obs-hw3/docs/CONTRACT.md", "se-obs-hw3/docs/design.md",
        "se-obs-hw3/docs/state-event-dictionary.md", "se-obs-hw3/docs/gates.md",
        "se-obs-hw3/docs/permissions.md", "se-obs-hw3/docs/testing.md",
        "se-obs-hw3/docs/demo.md", "se-obs-hw3/docs/verification.md",
        "se-obs-hw3/docs/screenshots/README.md",
        "se-obs-hw3/scripts/run_tests.py", "se-obs-hw3/scripts/verify_demo.py",
        "se-obs-hw3/scripts/serve_demo.py",
    ]
    missing = [item for item in required if item not in names]
    if missing:
        print("\n[警告] 以下交付物缺失：")
        for item in missing:
            print(f"   - {item}")
        return 1
    print("交付物自检：全部就位")
    return 0


if __name__ == "__main__":
    sys.exit(main())

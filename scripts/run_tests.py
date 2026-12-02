"""统一测试入口。

用法：
    python scripts/run_tests.py            # 全部
    python scripts/run_tests.py gates      # 只跑 tests/gates
    python scripts/run_tests.py -v         # 详细

设计意图：`tests/` 下的用例按作业三的模块分组（gates / workflow / contracts），
这里按目录前缀筛选，避免每个人都要记 discover 的各种参数。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def clean_pycache(base: Path) -> int:
    """删掉 tests/ 下的 __pycache__。

    基线测试模块曾出现「旧字节码让 discover 报 ImportError」，
    多模块并行开发时这种假失败最耽误事，所以在跑之前统一清掉。
    """
    removed = 0
    for cache in base.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
        removed += 1
    return removed

GROUPS = {
    "gates": "tests/gates",
    "workflow": "tests/workflow",
    "contracts": "tests/contracts",
    "legacy": "tests",
}


def build_suite(groups: list[str], pattern: str) -> unittest.TestSuite:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    # tests/ 本身要能被当成包根，测试夹具用的是 `from support.harness import ...`。
    tests_root = ROOT / "tests"
    for extra in (str(ROOT), str(tests_root)):
        if extra not in sys.path:
            sys.path.insert(0, extra)
    if not groups:
        suite.addTests(loader.discover(str(tests_root), pattern=pattern, top_level_dir=str(tests_root)))
        return suite
    for name in groups:
        target = GROUPS.get(name, name)
        directory = ROOT / target
        if not directory.exists():
            print(f"[skip] 目录不存在：{target}")
            continue
        suite.addTests(loader.discover(str(directory), pattern=pattern, top_level_dir=str(tests_root)))
    return suite


def main() -> int:
    parser = argparse.ArgumentParser(description="运行第11组作业三的全部测试。")
    parser.add_argument("groups", nargs="*", help="gates / workflow / contracts / legacy，留空为全部")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("-p", "--pattern", default="test_*.py")
    args = parser.parse_args()

    clean_pycache(ROOT / "tests")
    suite = build_suite(args.groups, args.pattern)
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)

    print()
    print(f"用例总数 {result.testsRun} | 失败 {len(result.failures)} | 错误 {len(result.errors)} "
          f"| 跳过 {len(result.skipped)}")
    if result.wasSuccessful():
        print("结论：全部通过")
        return 0
    print("结论：存在未通过项")
    return 1


if __name__ == "__main__":
    sys.exit(main())

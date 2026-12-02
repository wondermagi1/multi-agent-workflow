"""TEST-03/04 的包：**这个名字是刻意的，也是必须的 —— 它必须把产品包接回来。**

为什么不只是写一句 docstring
----------------------------
`python -m unittest discover -s tests`（`scripts/run_tests.py` 不带参数时也走这条）
把 `tests/` 当 top_level_dir，于是 `tests/workflow/test_execution.py` 的模块名成了
`workflow.test_execution` —— **这个目录就顶在了产品的 `workflow/` 包前面**，
任何 `from workflow.engine import …` 都会 `ModuleNotFoundError: No module named 'workflow.engine'`。
（已实测：不加下面三行，`python scripts/run_tests.py` 从 9/9 全绿变成 4 个 error。）

因此这里把产品 `workflow/` 目录挂到自己的 `__path__` 末尾：同名子模块
（engine / store / rules / events / permissions / provider / blackboard / replay）
从产品目录解析，本目录只放 `test_*.py`。

约定（`[REQ-TO-TEST]` 已写进 `docs/INTEGRATION-NOTES.md`）
--------------------------------------------------------
1. **不要**把本文件改回纯 docstring；
2. **不要**在 `tests/workflow/` 下放 `engine.py` / `store.py` 等与产品同名的文件；
3. 这道守卫由 `tests/support/test_support.py::PackageShadowingTests` 盯住，
   谁把它删了，那条用例会红。
"""

from pathlib import Path as _Path

_PRODUCT_PACKAGE = _Path(__file__).resolve().parents[2] / "workflow"

if _PRODUCT_PACKAGE.is_dir() and str(_PRODUCT_PACKAGE) not in __path__:
    __path__.append(str(_PRODUCT_PACKAGE))

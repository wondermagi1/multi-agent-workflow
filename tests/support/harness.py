"""TEST 对全组的唯一入口 —— 一行 import 拿全部夹具。

```python
from support.harness import ScriptedProvider, make_engine, run_until, feed, Asserts, states
```

三个子模块各自可独立使用（`scripted` / `builders` / `assertions`），本文件只是把
它们连同 `states` 一起摊平，省得每个用例文件记三个导入。

`tests/support/` 的导入路径：`tests/` 在 `sys.path` 里时为 `support.harness`；
被当作顶层目录 discover 时为 `harness`。两种都成立（见每个用例文件头部的引导）。
"""

from __future__ import annotations

from . import states
from .assertions import Asserts
from .builders import (
    DEFAULT_IDEA,
    HUMAN_NODES,
    advance_all,
    demo_engine,
    demo_script,
    feed,
    make_engine,
    make_run,
    reach_signoff,
    reopen_engine,
    run_until,
)
from .scripted import (
    ANY_ROLE,
    REUSED,
    ScriptedProvider,
    absent,
    provider_error,
    timeout,
)

__all__ = [
    "ANY_ROLE", "REUSED", "ScriptedProvider", "absent", "provider_error", "timeout",
    "DEFAULT_IDEA", "HUMAN_NODES", "make_engine", "reopen_engine", "make_run",
    "feed", "run_until", "advance_all", "reach_signoff", "demo_script", "demo_engine",
    "Asserts", "states",
]

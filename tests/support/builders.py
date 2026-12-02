"""状态与命令构造：把"跑一段真实流程"压成几行，供全组复用。

设计约束（`docs/agent-prompts/TEST.md` F2 / 禁止事项 9）：
**不使用 mock 绕过 engine.command**，每个动作都走真实路径（真实校验、真实事件、真实落库）。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from workflow.engine import WorkflowEngine
from workflow.provider import DemoProvider
from workflow.store import RunStore

from .scripted import ScriptedProvider

DEFAULT_IDEA = "设计一个可追溯的多智能体协作工作台"
DEFAULT_NOTE = "按当前范围推进"
# 人工节点（契约 §5）：只能 approve/return，不能 advance。
HUMAN_NODES = ("N02", "N09", "N15", "DEV-A")

# 进程级命令标识计数器：跨引擎实例（断点恢复）也不能撞号。
_COMMAND_SEQ = 0


# ---------------------------------------------------------------- 引擎与运行


def make_engine(case, provider=None):
    """建一个跑在 tempdir 里的引擎；清理挂到 `case.addCleanup`。

    返回的引擎带 `.store`，需要重开同一份库（断线恢复用例）时用 `reopen_engine(engine)`。
    """
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    database = Path(directory.name) / "workflow.sqlite3"
    return WorkflowEngine(RunStore(database), provider if provider is not None else DemoProvider())


def reopen_engine(engine, provider=None):
    """在同一份 sqlite 上重开引擎：这会触发真实的 `_recover_incomplete_steps()`。"""
    return WorkflowEngine(RunStore(engine.store.path), provider if provider is not None else engine.provider)


def make_run(engine, idea=DEFAULT_IDEA, title="流程验收"):
    return engine.create_run(title, idea)


# ---------------------------------------------------------------- 命令


def _next_command_id(engine):
    """命令标识必须是**进程内全局唯一**。

    曾经用 `engine._test_command_seq`（挂在引擎实例上）——`reopen_engine()` 换实例后
    计数器从 0 重来，于是挂到同一个 `c-1` 上，409 duplicate_command。
    断点恢复用例正好会换实例，所以这里改成模块级计数器。
    """
    global _COMMAND_SEQ
    _COMMAND_SEQ += 1
    return f"c-{_COMMAND_SEQ}"


def feed(engine, run, action, **kw):
    """发一条命令并返回新快照。

    `command_id` 缺省自增（`c-1`、`c-2`…）；显式传同一个即可测幂等。
    `expected_version` 缺省取快照当前版本。
    """
    kw.setdefault("command_id", _next_command_id(engine))
    kw.setdefault("expected_version", run["version"])
    kw.setdefault("note", DEFAULT_NOTE)
    return engine.command(run["id"], action, **kw)


def _default_action(run):
    """把"当前该做什么"归结成一个动作；返回 None 表示停住。"""
    if run["status"] == "waiting_human":
        return "approve" if "approve" in run["allowed_actions"] else None
    if "advance" in run["allowed_actions"]:
        return "advance"
    for candidate in ("retry", "resume"):
        if candidate in run["allowed_actions"]:
            return candidate
    return None


def run_until(engine, run, *, node=None, status=None, max_steps=30, note=DEFAULT_NOTE, scope=None, scope_items=None):
    """推进到目标节点 / 目标状态，返回那时的快照。

    三种停点（不绕过门禁、不伪造推进）：
    - 到达目标 `node` 或 `status` → 立即返回；
    - `blocked` / `failed` / `paused` / 终态 → **停住返回**，让用例自己断言为什么停；
    - 步数用尽 → `AssertionError`（绝不静默死循环或假装到达）。
    """
    target = node or status
    for _ in range(max_steps):
        if node and run["node"] == node:
            return run
        if status and run["status"] == status:
            return run
        if run["status"] in ("completed", "cancelled", "blocked", "failed", "paused"):
            return run
        action = _default_action(run)
        if action is None:
            return run
        extra = {}
        if action == "approve":
            extra["note"] = note
            if scope is not None:
                extra["scope"] = scope
            if scope_items is not None:
                extra["scope_items"] = scope_items
        run = feed(engine, run, action, **extra)
    raise AssertionError(
        f"推进 {max_steps} 步仍未到达 目标={target!r}；"
        f"当前 node={run['node']} status={run['status']} allowed={run['allowed_actions']}"
    )


def advance_all(engine, run, limit=40, note=DEFAULT_NOTE, stop_at=None):
    """一路推进到终态或任一种停点（blocked/failed/paused/无可用动作）。

    `stop_at` 是一个 `node` 名字：到达该节点（**无论状态**）就先停下并返回，
    让用例自己决定要不要确认它。交付用例必须用 `stop_at="DEV-A"` ——
    否则推进器会顺手 approve 掉交付确认，用例就再也看不到那个等待点了。
    """
    for _ in range(limit):
        if stop_at is not None and run["node"] == stop_at:
            return run
        if run["status"] in ("completed", "cancelled", "blocked", "failed", "paused"):
            return run
        action = _default_action(run)
        if action is None:
            return run
        run = feed(engine, run, action, note=note)
    raise AssertionError(f"推进 {limit} 步仍未收敛；当前 node={run['node']} status={run['status']}")


def reach_signoff(engine, run, limit=40):
    """推进到 N15 需求签收的人工等待点（签收用例的公共前置）。

    **只按 node 匹配**：同时传 `status="waiting_human"` 会在 N02 就命中（那里也是等待态），
    于是部分签收用例全都在 N02 上跑，测的根本不是 N15。
    """
    run = run_until(engine, run, node="N15", max_steps=limit)
    if (run["node"], run["status"]) != ("N15", "waiting_human"):
        raise AssertionError(f"没能推进到 N15 签收点；当前 node={run['node']} status={run['status']} "
                             f"error={run.get('error')!r}")
    return run


# ---------------------------------------------------------------- 脚本


def _demo_entry(provider):
    """脚本条目：委托给 DemoProvider 生成"和演示轨迹一致"的合法数据。

    只用于"除了我关心的那一格，其余都按演示轨迹走"的场景；
    要断言的内容永远落在被显式覆盖的那一格上。
    """

    def render(role, payload):
        return provider.generate(role, "", payload, payload.get("_tier", "balanced"))

    return render


def demo_script(overrides=None):
    """一条完整演示路径的脚本字典，可局部覆盖。

    `overrides` 的键是 `(role, kind)`（`kind` 也可单写成字符串 = 任意 role），
    值是条目或条目列表（见 `scripted.py` 的四种形态）。未覆盖的组合按演示轨迹返回。
    """
    provider = DemoProvider()
    default = _demo_entry(provider)
    script = {}
    for kind in ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements"):
        script[("*", kind)] = default
    script.update(overrides or {})
    return script


def demo_engine(case, overrides=None):
    """最常见的组合：脚本化 provider（默认等同演示轨迹）+ 一个运行。"""
    engine = make_engine(case, ScriptedProvider(demo_script(overrides)))
    return engine, make_run(engine)

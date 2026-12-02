"""TEST-02 人工与权限（⑤⑥⑦⑧⑨），走真实 `engine.command()` 路径。

  ⑤ 不同席位权限             → `SeatPermissionTests`
  ⑥ 旧版本回复 / 过期回复     → `StaleVersionTests`
  ⑦ 重复命令                 → `IdempotencyTests`
  ⑧ 部分签收与范围变更        → `PartialSignoffTests`
  ⑨ 时间线与回放可见性        → `TimelineVisibilityTests`

**已知缺口**：`engine.command()` 目前**没有**把 `actor` 交给
`permissions.allowed_commands/require`（`engine.py` 里 0 处 import permissions），
所以越权 approve 会被放行。对应用例标 `expectedFailure` 并指向
`docs/INTEGRATION-NOTES.md` 的 `[REQ-TO-ORCH] Issue 2`。
判据侧（`G5.signer_permission`、`permissions.allowed_commands`）本身是对的，
已在 `tests/gates/test_other_gates.py` 与 `tests/contracts/test_permissions.py` 里断言。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support import states  # noqa: E402
from support.harness import (  # noqa: E402
    Asserts,
    ScriptedProvider,
    advance_all,
    feed,
    make_engine,
    make_run,
    reach_signoff,
    run_until,
)
from workflow import permissions  # noqa: E402
from workflow.engine import WorkflowError  # noqa: E402
from workflow.provider import _demo_data  # noqa: E402

PRODUCT = {"id": "u-product", "name": "产品与用户", "seat": "product", "role": "participant"}
HOST = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}
OBSERVER = {"id": "u-observer", "name": "观察者", "seat": "observer", "role": "observer"}


def scripted_all():
    return {("*", kind): (lambda role, payload: _demo_data(role, payload))
            for kind in ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")}


def at_first_human(engine):
    """推进到 N02 的人工等待点（所有权限用例的公共起点）。"""
    run = feed(engine, make_run(engine), "advance")
    assert (run["status"], run["node"]) == ("waiting_human", "N02"), run
    return run


class SeatPermissionTests(Asserts):
    """⑤ 不同席位权限。"""

    def test_permission_matrix_rejects_product_seat_for_host_actions(self):
        """判据侧：能力矩阵本身必须拒绝产品席做主持人动作。"""
        waiting = {"status": "waiting_human", "node": "N02", "waiting": {"id": "HITL-1"}}
        self.assertEqual(permissions.allowed_commands(waiting, PRODUCT), [],
                         "产品席在 HITL-1 上不应有任何可用动作")
        self.assertEqual(permissions.allowed_commands(waiting, HOST),
                         ["approve", "return", "pause", "cancel"])
        self.assertIs(permissions.can(PRODUCT, "approve_hitl1", waiting), False)
        self.assertIs(permissions.can(HOST, "approve_hitl1", waiting), True)
        self.assertIs(permissions.can(OBSERVER, "approve_hitl1", waiting), False)

    def test_capability_matrix_matches_contract_section_4(self):
        expected = {
            "submit_proposal": {"seat": ["product", "technology", "evidence", "challenger"]},
            "critique": {"seat": ["product", "technology", "evidence", "challenger"]},
            "resolve_fact": {"role": ["participant", "host"]},
            "resolve_tradeoff": {"role": ["host"]},
            "resolve_value": {"role": ["host"]},
            "approve_hitl1": {"role": ["host"]},
            "approve_hitl2": {"role": ["host"]},
            "signoff_hitl3": {"role": ["host"]},
            "return": {"role": ["host"]},
            "pause": {"role": ["host", "operator"]},
            "resume": {"role": ["host", "operator"]},
            "retry": {"role": ["host", "operator"]},
            "advance": {"role": ["host", "operator"]},
            "read": {"role": ["participant", "host", "operator", "observer"]},
        }
        for capability, spec in expected.items():
            self.assertIn(capability, permissions.CAPABILITIES, f"契约 §4 的能力 {capability} 没实现")
            actual = permissions.CAPABILITIES[capability]
            for key, value in spec.items():
                self.assertEqual(actual.get(key), value, f"{capability}.{key} 与契约 §4 不一致")

    def test_unknown_identity_does_not_degrade_to_host(self):
        """未知身份不许降级成 host。"""
        waiting = {"status": "waiting_human", "node": "N02", "waiting": {"id": "HITL-1"}}
        self.assertEqual(permissions.allowed_commands(waiting, {"id": "u-x", "seat": "不存在"}), [])
        self.assertEqual(permissions.allowed_commands(waiting, "u-不存在"), [])
        self.assertIs(permissions.can("u-不存在", "approve_hitl1", waiting), False)

    def test_engine_rejects_product_seat_approve(self):
        """缺口：`engine.command()` 没调 `permissions.require`，越权 approve 会被放行。

        `[REQ-TO-ORCH] Issue 2`（`docs/INTEGRATION-NOTES.md`）：
        `workflow/engine.py` 全文 0 处 import permissions；`command()` 里也没有
        `actor` → `permissions.require(...)` 那一步。repro：

            engine.command(run_id, "approve", version, note="x", actor="u-product")
            # 实际：200，运行进入 N03（冒充成功）
            # 期望：WorkflowError(403, "forbidden")

        修法（RULE 已在 INTEGRATION-NOTES 给过动作→能力映射）：
        `_apply` 入口按 `action`/`waiting.id`/异议 `type` 取能力，调
        `permissions.require(actor, capability, state)`，捕获 `Forbidden` 转
        `WorkflowError(str(exc), 403, exc.code)`。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        with self.assertRaises(WorkflowError) as caught:
            engine.command(run["id"], "approve", run["version"], note="冒充主持人", actor=PRODUCT["id"])
        self.assertEqual((caught.exception.status, caught.exception.code), (403, "forbidden"))

    def test_engine_forbids_observer_from_advancing(self):
        """缺口同上（`[REQ-TO-ORCH] Issue 2`）：观察者不该能推进流程。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        with self.assertRaises(WorkflowError) as caught:
            engine.command(run["id"], "advance", run["version"], actor=OBSERVER["id"])
        self.assertEqual((caught.exception.status, caught.exception.code), (403, "forbidden"))

    def test_host_can_approve_and_actor_is_recorded(self):
        """主持人放行；但 decision.actor 目前写的是中文字面量，见下面那条缺口用例。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        after = engine.command(run["id"], "approve", run["version"], note="确认当前范围", actor="u-host")
        self.assertEqual((after["node"], after["status"]), ("N03", "ready"))
        decision = after["decisions"][-1]
        self.assertEqual(decision["scope"], "all", "签收/确认必须写明确认范围")

    def test_decision_records_real_actor_id(self):
        """缺口：`_decision()` 把 actor 写成中文串 `"本地主持人"`，身份追溯断在这里。

        `[REQ-TO-ORCH] Issue 3`：`workflow/engine.py::_decision()` 里
        `"actor": actor or "本地主持人"`。UI 与审计拿 `decisions[].actor` 做身份追溯，
        而 `permissions.DEFAULT_ACTOR["id"]` 是 `u-host`。期望 `"u-host"`。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        after = engine.command(run["id"], "approve", run["version"], note="确认当前范围")
        self.assertEqual(after["decisions"][-1]["actor"], "u-host")

    def test_observer_is_read_only_in_the_matrix(self):
        ready = {"status": "ready", "node": "N01", "round": 1, "max_rounds": 5}
        self.assertEqual(permissions.allowed_commands(ready, OBSERVER), [],
                         "观察者没有任何写动作")
        self.assertIs(permissions.can(OBSERVER, "read", ready), True)
        self.assertIs(permissions.can(PRODUCT, "read", ready), True)


class StaleVersionTests(Asserts):
    """⑥ 旧版本回复。"""

    def test_stale_expected_version_is_rejected_with_409(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        with self.assertRaises(WorkflowError) as caught:
            engine.command(run["id"], "approve", run["version"] - 1, note="按旧版本确认")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "stale_version"))
        self.assertEqual(engine.get_run(run["id"])["status"], "waiting_human",
                         "被拒的命令不得改动状态")

    def test_expired_signoff_reply_does_not_count(self):
        """⑥ 过期回复不算确认（判据侧，已在 G5 用例里；这里验证它不影响当前状态机）。"""
        decision = states.decision(spec_version=9, decided_at="2026-12-02T10:00:00.000+00:00")
        result = states.evaluate("G5", states.gate_state(
            decisions=[decision],
            waiting={"id": "HITL-3", "expires_at": "2026-12-02T09:00:00.000+00:00"}))
        self.assertIs(result["passed"], False)
        self.assertEqual(states.check(result, "G5.confirmation")["reason_code"], "expired_reply")

    def test_version_advances_by_exactly_one_event_per_command(self):
        """⑥ 每次受理恰好推进一条事件，旧快照就是它之前的那个版本。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        before = run["version"]
        after = engine.command(run["id"], "approve", before, note="确认范围")
        self.assertEqual(after["version"], before + 1, "一次 approve 只该新增一条事件")
        self.assertEqual(after["events"][-1]["seq"], after["version"])


class IdempotencyTests(Asserts):
    """⑦ 重复命令。"""

    def test_same_command_id_returns_original_receipt_without_new_events(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        first = engine.command(run["id"], "approve", run["version"], note="确认范围", command_id="cmd-幂等")
        repeat = engine.command(run["id"], "approve", run["version"], note="确认范围", command_id="cmd-幂等")
        self.assertEqual(repeat["version"], first["version"], "重复提交不得新增事件")
        self.assertEqual(len(repeat["events"]), len(first["events"]))
        self.assertEqual(repeat["node"], first["node"])

    def test_same_command_id_with_different_action_is_409(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_first_human(engine)
        first = engine.command(run["id"], "approve", run["version"], note="确认范围", command_id="cmd-冲突")
        with self.assertRaises(WorkflowError) as caught:
            engine.command(first["id"], "return", first["version"], note="改主意了", command_id="cmd-冲突")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "duplicate_command"))

    def test_retry_does_not_bill_the_same_command_twice(self):
        """⑦ 重复命令不重复计费：调用次数不变。"""
        provider = ScriptedProvider(scripted_all())
        engine = make_engine(self, provider)
        run = at_first_human(engine)
        before_calls = provider.count()
        first = engine.command(run["id"], "approve", run["version"], note="确认范围", command_id="cmd-计费")
        after_first = provider.count()
        engine.command(run["id"], "approve", run["version"], note="确认范围", command_id="cmd-计费")
        self.assertEqual(provider.count(), after_first,
                         "重复命令不得再派发给任何席位")
        self.assertGreaterEqual(after_first, before_calls)
        self.assertEqual(first["status"], "ready")


class PartialSignoffTests(Asserts):
    """⑧ 部分签收与范围变更。"""

    def test_scope_is_recorded_on_the_signoff_decision(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        self.assertEqual((run["node"], run["status"]), ("N15", "waiting_human"))
        spec = next(item for item in run["artifacts"] if item["kind"] == "specification")
        requirement_ids = [row["id"] for row in spec["content"]["requirements"]]
        self.assertTrue(requirement_ids)

        after = engine.command(run["id"], "approve", run["version"], note="只签第一批",
                               scope="partial", scope_items=requirement_ids[:1])
        decision = after["decisions"][-1]
        self.assertEqual(decision["scope"], "partial")
        self.assertEqual(decision["scope_items"], requirement_ids[:1])

    def test_partial_signoff_out_of_range_is_400_invalid_scope(self):
        """缺口：越界 `scope_items` 现在**不报错**，而是落进 G5 变红（O6 未落地）。

        `[REQ-TO-ORCH] Issue 4`：契约 §5 O6 要求
        `scope_items ⊄ 需求 id 集合 → WorkflowError(400, "invalid_scope")`。
        实际（`engine.py::_approve` L747-762）：`scope/scope_items` 只是被**记录**进
        decision，没有任何校验；`status` 也不会变成 `"partial"`，
        `allowed_actions` 里也没有 `signoff_rest`。
        repro：N15 上 `approve(scope="partial", scope_items=["REQ-99"])` → 200，直接进 DEV-C，
        G5 随后 `blocking=['G5.scope_items']`。
        期望：400 `invalid_scope`，运行停在 N15。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        with self.assertRaises(WorkflowError) as caught:
            engine.command(run["id"], "approve", run["version"], note="签一个不存在的需求",
                           scope="partial", scope_items=["REQ-99"])
        self.assertEqual((caught.exception.status, caught.exception.code), (400, "invalid_scope"))

    def test_partial_signoff_sets_partial_status_and_signoff_rest(self):
        """缺口：部分签收后 `status != "partial"`，`allowed_actions` 也没有 `signoff_rest`。

        `[REQ-TO-ORCH] Issue 4`（同 O6）。期望：
        `status == "partial"`、`allowed_actions` 含 `signoff_rest`、
        补签 `signoff_rest` 后才进 DEV。
        RULE 侧的 `permissions.allowed_commands` 也需要在 `status=="partial"` 时
        返回 `["signoff_rest", "return"]`（`[REQ-TO-RULE]`，RULE.md 已提过）。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        spec = next(item for item in run["artifacts"] if item["kind"] == "specification")
        requirement_ids = [row["id"] for row in spec["content"]["requirements"]]
        after = engine.command(run["id"], "approve", run["version"], note="先签第一批",
                               scope="partial", scope_items=requirement_ids[:1])
        self.assertEqual(after["status"], "partial")
        self.assertIn("signoff_rest", after["allowed_actions"])


class TimelineVisibilityTests(Asserts):
    """⑨ 时间线与回放可见性（+ 契约 §5 不变量 3/4/5）。"""

    def test_history_snapshot_is_read_only_and_has_no_actions(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        self.assertEqual(run["status"], "completed")
        history = engine.get_run(run["id"], at=5)
        self.assertIs(history["replay"], True, "at=N 取到的必须标记为回放")
        self.assert_readonly(history)

    def test_terminal_run_has_no_allowed_actions_and_rejects_writes(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        self.assert_terminal_empty(run)
        with self.assertRaises(WorkflowError) as caught:
            engine.command(run["id"], "advance", run["version"], note="再推一次")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "transition_denied"))
        self.assertEqual(permissions.allowed_commands(run), [])

    def test_history_filters_events_to_that_version(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        for seq in (1, 10, 30):
            history = engine.get_run(run["id"], at=seq)
            self.assertEqual(history["events"][-1]["seq"], seq)
            self.assertEqual(history["version"], seq)
            self.assertLessEqual(max(event["seq"] for event in history["events"]), seq)

    def test_timeline_is_monotonic_and_gap_free(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        self.assert_events_monotonic(run)
        self.assert_no_gaps(run, engine.store)
        self.assert_gate_invariants(run)

    def test_missing_history_version_returns_404_not_crash(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        with self.assertRaises(WorkflowError) as caught:
            engine.get_run(run["id"], at=9999)
        self.assertEqual((caught.exception.status, caught.exception.code), (404, "not_found"))


if __name__ == "__main__":
    unittest.main()

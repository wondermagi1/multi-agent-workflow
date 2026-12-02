"""TEST-03 执行异常（⑩–⑭），全部走真实 `engine.command()` + `ScriptedProvider`。

  ⑩ 工具超时            → `TimeoutTests`
  ⑪ 预算用尽            → `BudgetTests`
  ⑫ 运行断线            → `InterruptionTests`
  ⑬ 迟到或重复结果      → `DuplicateResultTests`
  ⑭ 检查点恢复与多次尝试费用 → `UsageAndCheckpointTests`

缺口（标 `expectedFailure`，归 ORCH，见 `docs/INTEGRATION-NOTES.md`）：
- `[REQ-TO-ORCH] Issue 5` O1 席位缺席：provider 返回 `{"absent": True}` 现在被当成
  "缺少有效字段" → `agent.failed`（不是 `agent.absent`），attempt.status 是 `failed` 不是 `absent`。
- `[REQ-TO-ORCH] Issue 6` O2 超时分类：`_invoke` 没有读 `ProviderError.error_class`，
  超时也只发 `agent.failed`，没有 `agent.timeout`、details 里也没有 `error_class`。
- `[REQ-TO-ORCH] Issue 7` O3 预算：`state["budget"]` 只有 `max_calls/max_tokens`，
  没有 `used{}`，`_invoke` 也不检查它，所以超限不会 `blocked`、不会发 `budget.exceeded`。
- `[REQ-TO-ORCH] Issue 8` O4 重试不重跑已成功席位：`retry` 会重跑整个节点，
  四个席位全部重新调用（没有 `reused_from`、没有 `usage.reused_calls`）。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support.harness import (  # noqa: E402
    Asserts,
    REUSED,
    ScriptedProvider,
    absent,
    advance_all,
    feed,
    make_engine,
    make_run,
    provider_error,
    reopen_engine,
    run_until,
    timeout,
)
from workflow.engine import WorkflowEngine, WorkflowError  # noqa: E402
from workflow.provider import ProviderError, _demo_data  # noqa: E402
from workflow.store import RunStore  # noqa: E402

KINDS = ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")


def scripted_all(overrides=None):
    """所有 kind 走演示轨迹，`overrides` 精确替换某一格（键是 `(role, kind)`）。"""
    script = {("*", kind): (lambda role, payload: _demo_data(role, payload)) for kind in KINDS}
    script.update(overrides or {})
    return script


def _walk_to(engine, run, node, limit):
    for _ in range(limit):
        if run["node"] == node and run["status"] == "ready":
            return run
        if run["status"] in ("blocked", "failed"):
            return run
        action = "approve" if run["status"] == "waiting_human" else "advance"
        if action not in run["allowed_actions"]:
            return run
        run = feed(engine, run, action, note="推进到目标节点")
    raise AssertionError(f"没能推进到 {node}；当前 {run['status']}/{run['node']}")


class TimeoutTests(Asserts):
    """⑩ 工具超时。"""

    def test_timeout_marks_the_attempt_failed_and_fails_the_node(self):
        provider = ScriptedProvider(scripted_all({("product", "brief"): timeout()}))
        engine = make_engine(self, provider)
        run = feed(engine, make_run(engine), "advance")
        self.assertEqual(run["status"], "failed", "席位超时后节点必须 failed")
        self.assertEqual(run["node"], "N01")
        attempt = next(item for item in run["attempts"] if item["role"] == "product")
        self.assertEqual(attempt["status"], "failed")
        # O2 实现后：超时发 agent.timeout（带 error_class），不再是笼统的 agent.failed。
        self.assertIn("agent.timeout", [event["type"] for event in run["events"]])
        self.assertIn("node.failed", [event["type"] for event in run["events"]])
        # 失败后必须给得出真的能用的动作（不是只给个转不动的按钮）。
        self.assertIn("retry", run["allowed_actions"])

    def test_retry_after_timeout_can_succeed(self):
        """失败→重试→成功，是"断点恢复"的自动版。"""
        provider = ScriptedProvider(scripted_all({
            ("product", "brief"): [timeout(), (lambda role, payload: _demo_data(role, payload))],
        }))
        engine = make_engine(self, provider)
        run = feed(engine, make_run(engine), "advance")
        self.assertEqual(run["status"], "failed")
        self.assertIn("retry", run["allowed_actions"])
        recovered = feed(engine, run, "retry")
        self.assertEqual(recovered["status"], "waiting_human", "重试成功应回到人工确认点")
        self.assertEqual(recovered["node"], "N02")
        self.assertEqual(provider.count(role="product", kind="brief"), 2, "第一次失败 + 第二次成功")

    def test_timeout_emits_agent_timeout_event_with_error_class(self):
        """缺口 `[REQ-TO-ORCH] Issue 6`（O2 超时分类）。

        `ProviderError(error_class="timeout")` 现在被 `_invoke` 的
        `except Exception` 吞成"模型请求失败"，发的是 `agent.failed`。
        契约 §5 O2 要求：超时发 `agent.timeout`，details 带 `error_class`。
        """
        provider = ScriptedProvider(scripted_all({("product", "brief"): timeout()}))
        engine = make_engine(self, provider)
        run = feed(engine, make_run(engine), "advance")
        types = [event["type"] for event in run["events"]]
        self.assertIn("agent.timeout", types)
        timeout_event = next(event for event in run["events"] if event["type"] == "agent.timeout")
        self.assertEqual(timeout_event["details"]["error_class"], "timeout")

    def test_connection_error_is_classified_separately_from_invalid_output(self):
        """缺口同上（Issue 6）：`connection` / `invalid_output` 必须能区分开。"""
        provider = ScriptedProvider(scripted_all({
            ("product", "brief"): provider_error("连不上", error_class="connection"),
        }))
        engine = make_engine(self, provider)
        run = feed(engine, make_run(engine), "advance")
        failed = [event for event in run["events"] if event["type"] == "agent.failed"]
        self.assertTrue(failed)
        self.assertEqual(failed[-1]["details"].get("error_class"), "connection")


class AbsentSeatTests(Asserts):
    """⑩ 的另一半：席位缺席（O1）。"""

    def test_absent_provider_blocks_a_required_node_without_claiming_release(self):
        """O1 已实现后的正确语义：必需席位缺席 → 节点 **blocked**（不是 failed）。

        缺席不是故障，所以不标 failed；但提案没收齐，所以更不能宣称"已公开"。
        """
        provider = ScriptedProvider(scripted_all({("evidence", "proposal"): absent("席位未响应")}))
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        self.assertEqual((run["node"], run["status"]), ("N04", "ready"))
        blocked = feed(engine, run, "advance")
        self.assertEqual(blocked["status"], "blocked", "缺席不该被记成 failed")
        self.assertEqual(blocked["node"], "N04")
        self.assertFalse(blocked["proposal_release"], "有席位缺席时提案不得被视为收齐")
        self.assertEqual(len(blocked["proposals"]), 3, "已到齐的三席提案应保留")
        absent_attempts = [a for a in blocked["attempts"] if a["status"] == "absent"]
        self.assertTrue(absent_attempts, "缺席席位应记为 absent 而不是 failed")

    def test_absent_seat_emits_agent_absent_not_agent_failed(self):
        """缺口 `[REQ-TO-ORCH] Issue 5`（O1 席位缺席）。

        契约 §5 O1：provider 返回 `{"absent": true, "reason": …}` 时，
        attempt `status="absent"`、事件 `agent.absent`，**不是** `agent.failed`。
        实际：`_invoke` 把它当成缺字段的非法输出（`InvalidOutput`）→ `agent.failed`，
        attempt.status 是 `"failed"`，`absent_seats` 也不存在。
        """
        provider = ScriptedProvider(scripted_all({("evidence", "proposal"): absent("席位未响应")}))
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        failed = feed(engine, run, "advance")
        types = [event["type"] for event in failed["events"]]
        self.assertIn("agent.absent", types)
        self.assertNotIn("agent.failed", types)
        attempt = next(item for item in failed["attempts"] if item["role"] == "evidence")
        self.assertEqual(attempt["status"], "absent")

    def test_non_required_seat_absence_does_not_fail_the_node(self):
        """O1 已实现：`required: false` 的席位缺席不该让节点失败或阻塞。"""
        provider = ScriptedProvider(scripted_all({("evidence", "proposal"): absent("只旁听")}))
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        state = engine.store.get(run["id"])
        next(item for item in state["seats"] if item["role"] == "evidence")["required"] = False
        engine.store.append(state, "node.started", "夹具：把 evidence 设为非必需席位")
        run = engine.get_run(run["id"])
        after = feed(engine, run, "advance")
        self.assertNotEqual(after["status"], "failed",
                            "非必需席位缺席不该让节点失败")


class BudgetTests(Asserts):
    """⑪ 预算用尽。"""

    def test_budget_state_exists_with_limits(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        self.assertIn("budget", run, "契约 §5 O3 要求 state.budget 存在")
        self.assertIn("max_calls", run["budget"])
        self.assertIn("max_tokens", run["budget"])

    def test_exhausted_budget_blocks_dispatch(self):
        """缺口 `[REQ-TO-ORCH] Issue 7`（O3 预算）。

        契约 §5 O3：`used.calls + len(jobs) > max_calls` → **不派发**、节点 `blocked`、
        事件 `budget.exceeded`、`allowed_actions == ["return", "pause", "cancel"]`。
        实际：`_invoke` 完全不读 `state["budget"]`，`used` 也不存在，所以照样派发。
        """
        provider = ScriptedProvider(scripted_all())
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        state = engine.store.get(run["id"])
        state["budget"] = {"max_calls": 1, "max_tokens": None, "used": {"calls": 0, "tokens": 0}}
        engine.store.append(state, "node.started", "夹具：把预算压到 1 次调用")
        run = engine.get_run(run["id"])
        blocked = feed(engine, run, "advance")
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("budget.exceeded", [event["type"] for event in blocked["events"]])
        self.assertEqual(blocked["allowed_actions"], ["return", "pause", "cancel"])
        self.assertEqual(provider.count(kind="proposal"), 0, "超预算就不该派发给任何席位")

    def test_budget_usage_is_tracked(self):
        """缺口同上（Issue 7）：`budget.used` 必须累加真实调用。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        self.assertIn("used", run["budget"])
        self.assertGreater(run["budget"]["used"]["calls"], 0)


class InterruptionTests(Asserts):
    """⑫ 运行断线。"""

    def test_interrupted_automatic_node_converges_to_failed_and_can_retry(self):
        """契约 §9 轨迹 4：进程中断 → 重启 → running 收敛为 failed → retry 成功。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = _walk_to(engine, make_run(engine), "N03", 30)
        store = engine.store
        state = store.get(run["id"])
        state["status"] = "running"
        state["attempts"].append({
            "id": "T-中断", "role": "product", "node": state["node"], "status": "running",
            "model": None, "tier": "balanced", "started_at": "2026-12-02T00:00:00.000+00:00",
        })
        store.append(state, "node.started", "夹具：模拟运行服务中断")

        restarted = reopen_engine(engine)
        recovered = restarted.get_run(run["id"])
        self.assertEqual(recovered["status"], "failed", "running 必须在重启时收敛为 failed")
        self.assertIn("step.interrupted", [event["type"] for event in recovered["events"]])
        attempt = next(item for item in recovered["attempts"] if item["id"] == "T-中断")
        self.assertEqual(attempt["status"], "failed", "在途 attempt 必须被判为结果未知")
        self.assertIn("retry", recovered["allowed_actions"])

        resumed = feed(restarted, recovered, "retry")
        self.assertNotEqual(resumed["status"], "failed", "retry 必须真的能恢复")

    def test_interruption_on_a_human_node_keeps_the_todo_valid(self):
        """人工节点中断不该变成"点不动的重试按钮"：应回到 waiting_human。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = feed(engine, make_run(engine), "advance")
        self.assertEqual((run["node"], run["status"]), ("N02", "waiting_human"))
        store = engine.store
        state = store.get(run["id"])
        state["status"] = "running"
        store.append(state, "node.started", "夹具：人工节点上模拟中断")

        restarted = reopen_engine(engine)
        recovered = restarted.get_run(run["id"])
        self.assertEqual(recovered["status"], "waiting_human")
        self.assertEqual(recovered["waiting"]["id"], "HITL-1", "待办必须仍然有效")
        self.assertIn("approve", recovered["allowed_actions"])
        self.assertNotIn("retry", recovered["allowed_actions"],
                         "人工节点没有「重跑」语义，给 retry 只会把人带到 409")

    def test_failed_run_can_be_retried_to_completion(self):
        """失败之后整条轨迹仍应能走完（恢复动作必须真的可用）。"""
        provider = ScriptedProvider(scripted_all({
            ("product", "critique"): [timeout(), (lambda role, payload: _demo_data(role, payload))],
        }))
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N06", 30)
        failed = feed(engine, run, "advance")
        self.assertEqual(failed["status"], "failed")
        retried = feed(engine, failed, "retry")
        self.assertNotEqual(retried["status"], "failed")
        finished = advance_all(engine, retried)
        self.assertEqual(finished["status"], "completed", "恢复之后应当能走到终态")


class DuplicateResultTests(Asserts):
    """⑬ 迟到或重复结果。"""

    def test_duplicate_command_produces_no_second_result(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = _walk_to(engine, make_run(engine), "N04", 30)
        first = engine.command(run["id"], "advance", run["version"], note="跑提案", command_id="dup-1")
        self.assertEqual(first["node"], "N05")
        again = engine.command(run["id"], "advance", run["version"], note="跑提案", command_id="dup-1")
        self.assertEqual(again["version"], first["version"], "迟到的重复结果不得推进版本")
        self.assertEqual(again["node"], "N05")

    def test_duplicate_result_does_not_double_bill(self):
        """⑬ 重复结果不重复计费：席位调用次数必须不变。"""
        provider = ScriptedProvider(scripted_all())
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        engine.command(run["id"], "advance", run["version"], note="跑提案", command_id="dup-2")
        after_first = provider.count(kind="proposal")
        self.assertEqual(after_first, 4)
        engine.command(run["id"], "advance", run["version"], note="跑提案", command_id="dup-2")
        self.assertEqual(provider.count(kind="proposal"), after_first,
                         "重复命令不得重新派发提案")

    def test_same_action_with_a_new_command_id_is_rejected_after_advance(self):
        """迟到的"又一份结果"用新命令标识提交 → 版本已变，409 stale_version。

        （`advance` 在 N05 仍合法，所以拦下它的不是 transition_denied 而是版本冲突 ——
        这正是"旧版本回复"该有的表现：客户端拿着过期快照回来。）
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = _walk_to(engine, make_run(engine), "N04", 30)
        advanced = engine.command(run["id"], "advance", run["version"], note="跑提案")
        with self.assertRaises(WorkflowError) as caught:
            engine.command(advanced["id"], "advance", run["version"], note="迟到的重复结果")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "stale_version"))

    def test_attempts_are_recorded_once_per_dispatch(self):
        """每个席位每次派发恰好一条 attempt，不会因为并发汇合重复记账。"""
        provider = ScriptedProvider(scripted_all())
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        after = feed(engine, run, "advance")
        proposal_attempts = [item for item in after["attempts"] if item.get("node") == "N04"]
        self.assertEqual(len(proposal_attempts), 4)
        self.assertEqual(len({item["role"] for item in proposal_attempts}), 4, "四个席位各一条")
        self.assertEqual(len({item["id"] for item in proposal_attempts}), 4, "attempt id 不得重复")


class UsageAndCheckpointTests(Asserts):
    """⑭ 检查点恢复与多次尝试费用。"""

    def test_usage_aggregates_over_all_attempts(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        usage = run["usage"]
        self.assertEqual(usage["calls"], len(run["attempts"]))
        self.assertGreater(usage["calls"], 10)
        self.assertGreater(usage["total_tokens"], 0)
        # 未知值不许当 0：演示 provider 不计费，billed_calls 就是 0 而不是 None。
        self.assertEqual(usage["billed_calls"], 0)
        # `partial=True` 表示"有 attempt 的 usage 不完整"，不是错误，但必须真的反映事实。
        with_usage = [item for item in run["attempts"] if "usage" in item]
        expected_partial = len(with_usage) != len(run["attempts"])
        self.assertIs(usage["partial"], expected_partial,
                      f"partial 标记与实际不符：{len(with_usage)}/{len(run['attempts'])} 条 attempt 有 usage")

    def test_usage_is_not_zero_for_unknown_values(self):
        """空运行的 usage：token 是 0（确实没花），但语义上必须能区分"没跑过"。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        self.assertEqual(run["usage"]["calls"], 0)
        self.assertEqual(run["usage"]["total_tokens"], 0)
        self.assertEqual(run["attempts"], [])

    def test_retry_does_not_rebill_successful_seats(self):
        """缺口 `[REQ-TO-ORCH] Issue 8`（O4 重试不重复计费）。

        契约 §5 O4：重试只重跑 `status in {failed, absent, timeout}` 的 attempt，
        已成功席位的产物复用并标 `reused_from`；`usage.billed_calls` 只算真的新调用，
        `usage.reused_calls >= 1`。
        实际：`retry` 重跑整个节点，四席全部重新调用，`reused_from`/`reused_calls` 都不存在。
        """
        provider = ScriptedProvider(scripted_all({
            ("evidence", "proposal"): [timeout(), (lambda role, payload: _demo_data(role, payload))],
        }))
        engine = make_engine(self, provider)
        run = _walk_to(engine, make_run(engine), "N04", 30)
        failed = feed(engine, run, "advance")
        self.assertEqual(failed["status"], "failed")
        first_round = provider.count(kind="proposal")
        self.assertEqual(first_round, 4)

        recovered = feed(engine, failed, "retry")
        self.assertNotEqual(recovered["status"], "failed")
        # 已经成功的三个席位不该被再次调用：总调用数应只多 1 次（失败那席）。
        self.assertLessEqual(provider.count(kind="proposal"), first_round + 1,
                             "重试只该重跑失败的席位")
        reused = [item for item in recovered["attempts"] if item.get("reused_from")]
        self.assertTrue(reused, "复用的 attempt 必须标 reused_from")
        self.assertGreaterEqual(recovered["usage"].get("reused_calls", 0), 1)

    def test_checkpoints_survive_a_restart_and_history_still_readable(self):
        """⑭ 检查点恢复：换一个引擎实例（=重启进程）后历史版本仍能取到且一致。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        snapshot_before = engine.get_run(run["id"], at=18)

        restarted = reopen_engine(engine)
        snapshot_after = restarted.get_run(run["id"], at=18)
        self.assertEqual(snapshot_after["version"], 18)
        self.assertEqual(snapshot_after["stage"], snapshot_before["stage"])
        self.assertEqual(snapshot_after["node"], snapshot_before["node"])
        self.assertEqual([event["seq"] for event in snapshot_after["events"]],
                         [event["seq"] for event in snapshot_before["events"]])
        self.assertEqual(restarted.store.gaps(run["id"]), [])

    def test_checkpoint_table_is_not_empty_and_matches_checksums(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        checkpoints = engine.store.checkpoints_after(run["id"], 0)
        self.assertGreaterEqual(len(checkpoints), 2, "长轨迹应有多个检查点（每 20 条一份）")
        events_by_seq = {event["seq"]: event for event in run["events"]}
        for item in checkpoints:
            self.assertEqual(item["checksum"], events_by_seq[item["seq"]]["checksum"],
                             f"检查点 seq={item['seq']} 的 checksum 与事件不一致")

    def test_attempt_usage_is_recorded_per_seat(self):
        """⑭ 多次尝试的费用要能逐条回查（不能只有一个总数）。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        with_usage = [item for item in run["attempts"] if "usage" in item]
        self.assertGreaterEqual(len(with_usage), 10)
        for item in with_usage:
            self.assertIn("total_tokens", item["usage"])
            self.assertIn("source", item["usage"])


if __name__ == "__main__":
    unittest.main()

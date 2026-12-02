"""事件契约回归（契约 §2 / DATA-02）。

锁定四件事：
1. **字段齐全**：16 个契约字段永远都在，老前端依赖的 7 个字段一个不少；
2. **封闭词表**：词表外的 `type` 必须抛 `EventValidationError`，不许静默落库；
3. **序号连续 + 幂等**：`seq` 1..N 不跳号，`id == E-<seq>`，同 `command_id` 不新增事件；
4. **因果链**：`parent_id` 指向上游、不指向未来；`checksum` 可复算；脱敏期不带正文。
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support.harness import (  # noqa: E402
    Asserts,
    ScriptedProvider,
    advance_all,
    feed,
    make_engine,
    make_run,
)
from workflow import events as event_lib  # noqa: E402
from workflow.engine import WorkflowError  # noqa: E402
from workflow.provider import _demo_data  # noqa: E402
from workflow.store import DuplicateCommand, RunStore, SequenceGap  # noqa: E402

CONTRACT_FIELDS = ("seq", "id", "run_id", "type", "title", "timestamp", "received_at",
                   "stage", "node", "parent_id", "related_ids", "object_id", "object_version",
                   "input_snapshot_id", "checksum", "cause", "details")
LEGACY_FIELDS = ("seq", "type", "title", "timestamp", "stage", "node", "details")
CHECKSUM = re.compile(r"^sha256:[0-9a-f]{64}$")


def scripted_all():
    return {("*", kind): (lambda role, payload: _demo_data(role, payload))
            for kind in ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")}


def full_run(case):
    engine = make_engine(case, ScriptedProvider(scripted_all()))
    run = advance_all(engine, make_run(engine))
    assert run["status"] == "completed", (run["status"], run["node"], run["error"])
    return engine, run


class EventFieldTests(Asserts):
    """1. 字段齐全 + 老字段向后兼容。"""

    def test_every_event_carries_the_full_contract_field_set(self):
        engine, run = full_run(self)
        self.assertGreaterEqual(len(run["events"]), 60)
        for event in run["events"]:
            self.assert_event_fields(event, CONTRACT_FIELDS)
            self.assertEqual(event_lib.validate(event), [], f"{event['id']} 字段校验未通过")

    def test_legacy_fields_survive_for_the_old_frontend(self):
        engine, run = full_run(self)
        for event in run["events"]:
            for field in LEGACY_FIELDS:
                self.assertIn(field, event, f"{event['id']} 丢了老字段 {field}")
            self.assertIsInstance(event["details"], dict)

    def test_checksum_is_sha256_and_recomputable(self):
        engine, run = full_run(self)
        for event in run["events"]:
            self.assertRegex(event["checksum"], CHECKSUM)
            self.assertEqual(len(event["checksum"]), 7 + 64)
            # 复算必须一致：checksum 只覆盖业务内容（received_at 不参与）。
            self.assertEqual(event["checksum"], event_lib.checksum(event),
                             f"{event['id']} 的 checksum 无法复算")

    def test_store_verify_reports_no_tampering(self):
        engine, run = full_run(self)
        report = engine.store.verify(run["id"])
        self.assertIs(report["ok"], True)
        self.assertEqual(report["bad"], [])
        self.assertEqual(report["gaps"], [])
        self.assertGreater(report["checked"], 60)

    def test_unknown_values_are_null_not_zero(self):
        """未知不许填 0：新建运行的首条事件没有父事件，`parent_id` 必须是 None。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        first = run["events"][0]
        self.assertEqual(first["type"], "run.created")
        self.assertIsNone(first["parent_id"], "首事件没有父事件，必须是 null 而不是 'E-0'")
        self.assertIsNone(first["cause"])
        self.assertEqual(first["related_ids"], [], "related_ids 是空列表，不是 None 也不是 0")
        # run.created 之前没有版本：object_version 只能是 null（写 0 就是"未知当 0"，契约 §8 禁止）。
        self.assertIsNone(first["object_version"],
                          "首事件的 object_version 必须为 null；写 0 等于把未知当 0")
        self.assertEqual(event_lib.validate(first), [])


class EventVocabularyTests(Asserts):
    """2. 封闭词表：新增 type 必须先改契约。"""

    def test_event_types_module_matches_contract_section_2(self):
        documented = {
            "run.created", "run.paused", "run.resumed", "run.cancelled", "run.completed", "run.forked",
            "node.started", "node.completed", "node.failed", "node.blocked", "gate.checked",
            "agent.started", "agent.completed", "agent.failed", "agent.absent", "agent.timeout",
            "proposals.released", "objection.raised", "objection.resolved", "discussion.reopened",
            "human.requested", "human.approved", "human.returned", "step.interrupted",
            "budget.exceeded", "evidence.linked", "delivery.committed", "delivery.tested",
            "delivery.reviewed",
        }
        self.assertEqual(set(event_lib.EVENT_TYPES), documented)
        self.assertEqual(len(event_lib.EVENT_TYPES), 29)

    def test_every_type_has_metadata(self):
        described = {item["type"] for item in event_lib.describe_types()}
        self.assertEqual(described, set(event_lib.EVENT_TYPES),
                         "EVENT_META 缺一项就会让 describe_types() KeyError")

    def test_type_outside_the_vocabulary_raises(self):
        with self.assertRaises(event_lib.EventValidationError) as caught:
            event_lib.build(1, "run-1", "node.rejected", "不在词表里", stage="S0", node="N01")
        self.assertIn("node.rejected", str(caught.exception))
        self.assertEqual(caught.exception.code, "invalid_event")

    def test_emitted_types_are_all_inside_the_vocabulary(self):
        engine, run = full_run(self)
        for event in run["events"]:
            self.assertIn(event["type"], event_lib.EVENT_TYPES,
                          f"{event['id']} 用了词表外的 type {event['type']!r}")
        seen = {event["type"] for event in run["events"]}
        for required in ("run.created", "node.completed", "agent.completed", "gate.checked",
                         "proposals.released", "human.approved", "run.completed"):
            self.assertIn(required, seen, f"完整轨迹里应当出现 {required}")


class EventSequenceTests(Asserts):
    """3. 序号连续 + 命令幂等。"""

    def test_sequence_is_contiguous_and_equals_run_version(self):
        engine, run = full_run(self)
        self.assert_events_monotonic(run)
        self.assert_no_gaps(run, engine.store)
        self.assertEqual(engine.store.contiguous_through(run["id"]), run["version"])

    def test_ids_follow_e_seq(self):
        engine, run = full_run(self)
        for event in run["events"]:
            self.assertEqual(event["id"], f"E-{event['seq']}")

    def test_duplicate_command_id_does_not_add_events(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = feed(engine, make_run(engine), "advance")
        first = engine.command(run["id"], "approve", run["version"], note="确认", command_id="evt-幂等")
        repeat = engine.command(run["id"], "approve", run["version"], note="确认", command_id="evt-幂等")
        self.assertEqual(len(repeat["events"]), len(first["events"]))
        self.assertEqual(engine.store.gaps(run["id"]), [])

    def test_store_rejects_duplicate_command_at_the_persistence_layer(self):
        """幂等在**存储层**也成立（不只靠 engine 的那层预检）。"""
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            store = RunStore(Path(folder) / "dup.sqlite3")
            state = {"id": "run-dup", "version": 0, "stage": "S0", "node": "N01",
                     "status": "ready", "artifacts": []}
            store.append(state, "run.created", "新建", {})
            store.append(store.get("run-dup"), "node.completed", "第一次", {}, "cid-1", "advance")
            with self.assertRaises(DuplicateCommand) as caught:
                store.append(store.get("run-dup"), "node.completed", "第二次", {}, "cid-1", "advance")
            self.assertEqual(caught.exception.code, "duplicate_command")
            self.assertEqual(len(store.events("run-dup")), 2)

    def test_store_rejects_sequence_gaps(self):
        """跳号必须报错，不能静默回填（契约 §2）。"""
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            store = RunStore(Path(folder) / "gap.sqlite3")
            state = {"id": "run-gap", "version": 0, "stage": "S0", "node": "N01",
                     "status": "ready", "artifacts": []}
            store.append(state, "run.created", "新建", {})
            broken = store.get("run-gap")
            broken["version"] = 9  # 人为跳号
            with self.assertRaises(SequenceGap) as caught:
                store.append(broken, "node.completed", "跳号", {})
            self.assertEqual(caught.exception.code, "sequence_gap")

    def test_gaps_are_detectable_after_deleting_an_event(self):
        """DATA 的可测抓手：删一条事件后 `gaps()` 必须报出来。"""
        import sqlite3
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "gaps.sqlite3"
            store = RunStore(database)
            state = {"id": "run-hole", "version": 0, "stage": "S0", "node": "N01",
                     "status": "ready", "artifacts": []}
            store.append(state, "run.created", "一", {})
            for index in range(2, 5):
                store.append(store.get("run-hole"), "node.completed", f"第{index}条", {})
            self.assertEqual(store.gaps("run-hole"), [])
            connection = sqlite3.connect(database)
            with connection:
                connection.execute("DELETE FROM events WHERE run_id=? AND seq=?", ("run-hole", 2))
            connection.close()
            self.assertEqual(store.gaps("run-hole"), [2])
            self.assertEqual(store.contiguous_through("run-hole"), 1)


class EventCausalityTests(Asserts):
    """4. 因果链与脱敏。"""

    def test_most_events_carry_a_parent_or_a_cause(self):
        """ORCH 已接上因果链：完整轨迹里绝大多数事件应能指向上游。"""
        engine, run = full_run(self)
        with_parent = sum(1 for event in run["events"] if event["parent_id"])
        with_cause = sum(1 for event in run["events"] if event["cause"])
        self.assertGreaterEqual(with_parent, len(run["events"]) - 5,
                                f"只有 {with_parent}/{len(run['events'])} 条事件有 parent_id")
        self.assertGreater(with_cause, 0, "cause 至少要有值（契约 §2：因果不靠时间戳）")

    def test_parent_ids_never_point_to_the_future_or_self(self):
        engine, run = full_run(self)
        by_id = {event["id"]: event["seq"] for event in run["events"]}
        for event in run["events"]:
            parent = event["parent_id"]
            if parent is None:
                continue
            self.assertIn(parent, by_id, f"{event['id']} 的 parent_id {parent} 指向不存在的事件")
            self.assertLess(by_id[parent], event["seq"],
                            f"{event['id']} 的 parent_id {parent} 指向未来或自身")

    def test_agent_events_point_back_to_their_dispatch(self):
        engine, run = full_run(self)
        started = {event["details"]["attempt_id"]: event
                   for event in run["events"] if event["type"] == "agent.started"}
        completed = [event for event in run["events"] if event["type"] == "agent.completed"]
        self.assertTrue(completed)
        for event in completed:
            attempt_id = event["details"]["attempt_id"]
            self.assertIn(attempt_id, started, f"{event['id']} 对应的 agent.started 不存在")
            self.assertEqual(event["object_id"], attempt_id,
                             "agent.completed 的 object_id 应指向它自己的 attempt")

    def test_proposals_released_comes_after_all_four_proposals(self):
        """TEST-01① 的事件侧：公开事件必须晚于全部四个 agent.completed。"""
        engine, run = full_run(self)
        released = next(event for event in run["events"] if event["type"] == "proposals.released")
        proposals = [event for event in run["events"]
                     if event["type"] == "agent.completed" and event["node"] == "N04"]
        self.assertEqual(len(proposals), 4, "四席提案应有四条 agent.completed")
        for event in proposals:
            self.assertLess(event["seq"], released["seq"], "提案正文必须先于公开事件产生")

    def test_content_hidden_phase_never_leaks_proposal_text(self):
        """契约 §2 脱敏：`content_visible=False` 期间 details 里不得出现正文。"""
        engine, run = full_run(self)
        forbidden = {"proposal", "proposals", "summary", "rationale", "text"}
        for event in run["events"]:
            details = event["details"]
            if event.get("content_visible") is False or details.get("content_visible") is False:
                self.assertEqual(forbidden & set(details), set(),
                                 f"{event['id']} 在脱敏期泄漏了正文字段")

    def test_state_hides_proposals_until_release(self):
        """契约 §5 不变量 1 的活体版本。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        self.assertFalse(run["proposal_release"])
        self.assertEqual(run["proposals"], [])
        self.assert_release_hidden(run)
        released_run = advance_all(engine, run)
        self.assertTrue(released_run["proposal_release"])
        self.assertEqual(len(released_run["proposals"]), 4)
        self.assert_release_hidden(released_run)

    def test_event_serialises_to_json(self):
        """`/api/runs/{id}/events` 会直接 json 序列化：不允许出现不可序列化的值。"""
        engine, run = full_run(self)
        for event in run["events"]:
            self.assertIsInstance(json.loads(json.dumps(event, ensure_ascii=False)), dict)


class EventLockstepWithStoreTests(Asserts):
    """事件与快照一致：`get_run(at=N)` 的 events 末尾必须正好是 seq=N。"""

    def test_history_events_are_truncated_at_the_requested_seq(self):
        engine, run = full_run(self)
        for seq in (1, 2, 5, 18, 40):
            history = engine.get_run(run["id"], at=seq)
            self.assertEqual(history["version"], seq)
            self.assertEqual([event["seq"] for event in history["events"]],
                             list(range(1, seq + 1)))

    def test_checkpoints_exist_for_replay(self):
        engine, run = full_run(self)
        checkpoints = engine.store.checkpoints_after(run["id"], 0)
        self.assertGreaterEqual(len(checkpoints), 1, "至少要有 seq=1 的基准检查点")
        self.assertEqual(checkpoints[0]["seq"], 1)
        for item in checkpoints:
            self.assertIn("snapshot", item)
            self.assertRegex(item["checksum"], CHECKSUM)


if __name__ == "__main__":
    unittest.main()

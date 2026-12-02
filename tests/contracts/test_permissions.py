"""权限契约回归（契约 §4 / RULE-02）。

锁三件事：
1. `CAPABILITIES` 表与契约 §4 **逐行对齐**（多一条要有理由，少一条就是缺口）；
2. 动作 → 能力映射（`allowed_commands`）在各状态下给出确定结果；
3. 越权码是结构化常量 `forbidden` / `replay_readonly`，不是 403 文本。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support.harness import Asserts  # noqa: E402
from workflow import permissions  # noqa: E402

HOST = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}
OPERATOR = {"id": "u-operator", "name": "值班", "seat": "host", "role": "operator"}
PRODUCT = {"id": "u-product", "name": "产品", "seat": "product", "role": "participant"}
OBSERVER = {"id": "u-observer", "name": "观察者", "seat": "observer", "role": "observer"}
RECORDER = {"id": "u-recorder", "name": "记录", "seat": "recorder", "role": "participant"}

CONTRACT_CAPABILITIES = {
    "submit_proposal": {"seat": ["product", "technology", "evidence", "challenger"], "self_only": True},
    "critique": {"seat": ["product", "technology", "evidence", "challenger"], "self_only": True},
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


class CapabilityTableTests(Asserts):
    """1. 能力表与契约 §4 对齐。"""

    def test_every_contract_capability_exists_with_the_same_grants(self):
        for capability, spec in CONTRACT_CAPABILITIES.items():
            self.assertIn(capability, permissions.CAPABILITIES, f"契约 §4 的 {capability} 没实现")
            actual = permissions.CAPABILITIES[capability]
            for key in ("seat", "role"):
                if key in spec:
                    self.assertEqual(actual.get(key), spec[key], f"{capability}.{key} 与契约不一致")
            if spec.get("self_only"):
                self.assertIs(actual.get("self_only"), True, f"{capability} 必须 self_only")

    def test_added_capabilities_are_documented_not_silent(self):
        """多出来的能力必须有出处：`approve_delivery` 是 DEV-A 的交付确认（已在 notes 里提过）。"""
        extra = set(permissions.CAPABILITIES) - set(CONTRACT_CAPABILITIES)
        self.assertEqual(extra, {"approve_delivery"},
                         f"出现了未登记的额外能力：{sorted(extra)}；请先改契约 §4")

    def test_seat_and_role_enums_are_closed(self):
        self.assertEqual(set(permissions.SEATS),
                         {"product", "technology", "evidence", "challenger", "recorder", "host", "observer"})
        self.assertEqual(set(permissions.ROLES), {"participant", "host", "operator", "observer"})

    def test_actor_directory_has_seven_entries_with_capabilities(self):
        actors = permissions.describe_actors()
        self.assertEqual(len(actors), 7)
        self.assertEqual(actors[0]["id"], "u-host")
        for actor in actors:
            self.assertEqual({"id", "name", "seat", "role", "capabilities"}, set(actor))
            self.assertIn(actor["seat"], permissions.SEATS)
            self.assertIn(actor["role"], permissions.ROLES)
        seats = {actor["seat"] for actor in actors}
        self.assertEqual(seats, set(permissions.SEATS))


class AllowedCommandsTests(Asserts):
    """2. 动作 → 能力的实际映射。"""

    def test_host_sees_human_actions_and_observer_sees_none(self):
        waiting = {"status": "waiting_human", "node": "N02", "waiting": {"id": "HITL-1"}}
        self.assertEqual(permissions.allowed_commands(waiting, HOST),
                         ["approve", "return", "pause", "cancel"])
        self.assertEqual(permissions.allowed_commands(waiting, OPERATOR),
                         ["pause", "cancel"],
                         "值班操作员能暂停但不能确认，这是契约 §4 的分工")
        self.assertEqual(permissions.allowed_commands(waiting, PRODUCT), [])
        self.assertEqual(permissions.allowed_commands(waiting, OBSERVER), [])

    def test_operator_can_advance_and_retry(self):
        ready = {"status": "ready", "node": "N01"}
        self.assertEqual(permissions.allowed_commands(ready, OPERATOR), ["advance", "pause", "cancel"])
        failed = {"status": "failed", "node": "N03"}
        self.assertEqual(permissions.allowed_commands(failed, OPERATOR), ["retry", "cancel"])

    def test_terminal_and_replay_states_have_no_commands(self):
        """契约 §5 不变量 4/5。"""
        self.assertEqual(permissions.allowed_commands({"status": "completed", "node": "DEV-A"}), [])
        self.assertEqual(permissions.allowed_commands({"status": "cancelled", "node": "N01"}, HOST), [])
        self.assertEqual(permissions.allowed_commands({"status": "ready", "node": "N01", "replay": True}), [])
        self.assertEqual(permissions.allowed_commands({"status": "ready", "node": "N01", "replay": True}, HOST), [])

    def test_running_and_unknown_states_have_no_commands(self):
        self.assertEqual(permissions.allowed_commands({"status": "running", "node": "N01"}, HOST), [])
        self.assertEqual(permissions.allowed_commands({}, HOST), [])
        self.assertEqual(permissions.allowed_commands(None, HOST), [])

    def test_unknown_actor_gets_no_commands_instead_of_host_privileges(self):
        waiting = {"status": "waiting_human", "node": "N02", "waiting": {"id": "HITL-1"}}
        for actor in ("u-不存在", {"id": "u-x", "seat": "不存在的席位"}, 42):
            self.assertEqual(permissions.allowed_commands(waiting, actor), [],
                             f"未知身份 {actor!r} 不许降级成 host")

    def test_resolve_objection_appears_only_when_a_non_value_objection_is_open(self):
        blocked_fact = {"status": "blocked", "node": "N08",
                        "objections": [{"id": "O-1", "type": "fact", "status": "open"}]}
        self.assertIn("resolve_objection", permissions.allowed_commands(blocked_fact, HOST))
        blocked_value = {"status": "blocked", "node": "N08",
                         "objections": [{"id": "O-1", "type": "value", "status": "open"}]}
        self.assertNotIn("resolve_objection", permissions.allowed_commands(blocked_value, HOST),
                         "value 类异议必须走 HITL-2，不能在本机点按钮关掉")
        blocked_resolved = {"status": "blocked", "node": "N08",
                            "objections": [{"id": "O-1", "type": "fact", "status": "resolved"}]}
        self.assertNotIn("resolve_objection", permissions.allowed_commands(blocked_resolved, HOST))

    def test_retry_on_a_blocked_discussion_only_before_round_limit(self):
        base = {"status": "blocked", "node": "N11", "objections": []}
        self.assertIn("retry", permissions.allowed_commands({**base, "round": 1, "max_rounds": 5}, HOST))
        self.assertNotIn("retry", permissions.allowed_commands({**base, "round": 5, "max_rounds": 5}, HOST),
                         "轮次到上限后只能人工裁决，不能无限重开")


class ForbiddenCodeTests(Asserts):
    """3. 越权码是结构化常量。"""

    def test_error_codes_are_the_contract_constants(self):
        self.assertEqual(permissions.FORBIDDEN, "forbidden")
        self.assertEqual(permissions.STALE_VERSION, "stale_version")
        self.assertEqual(permissions.DUPLICATE_COMMAND, "duplicate_command")
        self.assertEqual(permissions.REPLAY_READONLY, "replay_readonly")
        self.assertEqual(permissions.TRANSITION_DENIED, "transition_denied")
        self.assertEqual(permissions.NOTE_REQUIRED, "note_required")

    def test_require_raises_forbidden_with_403(self):
        with self.assertRaises(permissions.Forbidden) as caught:
            permissions.require(PRODUCT, "approve_hitl1", {"status": "waiting_human", "node": "N02"})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(caught.exception.code, "forbidden")

    def test_require_on_replay_raises_replay_readonly(self):
        with self.assertRaises(permissions.Forbidden) as caught:
            permissions.require(HOST, "advance", {"status": "ready", "node": "N01", "replay": True})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(caught.exception.code, "replay_readonly")

    def test_require_passes_for_the_host(self):
        self.assertIsNone(permissions.require(HOST, "signoff_hitl3", {"status": "waiting_human", "node": "N15"}))

    def test_normalize_rejects_unknown_strings_and_seats(self):
        with self.assertRaises(permissions.Forbidden):
            permissions.normalize("u-不存在")
        with self.assertRaises(permissions.Forbidden):
            permissions.normalize({"id": "u-x", "seat": "不是席位"})
        with self.assertRaises(permissions.Forbidden):
            permissions.normalize(3.14)
        # None 是"本机默认主持人"，不是未知身份。
        self.assertEqual(permissions.normalize(None)["id"], "u-host")

    def test_can_never_raises_only_returns_false(self):
        for actor in ("u-不存在", {"seat": "坏"}, None, 42):
            self.assertIs(permissions.can(actor, "advance", {"status": "ready", "node": "N01"}), False
                          if actor is not None else permissions.can(actor, "advance", {"status": "ready", "node": "N01"}))


class SelfOnlyTests(Asserts):
    """`submit_proposal` / `critique` 是"对自己席位动手"。"""

    def test_participant_can_only_act_for_their_own_seat(self):
        self.assertIs(permissions.can(PRODUCT, "submit_proposal", {}), True)
        self.assertIs(permissions.can(PRODUCT, "submit_proposal", {}, target=PRODUCT), True)
        self.assertIs(permissions.can(PRODUCT, "submit_proposal", {}, target=RECORDER),
                      False, "不能替别的席位提交提案")
        self.assertIs(permissions.can(OBSERVER, "submit_proposal", {}), False, "观察者不是提案席位")


if __name__ == "__main__":
    unittest.main()

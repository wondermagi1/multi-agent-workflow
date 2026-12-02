"""G0 / G2 / G4 / G5 的真计算回归（契约 §3 硬要求 1：禁止图章）。

这四门在基线里曾经全是 `("标签", True)` 的图章 —— 构造缺字段的 state 也照样通过。
每条用例都是同一个套路：
  1. 先用 `gate_state()` 证明基线**确实能过**（否则负例毫无意义）；
  2. 再精确破坏一个字段，断言对应的 check 变红、别的 check 不受牵连；
  3. 断言 evidence 里出现具体数字/标识（"门禁能解释"的唯一证据）。

TEST-02 的人工/权限部分在 `test_human_actions.py`。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support import states  # noqa: E402
from support.harness import Asserts  # noqa: E402

HOST = {"id": "u-host", "seat": "host", "role": "host"}
PRODUCT = {"id": "u-product", "seat": "product", "role": "participant"}


class GateBaselineTests(Asserts):
    """基线自证：一份完整 state 六门全过，且 29 项检查一项不少。"""

    def test_all_six_gates_pass_on_a_complete_state(self):
        passed = {}
        for gate_id in ("G0", "G1", "G2", "G3", "G4", "G5"):
            result = states.evaluate(gate_id, states.gate_state())
            passed[gate_id] = result["passed"]
            self.assertEqual(result["blocking"], [], f"{gate_id} 在完整 state 上不应有阻塞项")
        self.assertEqual(passed, {f"G{i}": True for i in range(6)})

    def test_check_ids_match_the_documented_29(self):
        from workflow import rules

        expected = {
            "G0": ["G0.brief", "G0.constraints", "G0.tasks", "G0.seats", "G0.hitl1"],
            "G1": ["G1.proposals", "G1.candidates", "G1.objections", "G1.stances", "G1.support", "G1.rounds"],
            "G2": ["G2.fields", "G2.candidates", "G2.comparability", "G2.risks_validation"],
            "G3": ["G3.reviews", "G3.plan_version", "G3.verdicts", "G3.scores", "G3.objections"],
            "G4": ["G4.items", "G4.traceability", "G4.titles", "G4.unresolved"],
            "G5": ["G5.confirmation", "G5.scope_items", "G5.spec_version", "G5.signer_permission",
                   "G5.objections"],
        }
        for gate_id, ids in expected.items():
            actual = [item["id"] for item in states.evaluate(gate_id, states.gate_state())["checks"]]
            self.assertEqual(actual, ids, f"{gate_id} 的检查项与契约 §3 不一致")
        self.assertEqual(len(rules.check_ids()), 29, "契约 §3 是 29 项检查")
        self.assertEqual(sorted(rules.check_ids()), sorted(rules.check_ids()))

    def test_gate_judgement_code_has_no_literal_stamps(self):
        """契约 §3 硬要求 1：**判据本身**不能是 `("标签", True)` 字面量。

        只扫 `workflow/rules.py`（判据所在文件）—— 它必须全绿。
        """
        self.assert_no_literal_true_checks(Path(__file__).resolve().parents[2] / "workflow" / "rules.py")

    def test_no_literal_stamps_anywhere_in_workflow_package(self):
        """缺口：`engine.py` 还有 5 处 `("标签", True)`，见 `[REQ-TO-ORCH]` Issue 1。

        `_gate(state, gate_id, checks=None)` 现在**完全不用** `checks` 参数
        （判据来自 `rules.evaluate`），但 `_plan` / `_requirements` / `_approve` 三个
        调用点还在传这些字面量。它们已不参与判定（所以六门仍然真算、全部通过），
        但作为"图章"留在代码里会让 §3 硬要求 1 无法自查。

        删掉这三个调用点的 `checks` 实参即可（纯删，不改语义）。归 **ORCH**。
        """
        self.assert_no_literal_true_checks()


class G0BriefTests(Asserts):
    """G0 定题：简报、约束、任务图、席位、HITL-1 五项真算。"""

    def test_missing_hitl1_confirmation_blocks_g0(self):
        """TEST-02 ⑨ 的前置：没有确认记录时 G0 不许过。"""
        result = states.evaluate("G0", states.gate_state(decisions=[]))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G0.hitl1"])
        item = states.check(result, "G0.hitl1")
        self.assertEqual(item["reason_code"], "no_confirmation")
        self.assertIn("HITL-1", item["evidence"])

    def test_brief_without_goals_blocks_g0(self):
        empty = states.artifact("brief", {**states.brief(), "goals": []}, artifact_id="A-1")
        result = states.evaluate("G0", states.gate_state(
            artifacts=[empty, states.artifact("brief_baseline", {"goals": []}, artifact_id="A-2")]))
        self.assertIs(result["passed"], False)
        self.assertIn("G0.brief", result["blocking"])
        self.assertIn("goals=0", states.check(result, "G0.brief")["evidence"])

    def test_cyclic_task_graph_blocks_g0(self):
        cycle = [{"id": "W01", "title": "一", "role": "product", "difficulty": "low", "depends_on": ["W02"]},
                 {"id": "W02", "title": "二", "role": "product", "difficulty": "low", "depends_on": ["W01"]}]
        brief = {**states.brief(), "tasks": cycle}
        result = states.evaluate("G0", states.gate_state(artifacts=[states.artifact("brief", brief)]))
        self.assertIs(result["passed"], False)
        self.assertIn("G0.tasks", result["blocking"])
        item = states.check(result, "G0.tasks")
        self.assertEqual(item["reason_code"], "cyclic_dependency")
        self.assertIn("acyclic=false", item["evidence"])

    def test_duplicate_task_id_blocks_g0(self):
        rows = [{"id": "W01", "title": "一", "role": "product", "difficulty": "low", "depends_on": []},
                {"id": "W01", "title": "二", "role": "product", "difficulty": "low", "depends_on": []}]
        result = states.evaluate("G0", states.gate_state(
            artifacts=[states.artifact("brief", {**states.brief(), "tasks": rows})]))
        self.assertIn("G0.tasks", result["blocking"])
        self.assertEqual(states.check(result, "G0.tasks")["reason_code"], "duplicate_id")

    def test_unknown_dependency_blocks_g0(self):
        brief = {**states.brief(), "tasks": [
            {"id": "W01", "title": "一", "role": "product", "difficulty": "low", "depends_on": ["W99"]}]}
        result = states.evaluate("G0", states.gate_state(artifacts=[states.artifact("brief", brief)]))
        self.assertIn("G0.tasks", result["blocking"])
        self.assertEqual(states.check(result, "G0.tasks")["reason_code"], "unknown_dependency")
        self.assertIn("W99", states.check(result, "G0.tasks")["evidence"])

    def test_unregistered_constraints_field_blocks_g0(self):
        """`constraints` 允许为空，但**必须登记**（缺失 ≠ 空数组）。"""
        partial = {"summary": "摘要", "goals": ["目标"], "tasks": states.tasks()}  # 缺 constraints/assumptions
        result = states.evaluate("G0", states.gate_state(
            artifacts=[states.artifact("brief", partial, artifact_id="A-1")]))
        self.assertIs(result["passed"], False)
        self.assertIn("G0.constraints", result["blocking"])
        self.assertEqual(states.check(result, "G0.constraints")["reason_code"], "unregistered_field")

    def test_missing_seats_cannot_be_verified(self):
        result = states.evaluate("G0", states.gate_state(seats=[]))
        self.assertIn("G0.seats", result["blocking"])
        self.assertEqual(states.check(result, "G0.seats")["reason_code"], "seats_unregistered")


class G2PlanTests(Asserts):
    """G2 方案：字段、候选引用、可比较性、风险验证。"""

    def test_plan_without_tradeoff_reasoning_blocks_g2(self):
        """approach 只写路径、不写保留/放弃 → G2 不通过（这就是"图章"最容易复活的地方）。"""
        plan = states.plan_artifact(approach="按阶段交付，先做核心再做扩展。")
        result = states.evaluate("G2", states.gate_state(artifacts=[plan]))
        self.assertIs(result["passed"], False)
        self.assertIn("G2.comparability", result["blocking"])
        item = states.check(result, "G2.comparability")
        self.assertEqual(item["reason_code"], "plan_not_comparable")
        self.assertIn("保留/放弃=无", item["evidence"])

    def test_plan_referencing_unknown_candidate_blocks_g2(self):
        plan = states.plan_artifact(candidates=("C-1", "C-99"))
        result = states.evaluate("G2", states.gate_state(artifacts=[plan]))
        self.assertIs(result["passed"], False)
        self.assertIn("G2.candidates", result["blocking"])
        self.assertEqual(states.check(result, "G2.candidates")["reason_code"], "unknown_source")
        self.assertIn("C-99", states.check(result, "G2.candidates")["evidence"])

    def test_plan_missing_risks_blocks_g2(self):
        result = states.evaluate("G2", states.gate_state(artifacts=[states.plan_artifact(risks=())]))
        self.assertIs(result["passed"], False)
        self.assertIn("G2.risks_validation", result["blocking"])
        self.assertIn("risks=0", states.check(result, "G2.risks_validation")["evidence"])

    def test_missing_plan_reports_missing_artifact_not_silent_pass(self):
        result = states.evaluate("G2", states.gate_state(artifacts=[]))
        self.assertIs(result["passed"], False)
        self.assertEqual(len(result["blocking"]), 4, "四个检查项都该报缺失，而不是空 checks")
        self.assertEqual(states.check(result, "G2.fields")["reason_code"], "missing_artifact")
        self.assertIn("plan=缺失", states.check(result, "G2.fields")["evidence"])


class G4SpecTests(Asserts):
    """G4 规格：条目、可追溯、标题唯一、未决项登记。"""

    def test_unregistered_unresolved_list_blocks_g4(self):
        """`unresolved` 缺失 ≠ 空列表：契约要求显式登记。"""
        content = {"requirements": [{"id": "REQ-1", "title": "一", "acceptance": "可验收", "source_id": "C-1"}],
                   "plan_id": "PLAN-1"}
        result = states.evaluate("G4", states.gate_state(
            artifacts=[states.artifact("specification", content)]))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G4.unresolved"])
        item = states.check(result, "G4.unresolved")
        self.assertEqual(item["reason_code"], "unregistered_field")
        self.assertIn("unresolved=未登记", item["evidence"])

    def test_empty_unresolved_list_is_registered_and_passes(self):
        result = states.evaluate("G4", states.gate_state(
            artifacts=[states.spec_artifact(unresolved=())]))
        self.assertIs(states.check(result, "G4.unresolved")["passed"], True)
        self.assertIn("已登记", states.check(result, "G4.unresolved")["evidence"])

    def test_requirement_with_unknown_source_blocks_g4(self):
        spec = states.spec_artifact([("REQ-1", "一", "可验收", "P-不存在")])
        result = states.evaluate("G4", states.gate_state(artifacts=[spec]))
        self.assertIs(result["passed"], False)
        self.assertIn("G4.traceability", result["blocking"])
        self.assertEqual(states.check(result, "G4.traceability")["reason_code"], "unknown_source")
        self.assertIn("P-不存在", states.check(result, "G4.traceability")["evidence"])

    def test_requirement_without_acceptance_blocks_g4(self):
        spec = states.spec_artifact([("REQ-1", "一", "", "C-1")])
        result = states.evaluate("G4", states.gate_state(artifacts=[spec]))
        self.assertIn("G4.traceability", result["blocking"])
        self.assertEqual(states.check(result, "G4.traceability")["reason_code"], "missing_acceptance")

    def test_duplicate_requirement_titles_block_g4(self):
        spec = states.spec_artifact([("REQ-1", "同名", "可验收", "C-1"), ("REQ-2", "同名", "可验收", "C-1")])
        result = states.evaluate("G4", states.gate_state(artifacts=[spec]))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G4.titles"])
        self.assertEqual(states.check(result, "G4.titles")["reason_code"], "duplicate_title")

    def test_empty_spec_does_not_pass(self):
        spec = states.artifact("specification", {"requirements": [], "unresolved": [], "plan_id": "PLAN-1"})
        result = states.evaluate("G4", states.gate_state(artifacts=[spec]))
        self.assertIs(result["passed"], False)
        self.assertIn("G4.items", result["blocking"])
        self.assertIn("requirements=0 < 1", states.check(result, "G4.items")["evidence"])


class G5SignoffTests(Asserts):
    """G5 签收：确认记录、范围、版本一致、签收人权限、无阻塞。"""

    def test_scope_must_be_all_or_partial(self):
        """TEST-02 ⑧ 的判据侧：scope 写了个别的值 → G5 不放行。"""
        result = states.evaluate("G5", states.gate_state(decisions=[states.decision(scope="some", spec_version=9)]))
        self.assertIs(result["passed"], False)
        self.assertIn("G5.confirmation", result["blocking"])
        self.assertEqual(states.check(result, "G5.confirmation")["reason_code"], "scope_invalid")
        self.assertIn("scope=some", states.check(result, "G5.confirmation")["evidence"])

    def test_partial_signoff_out_of_range_blocks_g5(self):
        decision = states.decision(scope="partial", scope_items=["REQ-1", "REQ-99"], spec_version=9)
        result = states.evaluate("G5", states.gate_state(decisions=[decision]))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G5.scope_items"])
        self.assertEqual(states.check(result, "G5.scope_items")["reason_code"], "scope_invalid")
        self.assertIn("REQ-99", states.check(result, "G5.scope_items")["evidence"])

    def test_partial_signoff_with_in_range_items_passes(self):
        decision = states.decision(scope="partial", scope_items=["REQ-1"], spec_version=9)
        result = states.evaluate("G5", states.gate_state(decisions=[decision]))
        self.assertIs(states.check(result, "G5.scope_items")["passed"], True)
        self.assertIn("scope=partial", states.check(result, "G5.scope_items")["evidence"])

    def test_spec_version_mismatch_blocks_g5(self):
        """签收的不是当前规格版本 → 版本不一致。"""
        result = states.evaluate("G5", states.gate_state(decisions=[states.decision(spec_version=8)]))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G5.spec_version"])
        item = states.check(result, "G5.spec_version")
        self.assertEqual(item["reason_code"], "version_mismatch")
        self.assertIn("spec=A-9@9", item["evidence"])

    def test_non_host_signer_is_forbidden(self):
        """TEST-02 ⑤ 的判据侧：产品席不能签收。"""
        result = states.evaluate("G5", states.gate_state(decisions=[states.decision(spec_version=9)]),
                                 actor=PRODUCT)
        self.assertIs(result["passed"], False)
        self.assertIn("G5.signer_permission", result["blocking"])
        item = states.check(result, "G5.signer_permission")
        self.assertEqual(item["reason_code"], "invalid_identity")
        self.assertIn("signoff_hitl3=false", item["evidence"])

    def test_host_signer_passes_permission_check(self):
        result = states.evaluate("G5", states.gate_state(), actor=HOST)
        self.assertIs(states.check(result, "G5.signer_permission")["passed"], True)
        self.assertIn("seat=host", states.check(result, "G5.signer_permission")["evidence"])

    def test_unknown_actor_does_not_degrade_to_host(self):
        """未知身份不许降级成 host（permissions.normalize 的红线）。"""
        result = states.evaluate("G5", states.gate_state(decisions=[states.decision(spec_version=9)]),
                                 actor={"id": "u-x", "seat": "不是席位"})
        self.assertIs(result["passed"], False)
        self.assertIn("G5.signer_permission", result["blocking"])

    def test_expired_reply_is_not_a_confirmation(self):
        """TEST-02 ⑥ 的判据侧：过期回复不算确认。"""
        decision = states.decision(spec_version=9, decided_at="2026-12-02T10:00:00.000+00:00")
        result = states.evaluate("G5", states.gate_state(
            decisions=[decision],
            waiting={"id": "HITL-3", "expires_at": "2026-12-02T09:00:00.000+00:00"}))
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G5.confirmation"])
        item = states.check(result, "G5.confirmation")
        self.assertEqual(item["reason_code"], "expired_reply")
        self.assertIn("已过期", item["evidence"])

    def test_missing_confirmation_blocks_g5(self):
        result = states.evaluate("G5", states.gate_state(decisions=[]))
        self.assertIs(result["passed"], False)
        for check_id in ("G5.confirmation", "G5.scope_items", "G5.spec_version"):
            self.assertIn(check_id, result["blocking"])
            self.assertEqual(states.check(result, check_id)["reason_code"], "no_confirmation")

    def test_blocking_objection_prevents_signoff(self):
        result = states.evaluate("G5", states.gate_state(objections=[states.objection(kind="value")]))
        self.assertIs(result["passed"], False)
        self.assertIn("G5.objections", result["blocking"])
        self.assertEqual(states.check(result, "G5.objections")["reason_code"], "blocking_objection")


if __name__ == "__main__":
    unittest.main()

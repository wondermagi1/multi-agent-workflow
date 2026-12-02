"""TEST-01 讨论完整性（G1）＋ 分歧阻塞。

对应 19 条验收场景的 ①②③④：
  ① 提案未收齐时的隔离       → `ProposalIntegrityTests`
  ② 必需席位缺席             → `AbsentSeatTests`
  ③ 未表态与有条件表态的计数 → `SupportThresholdTests`
  ④ 重大异议仍阻塞时的门禁   → `BlockingObjectionTests`

做法：直接对纯函数 `rules.evaluate("G1", ctx)` 下断言，**不跑整个引擎**
（跑一遍要 79 条事件、20 次模型调用，而判据本来就是纯函数）。
`state` 由 `support.states.gate_state()` 构造 —— 它先给一份"六门全过"的基线，
用例再精确破坏其中一项，所以每条负例都同时证明了"基线能过"与"这一项真的被判据读到"。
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

ROLES = states.REQUIRED_ROLES


class GateInvariantMixin(Asserts):
    """每条门禁用例都要顺带验证契约 §3 的三条结构不变量。"""

    def assert_gate_shape(self, result, gate_id):
        self.assertEqual(result["id"], gate_id)
        self.assertTrue(result["checks"], f"{gate_id} 的 checks 不能为空（空 checks 不是通过）")
        self.assertEqual(result["passed"], all(item["passed"] for item in result["checks"]),
                         f"{gate_id}: passed 必须等于全部 checks 通过")
        self.assertEqual(result["blocking"], [item["id"] for item in result["checks"] if not item["passed"]],
                         f"{gate_id}: blocking 必须等于未通过项 id")
        if result["passed"]:
            self.assertEqual(result["blocking"], [], f"{gate_id}: 通过时不得有阻塞项")
        for item in result["checks"]:
            self.assertIn(item["kind"], ("fact", "ratio", "count", "reference", "permission"),
                          f"{gate_id}.{item['id']} 的 kind 不在契约枚举内")
            self.assertTrue(item["evidence"], f"{gate_id}.{item['id']} 缺 evidence（门禁就无法解释）")
            self.assertRegex(item["evidence"], r"[\d=]",
                             f"{gate_id}.{item['id']} 的 evidence 必须是有人话数字的，现在只有 {item['evidence']!r}")


class SupportThresholdTests(GateInvariantMixin):
    """G1.support：有效赞同比 ≥ 阈值；conditional / absent 都不算 support。"""

    def test_four_support_passes_g1(self):
        result = states.evaluate("G1", states.gate_state())
        self.assert_gate_shape(result, "G1")
        self.assertIs(result["passed"], True)
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["blocking"], [])
        support = states.check(result, "G1.support")
        self.assertIs(support["passed"], True)
        self.assertIn("support=4/4=1.00", support["evidence"])
        self.assertIn("G1.support", [item["id"] for item in result["checks"]])

    def test_three_support_one_conditional_blocks_g1(self):
        """③ 有条件表态不计为赞同：3/4=0.75 < 0.8，G1 必须不通过。"""
        state = states.gate_state(stances=states.stances([
            ("product", "support"), ("technology", "support"),
            ("evidence", "support"), ("challenger", "conditional"),
        ]))
        result = states.evaluate("G1", state)
        self.assert_gate_shape(result, "G1")
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G1.support"])
        support = states.check(result, "G1.support")
        self.assertIs(support["passed"], False)
        self.assertEqual(support["reason_code"], "ratio_below_threshold")
        # evidence 必须让人一眼看出差在哪：3/4、0.75、阈值 0.8、conditional=1。
        self.assertIn("support=3/4=0.75", support["evidence"])
        self.assertIn("conditional=1", support["evidence"])
        self.assertIn("0.8", support["evidence"])
        self.assertEqual(support["detail"]["support"], 3)
        self.assertEqual(support["detail"]["denominator"], 4)
        self.assertEqual(support["detail"]["conditional"], 1)

    def test_conditional_count_is_not_merged_into_support(self):
        """③ 反过来：conditional 也不能被当成"未表态"吞掉，必须单列计数。"""
        state = states.gate_state(stances=states.stances([
            ("product", "support"), ("technology", "conditional"),
            ("evidence", "conditional"), ("challenger", "support"),
        ]))
        support = states.check(states.evaluate("G1", state), "G1.support")
        self.assertEqual(support["detail"]["support"], 2)
        self.assertEqual(support["detail"]["conditional"], 2)
        self.assertEqual(support["detail"]["unknown"], 0, "conditional 是表态，不能算进 unknown")
        self.assertIn("conditional=2", support["evidence"])

    def test_unstated_seat_keeps_denominator(self):
        """③ 未表态（不是缺席）也要留在分母里，并且单独列出。"""
        state = states.gate_state(stances=states.stances([
            ("product", "support"), ("technology", "support"), ("evidence", "support"),
        ]))
        result = states.evaluate("G1", state)
        self.assertIs(result["passed"], False)
        self.assertIn("G1.stances", result["blocking"])
        self.assertIn("G1.support", result["blocking"])
        stance_check = states.check(result, "G1.stances")
        self.assertIn("stances=3/4", stance_check["evidence"])
        self.assertIn("challenger", stance_check["evidence"], "未表态的席位必须点名")
        self.assertEqual(states.check(result, "G1.support")["detail"]["unknown"], 1)

    def test_threshold_is_read_from_rule_config(self):
        """规则表生效：阈值调到 0.7 后同样的 3/4 必须通过（证明不是写死的 0.8）。"""
        state = states.gate_state(stances=states.stances([
            ("product", "support"), ("technology", "support"),
            ("evidence", "support"), ("challenger", "conditional"),
        ]))
        self.assertIs(states.evaluate("G1", state)["passed"], False)
        relaxed = states.evaluate("G1", state, rule_config=states.config(support_threshold=0.7))
        self.assert_gate_shape(relaxed, "G1")
        self.assertIs(relaxed["passed"], True, "阈值降到 0.7 后 3/4 必须通过")
        self.assertIn("0.7", states.check(relaxed, "G1.support")["evidence"])

    def test_round_limit_blocks_g1(self):
        """③ 轮次到上限也必须挡门（第 5 轮仍可讨论，第 6 轮超限）。"""
        rows = states.stances([(role, "support") for role in ROLES], round_=5)
        at_limit = states.evaluate("G1", states.gate_state(round=5, stances=rows, max_rounds=5))
        self.assertIs(at_limit["passed"], True, "round=5 恰好在上限内，应通过")
        over = states.evaluate("G1", states.gate_state(round=6, stances=states.stances(
            [(role, "support") for role in ROLES], round_=6), max_rounds=5))
        self.assertIs(over["passed"], False)
        self.assertIn("G1.rounds", over["blocking"])
        self.assertEqual(states.check(over, "G1.rounds")["reason_code"], "rounds_exceeded")


class AbsentSeatTests(GateInvariantMixin):
    """①② 必需席位缺席：不计为赞同，**分母不缩小**。"""

    def test_absent_required_seat_keeps_denominator(self):
        state = states.gate_state(
            stances=states.stances([("product", "support"), ("technology", "support"), ("evidence", "support")]),
            attempts=[{"id": "T-4", "role": "challenger", "status": "absent", "error": "席位未响应"}],
        )
        result = states.evaluate("G1", state)
        self.assert_gate_shape(result, "G1")
        support = states.check(result, "G1.support")
        self.assertIs(support["passed"], False)
        self.assertEqual(support["detail"]["denominator"], 4, "缺席必须留在分母里：分母仍是 4，不是 3")
        self.assertEqual(support["detail"]["absent"], 1)
        self.assertEqual(support["detail"]["support"], 3)
        self.assertIn("support=3/4", support["evidence"])
        self.assertIn("absent=1", support["evidence"])
        self.assertEqual(result["blocking"], ["G1.support"])

    def test_absent_seat_still_counts_as_spoken_but_not_as_support(self):
        """缺席算"已表态/已核对"，所以 G1.stances 过；但不算赞同，所以 G1.support 不过。"""
        state = states.gate_state(
            stances=states.stances([("product", "support"), ("technology", "support"), ("evidence", "support")]),
            attempts=[{"id": "T-4", "role": "challenger", "status": "absent"}],
        )
        result = states.evaluate("G1", state)
        self.assertIs(states.check(result, "G1.stances")["passed"], True,
                      "缺席席位已被点名核对，不算'未表态'")
        self.assertIn("缺席", states.check(result, "G1.stances")["evidence"])
        # reason_code 只在失败项上出现（通过项不带这个键）。
        self.assertNotIn("reason_code", states.check(result, "G1.stances"))

    def test_absent_seat_with_grace_threshold_still_passes_only_on_ratio(self):
        """缺席的判定只影响赞同率，不影响"四份提案是否齐"：提案齐 → G1.proposals 仍为真。"""
        state = states.gate_state(
            stances=states.stances([("product", "support"), ("technology", "support"),
                                    ("evidence", "support"), ("challenger", "support")]),
            attempts=[{"id": "T-4", "role": "challenger", "status": "absent"}],
        )
        result = states.evaluate("G1", state)
        self.assertIs(states.check(result, "G1.proposals")["passed"], True)
        self.assertIs(result["passed"], True,
                      "四席都表态（一席缺席但其余四席 support）」应通过；若此处红，说明分母被误算")
        self.assertEqual(states.check(result, "G1.support")["detail"]["denominator"], 4)

    def test_unregistered_seats_gives_no_denominator_instead_of_zero(self):
        """未知值不许填 0：席位表缺失时不能算成 0/0=0%，必须判"无法核对"。"""
        result = states.evaluate("G1", states.gate_state(seats=[]))
        self.assertIs(result["passed"], False)
        support = states.check(result, "G1.support")
        self.assertEqual(support["reason_code"], "seats_unregistered")
        self.assertIn("未登记", support["evidence"])
        self.assert_is_unknown(support["detail"] if "detail" in support else None)
        self.assertIs(states.check(result, "G1.proposals")["passed"], False)

    def assert_is_unknown(self, detail):
        """`detail` 为 None 或没有 support 键都算"没有分母"，反正不能是 0。"""
        if detail is None:
            return
        if "support" in detail:
            self.assert_unknown_not_zero(detail["support"], "G1.support 的 support 计数")


class BlockingObjectionTests(GateInvariantMixin):
    """④ 重大异议仍阻塞时的门禁：blocking=True + status=open 一律挡门。"""

    def test_open_blocking_objection_blocks_g1(self):
        state = states.gate_state(objections=[states.objection(kind="fact")])
        result = states.evaluate("G1", state)
        self.assert_gate_shape(result, "G1")
        self.assertIs(result["passed"], False)
        self.assertEqual(result["blocking"], ["G1.objections"])
        item = states.check(result, "G1.objections")
        self.assertEqual(item["reason_code"], "blocking_objection")
        self.assertIn("open_blocking=1", item["evidence"])
        self.assertIn("O-1", item["evidence"], "evidence 必须点出是哪条异议")

    def test_resolving_the_objection_unblocks_g1(self):
        state = states.gate_state(objections=[states.objection(status="resolved")])
        result = states.evaluate("G1", state)
        self.assertIs(result["passed"], True)
        self.assertEqual(result["blocking"], [])

    def test_non_blocking_objection_does_not_block_gate(self):
        state = states.gate_state(objections=[states.objection(blocking=False)])
        result = states.evaluate("G1", state)
        self.assertIs(states.check(result, "G1.objections")["passed"], True)
        self.assertIs(result["passed"], True)
        self.assertEqual(states.check(result, "G1.objections")["detail"]["open_blocking"], 0)

    def test_value_objection_needs_human_and_blocks(self):
        """value 类异议走 HITL-2：在裁决落笔之前它一直是 open+blocking，门禁不许放行。"""
        state = states.gate_state(objections=[states.objection(kind="value", summary="先做核心还是先扩范围？")])
        result = states.evaluate("G1", state)
        self.assertIs(result["passed"], False)
        self.assertIn("G1.objections", result["blocking"])
        from workflow import rules

        route = rules.route(state["objections"][0])
        self.assertEqual(route["path"], "human", "value 类必须走人工裁决")
        self.assertTrue(route["requires_reason"], "人工裁决必须写理由")
        self.assertTrue(route["blocks_gate"])

    def test_proposals_not_released_blocks_g1(self):
        """① 提案未公开时门禁不得放行（公开与否是 G1.proposals 的一项真判据）。"""
        result = states.evaluate("G1", states.gate_state(proposal_release=False))
        self.assertIs(result["passed"], False)
        self.assertIn("G1.proposals", result["blocking"])
        self.assertIn("release=false", states.check(result, "G1.proposals")["evidence"])

    def test_incomplete_proposals_block_g1_with_count(self):
        """① 提案未收齐：3/4 必须显示出来，而不是笼统的"未通过"。"""
        result = states.evaluate("G1", states.gate_state(proposals=[{"id": "P-1"}, {"id": "P-2"}, {"id": "P-3"}]))
        self.assertIs(result["passed"], False)
        item = states.check(result, "G1.proposals")
        self.assertIn("proposals=3/4", item["evidence"])
        self.assertEqual(item["detail"]["required"], 4)

    def test_too_few_candidates_blocks_g1(self):
        result = states.evaluate("G1", states.gate_state(candidates=[{"id": "C-1"}]))
        self.assertIs(result["passed"], False)
        self.assertIn("G1.candidates", result["blocking"])
        self.assertIn("candidates=1 >= 2", states.check(result, "G1.candidates")["evidence"])


class GateRobustnessTests(unittest.TestCase):
    """门禁求值绝不能抛异常（脏数据、空 ctx、未知门禁都要给结论）。"""

    def test_unknown_gate_and_missing_state_do_not_raise(self):
        from workflow import rules

        self.assertEqual(rules.evaluate("G1", {})["verdict"], "not_applicable")
        self.assertEqual(rules.evaluate("G1", None)["verdict"], "not_applicable")
        unknown = rules.evaluate("GX", {"state": {"version": 9}})
        self.assertEqual(unknown["verdict"], "not_applicable")
        self.assertIs(unknown["passed"], False)

    def test_dirty_state_yields_internal_check_not_crash(self):
        from workflow import rules

        result = rules.evaluate("G1", {"state": {"version": 9, "seats": "不是列表", "stances": {"坏": "结构"}}})
        self.assertFalse(result["passed"])
        self.assertTrue(result["checks"])
        self.assertTrue(all(item["evidence"] for item in result["checks"]))

    def test_rule_version_is_reported(self):
        from workflow import rules

        result = states.evaluate("G1", states.gate_state())
        self.assertEqual(result["rule_version"], rules.RULE_VERSION)


if __name__ == "__main__":
    unittest.main()

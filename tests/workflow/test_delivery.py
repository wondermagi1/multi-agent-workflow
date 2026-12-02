"""TEST-04 交付质量（⑮–⑲）。

  ⑮ 编码返工            → `ReworkTests`
  ⑯ 测试失败            → `TestFailureTests`
  ⑰ 评审阻塞            → `ReviewBlockTests`
  ⑱ 提交与报告版本不一致 → `CommitConsistencyTests`
  ⑲ 签收后才允许交付    → `SignoffBeforeDeliveryTests`

缺口（`expectedFailure`，归 ORCH / 见 `docs/INTEGRATION-NOTES.md`）：
- `[REQ-TO-ORCH] Issue 9`  O5 提交标识：`state["commits"]` / `commits[]` **完全不存在**，
  `implementation_test` / `implementation_review` 工件里也没有 `commit_id`，所以
  "DEV-T 与 DEV-R 引用同一个 commit" 这件事无从检查（恒等于"没有不一致"）。
  事件 `delivery.committed / delivery.tested / delivery.reviewed` 也因此从未发出。
- `[REQ-TO-ORCH] Issue 10` 交付门禁：`_testing`/`_review` 恒通过（`_review` 不比 `test_id`
  指向是否有效、也不比 commit），所以"测试失败 → 阻塞""评审阻塞"都挡不住 DEV-A。
"""

from __future__ import annotations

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
    reach_signoff,
    run_until,
)
from workflow.engine import WorkflowError  # noqa: E402
from workflow.provider import _demo_data  # noqa: E402

KINDS = ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")


def scripted_all(overrides=None):
    script = {("*", kind): (lambda role, payload: _demo_data(role, payload)) for kind in KINDS}
    script.update(overrides or {})
    return script


def at_delivery(engine):
    """推进到 DEV-A 交付确认点（**停在等待态**，不会被推进器顺手确认掉）。"""
    run = advance_all(engine, make_run(engine), stop_at="DEV-A")
    if (run["node"], run["status"]) != ("DEV-A", "waiting_human"):
        raise AssertionError(f"没能走到 DEV-A；当前 {run['node']}/{run['status']} err={run.get('error')!r}")
    return run


def artifact_of(run, kind):
    return next(item for item in run["artifacts"] if item["kind"] == kind)


class SignoffBeforeDeliveryTests(Asserts):
    """⑲ 签收后才允许交付。"""

    def test_no_baseline_exists_before_signoff(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        self.assertEqual(run["stage"], "S5")
        kinds = [item["kind"] for item in run["artifacts"]]
        self.assertNotIn("baseline", kinds, "签收之前不得存在需求基线")
        self.assertNotIn("implementation", kinds, "签收之前不得进入模拟实现")
        self.assertEqual(run["waiting"]["id"], "HITL-3")

    def test_signoff_creates_the_baseline_and_enters_dev(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        after = engine.command(run["id"], "approve", run["version"], note="确认这一版需求基线")
        self.assertEqual(after["stage"], "DEV", "签收后必须进入 DEV")
        self.assertEqual(after["node"], "DEV-C")
        baseline = artifact_of(after, "baseline")
        self.assertTrue(baseline["content"]["requirements"], "基线必须带需求条目")
        self.assertTrue(baseline["content"]["confirmation"]["note"], "签收必须留下理由")
        self.assertEqual(baseline["content"]["confirmation"]["scope"], "all")

    def test_delivery_only_completes_after_the_final_human_confirmation(self):
        """DEV-A 之前运行不得是终态；DEV-A 确认之后才 completed。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        self.assertNotIn(run["status"], ("completed", "cancelled"))
        self.assertEqual(run["waiting"]["id"], "DELIVERY")
        self.assertIn("approve", run["allowed_actions"])
        self.assertNotIn("advance", run["allowed_actions"], "交付确认只能由人工 approve")

        done = engine.command(run["id"], "approve", run["version"], note="原型交付已核对")
        self.assertEqual(done["status"], "completed")
        self.assert_terminal_empty(done)
        acceptance = artifact_of(done, "delivery_acceptance")
        self.assertEqual(acceptance["content"]["confirmation"]["note"], "原型交付已核对")

    def test_returning_the_spec_goes_back_to_s4_not_forward(self):
        """⑲ 的负向：签收被退回时必须往回走（N14），不能偷偷放行。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        returned = engine.command(run["id"], "return", run["version"], note="验收条件写得太虚，重写")
        self.assertEqual((returned["stage"], returned["node"]), ("S4", "N14"))
        self.assertEqual(returned["status"], "ready")
        self.assertNotIn("baseline", [item["kind"] for item in returned["artifacts"]],
                         "退回之后不得留下基线")


class ReworkTests(Asserts):
    """⑮ 编码返工：评价不通过 → 退回方案 → 重新走一遍，版本继续增长而不回退。"""

    def test_rework_after_blocked_review_returns_to_plan_and_keeps_versions(self):
        negative = (lambda _role, payload: {
            "passed": False, "reason": "方案不可行，需要重写",
            "scores": [{"dimension": dimension, "score": 2} for dimension in payload["dimensions"]],
            "constraint_violations": ["违反硬约束：无离线能力"],
        })
        engine = make_engine(self, ScriptedProvider(scripted_all({("technology", "evaluation"): negative})))
        run = run_until(engine, make_run(engine), status="blocked", max_steps=40)
        self.assertEqual((run["node"], run["status"]), ("N13", "blocked"))
        g3 = [gate for gate in run["gates"] if gate["id"] == "G3"][-1]
        self.assertIs(g3["passed"], False)
        self.assertIn("G3.verdicts", g3["blocking"])
        self.assertIn("return", run["allowed_actions"])

        version_before = run["version"]
        reworked = engine.command(run["id"], "return", run["version"], note="按评价意见返工方案")
        self.assertEqual((reworked["stage"], reworked["node"]), ("S2", "N12"))
        self.assertEqual(reworked["status"], "ready")
        self.assertGreater(reworked["version"], version_before, "返工不能把版本倒回去")
        self.assertIn("human.returned", [event["type"] for event in reworked["events"]])

    def test_rework_then_advance_can_finish_the_run(self):
        """返工之后整条流程仍应能走完（返工不是死路）。"""
        provider = ScriptedProvider(scripted_all())
        engine = make_engine(self, provider)
        run = advance_all(engine, make_run(engine))
        self.assertEqual(run["status"], "completed")

    def test_plan_version_changes_after_rework(self):
        """⑮ 返工会产出**新的** plan 工件版本（旧版本留着可回查）。"""
        negative = (lambda _role, payload: {
            "passed": False, "reason": "不可行",
            "scores": [{"dimension": dimension, "score": 2} for dimension in payload["dimensions"]],
            "constraint_violations": ["违反硬约束"],
        })
        engine = make_engine(self, ScriptedProvider(scripted_all({("technology", "evaluation"): negative})))
        run = run_until(engine, make_run(engine), status="blocked", max_steps=40)
        reworked = engine.command(run["id"], "return", run["version"], note="返工")
        finished = advance_all(engine, reworked)
        plans = [item for item in finished["artifacts"] if item["kind"] == "plan"]
        self.assertGreaterEqual(len(plans), 2, "返工后应留下新旧两份方案工件")
        self.assertNotEqual(plans[0]["version"], plans[-1]["version"])


class TestFailureTests(Asserts):
    """⑯ 测试失败。"""

    def test_testing_records_per_requirement_checks(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        checks = artifact_of(run, "implementation_test")["content"]["checks"]
        baseline_requirements = [row["id"] for row in artifact_of(run, "baseline")["content"]["requirements"]]
        self.assertEqual([row["requirement_id"] for row in checks], baseline_requirements,
                         "测试必须逐条覆盖基线里的每一条需求")
        self.assertTrue(all("passed" in row for row in checks))

    def test_missing_acceptance_makes_the_check_fail(self):
        """⑯ 治 `bool(item["acceptance"])` 恒真：验收条件为空时那条检查必须 `passed is False`。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = advance_all(engine, make_run(engine))
        self.assertEqual(run["status"], "completed")

        # 造一份"第一条需求没有验收条件"的基线，然后重跑 DEV-T。
        engine2 = make_engine(self, ScriptedProvider(scripted_all()))
        state_run = reach_signoff(engine2, make_run(engine2))
        state = engine2.store.get(state_run["id"])
        spec = next(item for item in state["artifacts"]
                    if item["kind"] == "specification")
        spec["content"]["requirements"][0]["acceptance"] = ""
        engine2.store.append(state, "node.started", "夹具：清空第一条需求的验收条件")
        resumed = engine2.get_run(state_run["id"])
        signed = engine2.command(resumed["id"], "approve", resumed["version"], note="签收")
        delivered = advance_all(engine2, signed, stop_at="DEV-A")
        # O5/Issue 10 实现后：验收条件为空 → 测试未通过 → 停在 DEV-R/blocked，不进交付确认。
        self.assertEqual(delivered["node"], "DEV-R")
        self.assertEqual(delivered["status"], "blocked")
        self.assertNotIn("approve", delivered["allowed_actions"])
        checks = artifact_of(delivered, "implementation_test")["content"]["checks"]
        self.assertIs(checks[0]["passed"], False, "验收条件为空的那条需求必须判为未通过")

    def test_failed_test_blocks_delivery(self):
        """缺口 `[REQ-TO-ORCH] Issue 10`：测试有未通过项时 DEV-R/DEV-A 必须阻塞。

        实际：`_testing` 如实记下 `passed: False`，但 `_review` 不看它、`_move` 照样走到
        DEV-A 等待人工确认，`allowed_actions` 里还有 `approve` —— 一条没通过验收的需求
        仍然可以被确认交付。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        state = engine.store.get(run["id"])
        spec = next(item for item in state["artifacts"] if item["kind"] == "specification")
        spec["content"]["requirements"][0]["acceptance"] = ""
        engine.store.append(state, "node.started", "夹具：清空第一条需求的验收条件")
        resumed = engine.get_run(run["id"])
        signed = engine.command(resumed["id"], "approve", resumed["version"], note="签收")
        delivered = advance_all(engine, signed, stop_at="DEV-A")
        self.assertEqual(delivered["status"], "blocked")
        self.assertNotIn("approve", delivered["allowed_actions"])


class ReviewBlockTests(Asserts):
    """⑰ 评审阻塞。"""

    def test_review_artifact_points_at_its_test_artifact(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        review = artifact_of(run, "implementation_review")
        test = artifact_of(run, "implementation_test")
        self.assertEqual(review["content"]["test_id"], test["id"],
                         "评审必须指向真实存在的测试工件")
        self.assertEqual(review["content"]["baseline_id"], artifact_of(run, "baseline")["id"])

    def test_evaluation_verdicts_are_per_seat_not_averaged(self):
        """一席否决必须挡住 G3（原 `[REQ-TO-RULE] Issue 11`，已修复）。

        `workflow/rules.py::_gate_g3` 的 `G3.verdicts` 只检查两件事：
        `verdict` 与 `passed` 自洽、没有 `constraint_violations`。
        一个席位只说"不可接受"（`passed=False, verdict=False`，不列违反项）时，
        三项检查全过 → `G3.passed=True`，运行一路走到 DEV-A 并 completed。

        repro：让 technology 席返回
        `{"passed": false, "verdict": false, "constraint_violations": [], "scores": 全 5}` →
        `evaluation.passed == False`（engine 自己算的）但 `G3.passed == True`。

        期望（契约 §3 G3「各自 verdict 与 passed 自洽」的另一半）：
        `G3.verdicts` 必须同时要求**每席 verdict 为真**，或者新增 `G3.vetoes` 检查项；
        否则 `evaluation.passed=False` 与 `G3.passed=True` 这两句话互相打脸。
        带 `constraint_violations` 的否决是能挡住的（见下一条用例）。
        """
        negative = (lambda _role, payload: {
            "passed": False, "verdict": False, "reason": "技术风险不可接受",
            "scores": [{"dimension": dimension, "score": 5} for dimension in payload["dimensions"]],
            "constraint_violations": [],
        })
        engine = make_engine(self, ScriptedProvider(scripted_all({("technology", "evaluation"): negative})))
        run = run_until(engine, make_run(engine), status="blocked", max_steps=40)
        evaluation = artifact_of(run, "evaluation")
        self.assertIs(evaluation["content"]["passed"], False)
        verdicts = {review["role"]: review["passed"] for review in evaluation["content"]["reviews"]}
        self.assertEqual(verdicts["technology"], False)
        self.assertEqual(verdicts["product"], True)
        g3 = [gate for gate in run["gates"] if gate["id"] == "G3"][-1]
        self.assertIs(g3["passed"], False, "一席否决而 evaluation.passed=False，G3 不该说通过")
        self.assertIn("G3.verdicts", g3["blocking"])

    def test_constraint_violation_blocks_regardless_of_scores(self):
        """⑰ 硬约束违反必须挡门，哪怕三门都给了满分。"""
        strict = (lambda _role, payload: {
            "passed": True, "reason": "分数很高但违反了离线约束",
            "scores": [{"dimension": dimension, "score": 5} for dimension in payload["dimensions"]],
            "constraint_violations": ["违反硬约束：必须支持完全离线"],
        })
        engine = make_engine(self, ScriptedProvider(scripted_all({("*", "evaluation"): strict})))
        run = run_until(engine, make_run(engine), status="blocked", max_steps=40)
        self.assertEqual(run["node"], "N13")
        g3 = [gate for gate in run["gates"] if gate["id"] == "G3"][-1]
        self.assertIs(g3["passed"], False)
        self.assertIn("G3.verdicts", g3["blocking"])
        self.assertIn("constraint_violated",
                      next(item for item in g3["checks"] if item["id"] == "G3.verdicts")["reason_code"])

    def test_review_blocks_delivery_when_implementation_does_not_cover_requirements(self):
        """缺口 `[REQ-TO-ORCH] Issue 10`：评审要素要真检查交付覆盖。

        ORCH.md 要求 `_review` 检查三件：`test_id` 指向存在的工件、`commit_id` 与 test 相同、
        实现任务覆盖 `baseline.requirements` 全部条目。现在只有第一件勉强成立。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        state = engine.store.get(run["id"])
        signed = engine.command(run["id"], "approve", run["version"], note="签收")
        # 签收之后才把需求加进基线：这才是"实现没覆盖全部需求"的真实场景
        # （签收前加会被正常派发成实现任务，测不出问题）。
        signed_state = engine.store.get(run["id"])
        baseline = next(item for item in signed_state["artifacts"] if item["kind"] == "baseline")
        baseline["content"]["requirements"].append(
            {"id": "REQ-99", "title": "从未被实现的需求", "acceptance": "可验收", "source_id": "C-1"})
        engine.store.append(signed_state, "node.started", "夹具：签收后新增一条不会被实现的需求")
        resumed = engine.get_run(run["id"])
        delivered = advance_all(engine, resumed, stop_at="DEV-A")
        self.assertEqual(delivered["status"], "blocked",
                         "实现没有覆盖全部需求时，评审必须阻塞交付")


class CommitConsistencyTests(Asserts):
    """⑱ 提交与报告版本不一致（O5）。"""

    def test_implementation_records_commits_with_identifiers(self):
        """缺口 `[REQ-TO-ORCH] Issue 9`（O5 提交标识）。

        契约 §5 O5：DEV-C 产出 `state["commits"] = [{id, base, files, summary}]`，
        DEV-T / DEV-R 必须引用同一个 `commit_id`。
        实际：`state` 里没有 `commits` 键，`implementation` 工件只有
        `{baseline_id, tasks, simulated}` —— 连可比对的对象都不存在。
        """
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        self.assertIn("commits", run, "契约 §5 O5 要求 state.commits")
        commits = run["commits"]
        self.assertEqual(len(commits), 1)
        self.assertEqual({"id", "base", "files", "summary"}, set(commits[0]))
        implementation = artifact_of(run, "implementation")
        self.assertIn("commits", implementation["content"])

    def test_test_and_review_reference_the_same_commit(self):
        """缺口同上（Issue 9）：DEV-T / DEV-R 必须引用同一个 `commit_id`。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        test = artifact_of(run, "implementation_test")
        review = artifact_of(run, "implementation_review")
        self.assertIn("commit_id", test["content"])
        self.assertIn("commit_id", review["content"])
        self.assertEqual(test["content"]["commit_id"], review["content"]["commit_id"])

    def test_commit_mismatch_blocks_the_delivery(self):
        """缺口同上（Issue 9）：DEV-T 与 DEV-R 的 commit 不同 → blocked（reason=commit_mismatch）。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        signed = engine.command(run["id"], "approve", run["version"], note="签收")
        # 走到 DEV-R（此时 DEV-T 已执行完，测试工件已产出），再改掉它的 commit。
        progressed = run_until(engine, signed, node="DEV-R", max_steps=10)
        state = engine.store.get(progressed["id"])
        test = next(item for item in state["artifacts"] if item["kind"] == "implementation_test")
        test["content"]["commit_id"] = "CMT-2"
        engine.store.append(state, "node.started", "夹具：把测试报告挂到另一个提交上")
        resumed = engine.get_run(progressed["id"])
        delivered = advance_all(engine, resumed, stop_at="DEV-A")
        self.assertEqual(delivered["status"], "blocked")

    def test_delivery_events_are_emitted(self):
        """缺口同上（Issue 9）：`delivery.committed / tested / reviewed` 三个事件从未发出。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        types = {event["type"] for event in run["events"]}
        for required in ("delivery.committed", "delivery.tested", "delivery.reviewed"):
            self.assertIn(required, types)

    def test_baseline_and_implementation_point_at_the_same_baseline(self):
        """⑱ 现有能测的一半：实现/测试/评审三件都指向同一个 baseline 工件。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = at_delivery(engine)
        baseline = artifact_of(run, "baseline")
        self.assertEqual(artifact_of(run, "implementation")["content"]["baseline_id"], baseline["id"])
        self.assertEqual(artifact_of(run, "implementation_review")["content"]["baseline_id"], baseline["id"])

    def test_no_delivery_artifacts_on_a_run_that_never_signed_off(self):
        """⑱ 负向：没签收的运行不许出现交付产物。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        kinds = {item["kind"] for item in run["artifacts"]}
        for forbidden in ("baseline", "implementation", "implementation_test",
                          "implementation_review", "delivery_acceptance"):
            self.assertNotIn(forbidden, kinds, f"未签收就出现了 {forbidden}")


if __name__ == "__main__":
    unittest.main()

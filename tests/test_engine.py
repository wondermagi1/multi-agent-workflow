import tempfile
import unittest
from pathlib import Path

from workflow.engine import WorkflowEngine, WorkflowError
from workflow.provider import DemoProvider
from workflow.store import RunStore


class WorkflowScenarioTests(unittest.TestCase):
    def test_guided_run_selects_ai_option_with_three_supporters(self):
        class DiscussingProvider(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                response = super().generate(role, instruction, payload, tier)
                if role == "challenger" and payload["kind"] == "critique":
                    response["data"] = {"stance": "oppose", "rationale": "扩展能力需要验证", "objections": []}
                return response

        with tempfile.TemporaryDirectory() as folder:
            engine = WorkflowEngine(RunStore(Path(folder) / "run.sqlite3"), DiscussingProvider())
            run = engine.create_run("班级活动安排", "", input_mode="assisted")
            run = engine.command(run["id"], "run_guided", run["version"])
            self.assertEqual((run["node"], run["waiting"]["id"]), ("N11", "CHOICE"))
            gate = run["gates"][-1]
            self.assertTrue(gate["passed"])
            self.assertEqual((gate["support_count"], gate["seat_count"]), (3, 4))
            self.assertTrue(any(item["stance"] == "oppose" for item in run["stances"]))

            legacy = engine.store.get(run["id"])
            legacy.update(status="blocked", waiting=None)
            legacy["gates"][-1].update(passed=False, threshold=0.8)
            engine.store.append(legacy, "gate.checked", "旧规则下等待收敛")
            run = engine.get_run(run["id"])
            run = engine.command(run["id"], "advance", run["version"])
            self.assertEqual(run["waiting"]["id"], "CHOICE")

            option = run["candidates"][1]
            run = engine.command(run["id"], "select_candidate", run["version"], candidate_id=option["id"])
            run = engine.command(run["id"], "run_guided", run["version"])
            self.assertEqual(run["node"], "N15")
            plan = next(item["content"] for item in run["artifacts"] if item["kind"] == "plan")
            self.assertEqual(plan["selected_candidate_id"], option["id"])
            self.assertIn("扩展能力需要验证", plan["conditions"])

            run = engine.command(run["id"], "run_auto", run["version"])
            self.assertEqual(run["status"], "completed")
            baseline = next(item["content"] for item in run["artifacts"] if item["kind"] == "baseline")
            self.assertEqual(baseline["confirmation"]["actor"], "AI 自动推进")
            self.assertIn("扩展能力需要验证", baseline["conditions"])

    def test_challenger_format_errors_retry_then_degrade_without_fabricated_vote(self):
        class MalformedChallenger(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                response = super().generate(role, instruction, payload, tier)
                if role == "challenger" and payload["kind"] == "critique":
                    response["data"]["objections"] = [{"type": "fact", "claim_id": "UNKNOWN", "blocking": True}]
                return response

        with tempfile.TemporaryDirectory() as folder:
            engine = WorkflowEngine(RunStore(Path(folder) / "run.sqlite3"), MalformedChallenger())
            run = engine.create_run("测试质疑降级", "一个提供活动通知的简单流程")
            run = engine.command(run["id"], "run_auto", run["version"], command_id="auto-1")
            self.assertEqual(run["status"], "completed")
            self.assertEqual(len(run["stances"]), 3)
            failures = [item for item in run["attempts"] if item["role"] == "challenger" and item["node"] == "N06"]
            self.assertEqual([item["tier"] for item in failures], ["strong", "balanced"])
            self.assertTrue(all(item["status"] == "failed" for item in failures))
            self.assertTrue(any(event["type"] == "agent.degraded" for event in run["events"]))

    def test_ideas_converge_to_a_signed_and_replayable_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "workflow.sqlite3"
            engine = WorkflowEngine(RunStore(database), DemoProvider())
            run = engine.create_run("流程验收", "设计符合既定目标和约束的软件工作流")
            seen_human_nodes = []
            for _ in range(30):
                if run["status"] == "completed":
                    break
                if run["status"] == "waiting_human":
                    seen_human_nodes.append(run["node"])
                    action = "approve"
                    if run["node"] == "N15":
                        self.assertNotIn("advance", run["allowed_actions"])
                        self.assertFalse(any(item["kind"] == "baseline" for item in run["artifacts"]))
                        with self.assertRaisesRegex(WorkflowError, "版本已变化"):
                            engine.command(run["id"], action, run["version"] - 1)
                else:
                    action = "advance"
                self.assertIn(action, run["allowed_actions"], run)
                run = engine.command(run["id"], action, run["version"], note="按当前范围推进并记录决定")

            self.assertEqual(run["status"], "completed")
            self.assertEqual(seen_human_nodes, ["N02", "N09", "N15", "DEV-A"])
            self.assertEqual({gate["id"] for gate in run["gates"] if gate["passed"]}, {f"G{i}" for i in range(6)})
            evaluation = next(item["content"] for item in run["artifacts"] if item["kind"] == "evaluation")
            self.assertEqual(len(evaluation["reviews"]), 3)
            baseline = next(item["content"] for item in run["artifacts"] if item["kind"] == "baseline")
            self.assertTrue(baseline["requirements"])
            self.assertTrue(baseline["confirmation"]["note"])

            release = next(event["seq"] for event in run["events"] if event["type"] == "proposals.released")
            restored = WorkflowEngine(RunStore(database), DemoProvider())
            before_release = restored.get_run(run["id"], at=release - 1)
            self.assertEqual(before_release["proposals"], [])
            self.assertEqual(before_release["allowed_actions"], [])
            self.assertEqual(len(restored.get_run(run["id"], at=release)["proposals"]), 4)


if __name__ == "__main__":
    unittest.main()

import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path

from workflow.engine import WorkflowEngine, WorkflowError
from workflow.provider import DemoProvider, ProviderError
from workflow.store import RunStore, ServiceAlreadyRunning, service_lease


def stop_worker_after_three_replies(database, run_id, version):
    class InterruptedStore(RunStore):
        def append(self, state, event_type, *args, **kwargs):
            event = super().append(state, event_type, *args, **kwargs)
            if state["node"] == "N04" and event_type == "agent.completed" and len(state["_seat_checkpoints"]) == 3:
                os._exit(23)
            return event

    with service_lease(database):
        engine = WorkflowEngine(InterruptedStore(database), DemoProvider())
        engine.command(run_id, "run_guided", version)


class ContinuityAndDeliveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "run.sqlite3"
        self.engine = WorkflowEngine(RunStore(self.database), DemoProvider())
        self.run = self.engine.create_run("核验", "记录事项并支持导出", input_mode="assisted")

    def act(self, action):
        self.run = self.engine.command(self.run["id"], action, self.run["version"])

    def test_process_restart_reuses_three_sealed_replies_and_keeps_guided_stop(self):
        child = multiprocessing.get_context("spawn").Process(
            target=stop_worker_after_three_replies, args=(self.database, self.run["id"], self.run["version"]))
        child.start()
        try:
            child.join(30)
            self.assertEqual(child.exitcode, 23)
        finally:
            if child.is_alive():
                child.terminate()
                child.join()
        with service_lease(self.database):
            self.engine = WorkflowEngine(RunStore(self.database), DemoProvider())
            self.run = self.engine.get_run(self.run["id"])
        self.assertEqual((self.run["node"], self.run["status"], self.run["resume_mode"]), ("N04", "failed", "guided"))
        self.assertIn("resume_automation", self.run["allowed_actions"])
        self.assertEqual(self.run["proposals"], [])
        self.assertNotIn("_seat_checkpoints", self.run)
        before = len(self.run["attempts"])
        self.act("resume_automation")
        self.assertEqual((self.run["node"], self.run["waiting"]["id"]), ("N11", "CHOICE"))
        self.assertEqual(len([a for a in self.run["attempts"][before:] if a["node"] == "N04"]), 1)
        self.assertEqual(sum(e["type"] == "agent.reused" for e in self.run["events"]), 3)
        self.assertEqual(len(self.run["proposals"]), 4)
        self.assertNotIn("_seat_checkpoints", self.engine.store.get(self.run["id"]))

    def test_duplicate_service_cannot_recover_an_active_database(self):
        with service_lease(self.database):
            with self.assertRaises(ServiceAlreadyRunning), service_lease(self.database):
                self.fail("two services acquired the same database")
            self.act("advance")
        with service_lease(self.database):
            self.assertEqual(self.engine.get_run(self.run["id"])["node"], "N02")

    def test_provider_failure_can_resume_automatically_to_delivery(self):
        class OfflineSeat(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                if payload["kind"] == "evaluation" and role == "technology":
                    raise ProviderError("测试用连接中断")
                return super().generate(role, instruction, payload, tier)

        self.engine.provider = OfflineSeat()
        self.act("run_auto")
        self.assertEqual(self.run["status"], "failed")
        self.engine.provider = DemoProvider()
        self.act("resume_automation")
        self.assertEqual(self.run["status"], "completed")
        self.assertEqual(self.run["feasibility"]["verdict"], "unverified")
        self.assertEqual(sum(e["type"] == "agent.reused" for e in self.run["events"]), 2)
        self.assertTrue(all(c["passed"] for c in self.run["feasibility"]["checks"]))
        self.assertTrue(all(f["status"] == "uncertain" for f in self.run["feasibility"]["findings"]))

    def test_uncovered_request_triggers_one_automatic_repair_then_stops_without_signoff(self):
        class MissingExport(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                result = super().generate(role, instruction, payload, tier)
                if payload["kind"] == "alignment":
                    result["data"]["findings"][0].update(status="gap", reason="缺少导出判据。")
                return result

        self.engine.provider = MissingExport()
        self.act("run_auto")
        self.assertEqual((self.run["node"], self.run["status"]), ("DEV-A", "blocked"))
        self.assertEqual(self.run["feasibility"]["repair_node"], "N14")
        self.assertNotIn("run_auto", self.run["allowed_actions"])
        self.assertNotIn("delivery_acceptance", [a["kind"] for a in self.run["artifacts"]])
        self.assertEqual(sum(a["kind"] == "specification" for a in self.run["artifacts"]), 2)
        self.assertIn("缺少导出判据。", self.run["feasibility"]["feedback"])
        with self.assertRaises(WorkflowError):
            self.act("approve")
        self.engine.provider = DemoProvider()
        self.act("return")
        self.assertEqual(self.run["node"], "N14")
        self.act("run_auto")
        self.assertEqual(self.run["status"], "completed")
        self.assertEqual(sum(a["kind"] == "plan" for a in self.run["artifacts"]), 1)

    def test_invalid_reference_is_retried_and_supported_design_lists_remaining_risks(self):
        class GradedProvider(DemoProvider):
            fit_calls = 0

            def generate(self, role, instruction, payload, tier):
                result = super().generate(role, instruction, payload, tier)
                if payload["kind"] == "alignment":
                    self.fit_calls += 1
                    ref = "unknown" if self.fit_calls == 1 else payload["requirements"][0]["id"]
                    for finding in result["data"]["findings"]:
                        finding.update(status="covered", requirement_ids=[ref], reason="已对应到测试用验收判据")
                return result

        self.engine.provider = GradedProvider()
        self.act("run_auto")
        report = self.run["feasibility"]
        self.assertEqual(self.engine.provider.fit_calls, 2)
        self.assertEqual((self.run["status"], report["verdict"]), ("completed", "conditional"))
        self.assertTrue(report["pending"])
        self.assertTrue(report["simulated_execution"])

    def test_mismatched_coverage_blocks_even_after_review_and_can_be_rebuilt(self):
        while self.run["node"] != "DEV-A":
            actions = self.run["allowed_actions"]
            self.act("delegate" if "delegate" in actions else "advance")
        state = self.engine.store.get(self.run["id"])
        tests = self.engine._latest(state, "implementation_test")
        tests["content"]["checks"].pop()
        self.engine.store.append(state, "test.fixture", "模拟验收记录缺失")
        self.run = self.engine.get_run(self.run["id"])
        self.act("approve")
        self.assertEqual(self.run["feasibility"]["repair_node"], "DEV-C")
        self.assertFalse(any(d["node"] == "DEV-A" for d in self.run["decisions"]))
        self.act("run_auto")
        self.assertEqual(self.run["status"], "completed")
        self.assertTrue(all(c["passed"] for c in self.run["feasibility"]["coverage"]))

    def test_legacy_archive_is_read_only_and_cannot_claim_goal_review(self):
        self.act("run_auto")
        state = self.engine.store.get(self.run["id"])
        state["artifacts"] = [a for a in state["artifacts"] if a["kind"] not in ("alignment", "feasibility")]
        self.engine.store.append(state, "test.fixture", "模拟旧版归档")
        run = self.engine.get_run(self.run["id"])
        self.assertEqual(run["version"], state["version"])
        self.assertEqual(run["allowed_actions"], [])
        self.assertEqual(run["feasibility"]["repair_node"], "DEV-R")
        self.assertEqual(run["feasibility"]["findings"], [])

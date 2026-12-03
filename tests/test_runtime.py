from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from workflow.engine import WorkflowEngine, WorkflowError
from workflow.provider import DemoProvider
from workflow.store import RunStore


class AutomationRuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = RunStore(Path(folder.name) / "automation.sqlite3")
        self.engine = WorkflowEngine(self.store, DemoProvider())
        self.new = self.engine.create_run("运转测试", "汇总软件功能与交付要求。", input_mode="assisted")
        self.run_id = self.new["id"]

    def test_pause_during_a_model_call_preserves_the_completed_node_and_guided_mode(self):
        entered = Event()
        release = Event()

        class SlowBrief(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                if payload["kind"] == "brief":
                    entered.set()
                    if not release.wait(10):
                        raise TimeoutError("test failed to release brief")
                return super().generate(role, instruction, payload, tier)

        self.engine.provider = SlowBrief()
        admitted, fresh = self.engine.start_automation(self.run_id, "run_guided", self.new["version"], "auto-1")
        self.assertTrue(fresh)
        epoch = admitted["automation_started_version"]
        self.assertEqual(admitted["version"], epoch)
        self.assertEqual(admitted["events"][-1]["type"], "automation.started")
        self.assertEqual(admitted["allowed_actions"], ["pause_after_step"])
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.engine.execute_automation, self.run_id, epoch)
            try:
                self.assertTrue(entered.wait(3))
                current = self.engine.get_run(self.run_id)
                self.assertEqual(current["status"], "running")
                self.assertGreater(current["version"], epoch)
                replay, fresh = self.engine.start_automation(self.run_id, "run_guided", self.new["version"], "auto-1")
                self.assertFalse(fresh)
                self.assertEqual(replay["automation_started_version"], epoch)
                with self.assertRaises(WorkflowError) as busy:
                    self.engine.command(self.run_id, "cancel", current["version"])
                self.assertEqual(busy.exception.code, "automation_active")
                pending = self.engine.request_pause(self.run_id, epoch)
                self.assertTrue(pending["pause_requested"])
                self.assertFalse(pending["allowed_actions"])
                self.assertTrue(self.engine.list_runs()[0]["pause_requested"])
                self.assertFalse(self.engine.get_run(self.run_id, at=current["version"])["pause_requested"])
                self.assertTrue(self.engine.request_pause(self.run_id, epoch)["pause_requested"])
            finally:
                release.set()
            job.result(timeout=8)

        paused = self.engine.get_run(self.run_id)
        self.assertEqual((paused["status"], paused["node"], paused["resume_mode"]), ("paused", "N02", "guided"))
        self.assertFalse(paused["automatic_active"])
        self.assertFalse(paused["pause_requested"])
        self.assertEqual(paused["events"][-1]["type"], "automation.paused")
        self.assertEqual(self.engine.request_pause(self.run_id, epoch)["version"], paused["version"])
        self.assertEqual([a["node"] for a in paused["attempts"]], ["N01"])
        resumed, fresh = self.engine.start_automation(self.run_id, "resume_automation", paused["version"])
        self.assertTrue(fresh)
        with self.assertRaises(WorkflowError) as stale:
            self.engine.request_pause(self.run_id, epoch)
        self.assertEqual(stale.exception.code, "stale_automation")
        self.engine.execute_automation(self.run_id, epoch)
        self.assertTrue(self.engine.get_run(self.run_id)["automatic_active"])
        self.engine.execute_automation(self.run_id, resumed["automation_started_version"])
        after = self.engine.get_run(self.run_id)
        self.assertEqual((after["status"], after["node"]), ("waiting_human", "N11"))
        self.assertEqual(sum(a["node"] == "N01" for a in after["attempts"]), 1)

    def test_worker_admission_survives_restart_and_can_resume(self):
        admitted, _ = self.engine.start_automation(self.run_id, "run_guided", self.new["version"])
        recovered = WorkflowEngine(self.store, DemoProvider())
        snapshot = recovered.get_run(self.run_id)
        self.assertFalse(snapshot["automatic_active"])
        self.assertEqual(snapshot["resume_mode"], "guided")
        self.assertEqual(snapshot["status"], "ready")
        recovered.execute_automation(self.run_id, admitted["automation_started_version"])
        self.assertEqual(recovered.get_run(self.run_id)["version"], snapshot["version"])
        resumed = recovered.command(self.run_id, "resume_automation", snapshot["version"])
        self.assertEqual((resumed["node"], resumed["status"]), ("N11", "waiting_human"))

    def test_pending_pause_can_stop_at_the_same_guided_checkpoint(self):
        option = self.engine.command(self.run_id, "run_guided", self.new["version"])
        plan = self.engine.command(self.run_id, "delegate", option["version"])
        entered = Event()
        release = Event()

        class SlowRequirements(DemoProvider):
            def generate(self, role, instruction, payload, tier):
                if payload["kind"] == "requirements":
                    entered.set()
                    if not release.wait(10):
                        raise TimeoutError("test failed to release requirements")
                return super().generate(role, instruction, payload, tier)

        self.engine.provider = SlowRequirements()
        admitted, _ = self.engine.start_automation(self.run_id, "run_guided", plan["version"])
        epoch = admitted["automation_started_version"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.engine.execute_automation, self.run_id, epoch)
            try:
                self.assertTrue(entered.wait(6))
                self.assertTrue(self.engine.request_pause(self.run_id, epoch)["pause_requested"])
            finally:
                release.set()
            job.result(timeout=8)
        waiting = self.engine.get_run(self.run_id)
        self.assertEqual((waiting["status"], waiting["node"]), ("waiting_human", "N15"))
        self.assertIn("approve", waiting["allowed_actions"])
        self.assertFalse(waiting["automatic_active"])
        self.assertFalse(waiting["pause_requested"])

    def test_worker_error_keeps_the_last_committed_step_retryable(self):
        admitted, _ = self.engine.start_automation(self.run_id, "run_guided", self.new["version"])
        with patch.object(self.engine, "_run_node", side_effect=RuntimeError("example error")), self.assertLogs("workflow.engine"):
            self.engine.execute_automation(self.run_id, admitted["automation_started_version"])
        failed = self.engine.get_run(self.run_id)
        self.assertEqual((failed["status"], failed["node"], failed["resume_mode"]), ("failed", "N01", "guided"))
        self.assertFalse(failed["automatic_active"])
        self.assertEqual(failed["events"][-1]["type"], "automation.interrupted")
        self.assertNotIn("example error", failed["error"])
        resumed = self.engine.command(self.run_id, "resume_automation", failed["version"])
        self.assertEqual((resumed["node"], resumed["status"]), ("N11", "waiting_human"))

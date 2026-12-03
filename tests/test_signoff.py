from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from workflow.engine import WorkflowEngine, WorkflowError
from workflow.provider import DemoProvider
from workflow.report import word_report, WORD
from workflow.store import RunStore


class SignoffTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = WorkflowEngine(RunStore(Path(folder.name) / "signoff.db"), DemoProvider())
        self.run = self.engine.create_run("草案核对", "需要可检验的交付要求。")
        self.run = self.act("run_guided")
        self.spec = self.run["artifacts"][-1]
        self.row = self.spec["content"]["requirements"][0]
        self.edit = {"spec_id": self.spec["id"], "requirement_id": self.row["id"],
                     "title": "修订后的需求", "acceptance": "完成后能找到全部已保存的记录。"}

    def act(self, action, **fields):
        return self.engine.command(self.run["id"], action, self.run["version"], **fields)

    def test_edit_is_atomic_replayable_and_requires_separate_signoff(self):
        past = self.run
        changed = self.act("edit_requirement", requirement_edit=self.edit, command_id="edit-once")
        self.assertEqual(changed["node"], "N15")
        self.assertEqual(changed["status"], "waiting_human")
        self.assertEqual(changed["version"], past["version"] + 1)
        self.assertFalse(any(a["kind"] == "baseline" for a in changed["artifacts"]))
        self.assertEqual(changed["artifacts"][-1]["content"]["previous_spec_id"], self.spec["id"])
        self.assertEqual(changed["waiting"]["artifact_id"], changed["artifacts"][-1]["id"])
        self.assertEqual(self.act("edit_requirement", requirement_edit=self.edit, command_id="edit-once")["version"], changed["version"])
        with self.assertRaises(WorkflowError):
            self.act("edit_requirement", requirement_edit=self.edit)
        self.run = changed
        with self.assertRaises(WorkflowError):
            self.act("edit_requirement", requirement_edit=self.edit)
        historic = self.engine.get_run(past["id"], at=past["version"])
        self.assertEqual(historic["artifacts"][-1], self.spec)
        self.run = self.act("approve")
        baseline = self.run["artifacts"][-1]["content"]
        self.assertEqual(baseline["source_id"], changed["waiting"]["artifact_id"])
        self.assertEqual(baseline["requirements"][0]["source_id"], self.row["source_id"])
        self.assertEqual(baseline["requirements"][0]["acceptance"], self.edit["acceptance"])
        self.assertEqual(baseline["confirmation"]["artifact_id"], baseline["source_id"])
        with self.assertRaises(WorkflowError):
            self.act("edit_requirement", requirement_edit=self.edit)
        self.run = self.act("run_auto")
        self.assertEqual(self.run["status"], "completed")
        self.assertTrue(all(c["passed"] for c in self.run["feasibility"]["checks"]))
        texts = []
        for snapshot in (historic, self.run):
            with ZipFile(BytesIO(word_report(snapshot))) as docx:
                self.assertIsNone(docx.testzip())
                root = ET.fromstring(docx.read("word/document.xml"))
                texts.append("\n".join(t.text or "" for t in root.iter(f"{{{WORD}}}t")))
        self.assertNotIn(self.edit["acceptance"], texts[0])
        self.assertIn("待确认的需求草案", texts[0])
        for expected in [self.edit["acceptance"], "已签收需求", "签收前修订", "交付可行性"]:
            self.assertIn(expected, texts[1])

    def test_invalid_edits_keep_version_and_original_source(self):
        for invalid in [None, {**self.edit, "source_id": "C-2"}, {**self.edit, "title": " "},
                        {**self.edit, "requirement_id": "REQ-99"}, {**self.edit, "acceptance": "x" * 4001},
                        {**self.edit, "title": self.row["title"], "acceptance": self.row["acceptance"]}]:
            with self.subTest(edit=type(invalid)), self.assertRaises(WorkflowError):
                self.act("edit_requirement", requirement_edit=invalid)
        self.assertEqual(self.engine.get_run(self.run["id"])["version"], self.run["version"])

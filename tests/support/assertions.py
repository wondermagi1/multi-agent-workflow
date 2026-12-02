"""不变量断言：把 CONTRACT §5 的 5 条不变量 + §2 的事件契约变成可复用断言。

每个辅助都有"该失败时必须失败"的负例，写在 `tests/support/test_support.py` 里
（提示词 F5：夹具本身必须被测到）。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# 图章检测要扫的目录（契约 §3 硬要求 1：禁 `("xxx", True)` 字面量）。
SCAN_DIR = REPO_ROOT / "workflow"
# 匹配 `("标签", True)` 以及 `("标签"，True)` 这类等价的"永远通过"写法。
STAMP_PATTERN = re.compile(r'\(\s*"[^"]+"\s*,\s*True\s*\)')


class Asserts(unittest.TestCase):
    """混入用：`class Foo(Asserts):` 即可拿到全部不变量断言。"""

    # ------------------------------------------------------------ 事件

    def assert_event_fields(self, event, required=()):
        """事件必带契约 §2 的字段，且老前端依赖的 6 个字段一个不少。"""
        required = tuple(required) or (
            "seq", "id", "run_id", "type", "title", "timestamp", "received_at",
            "stage", "node", "parent_id", "related_ids", "object_id",
            "object_version", "input_snapshot_id", "checksum", "cause", "details",
        )
        for field in required:
            self.assertIn(field, event, f"事件缺少契约字段 {field}：{event.get('id')}")
        for field in ("seq", "type", "title", "timestamp", "stage", "node", "details"):
            self.assertIn(field, event, f"向后兼容字段 {field} 丢了：{event.get('id')}")

    def assert_events_monotonic(self, run):
        """seq 从 1 连续到 N，且 N == `run["version"]`（契约 §5 不变量 3）。"""
        events = run["events"]
        self.assertTrue(events, "运行没有任何事件")
        seqs = [event["seq"] for event in events]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)), "事件 seq 必须 1..N 连续且不跳号")
        self.assertEqual(seqs[-1], run["version"], "最后一条事件的 seq 必须等于 run.version")
        for event in events:
            self.assertEqual(event["id"], f"E-{event['seq']}", "事件 id 必须是 E-<seq>")

    def assert_no_gaps(self, run, store=None):
        """缺口检测为空（有 store 就直连 `store.gaps`，没有就从事件序列自查）。"""
        events = run["events"]
        seqs = {event["seq"] for event in events}
        missing = [seq for seq in range(1, (max(seqs) if seqs else 0) + 1) if seq not in seqs]
        self.assertEqual(missing, [], f"事件序列存在缺口：{missing}")
        if store is not None:
            self.assertEqual(store.gaps(run["id"]), [])

    def assert_gate_invariants(self, run):
        """契约 §3：`passed == all(checks[].passed)`、`blocking == 未通过项 id`、通过则无阻塞。"""
        self.assertTrue(run["gates"], "没有任何门禁结论")
        for gate in run["gates"]:
            label = gate.get("id")
            checks = gate.get("checks") or []
            self.assertTrue(checks, f"{label} 没有任何检查项（空 checks 不是通过）")
            expected_blocking = [item["id"] for item in checks if not item["passed"]]
            self.assertEqual(gate["blocking"], expected_blocking, f"{label} 的 blocking 必须等于未通过检查项")
            self.assertEqual(gate["passed"], all(item["passed"] for item in checks),
                             f"{label} 的 passed 必须等于全部检查项通过")
            if gate["passed"]:
                self.assertEqual(gate["blocking"], [], f"{label} 通过时 blocking 必须为空")
            self.assertIn(gate.get("verdict"), ("passed", "blocked", "waiting", "not_applicable"),
                          f"{label} 的 verdict 不在契约枚举内")

    def assert_release_hidden(self, run):
        """契约 §5 不变量 1：`proposal_release is False` 时 proposals 为空且事件无正文。"""
        release = next((event for event in run["events"] if event["type"] == "proposals.released"), None)
        if run.get("proposal_release") is True:
            self.assertIsNotNone(release, "proposal_release=True 却没有 proposals.released 事件")
            self.assertGreaterEqual(len(run["proposals"]), 1, "公开后 proposals 不能为空")
            return
        self.assertEqual(run["proposals"], [], "提案未公开时 state.proposals 必须为空")
        forbidden = {"proposal", "proposals", "summary", "rationale", "text"}
        for event in run["events"]:
            if event["type"] in ("agent.completed", "agent.started"):
                self.assertIs(event.get("content_visible"), False,
                              f"{event['id']} 在公开前必须标 content_visible=False")
            details = event.get("details") or {}
            if details.get("content_visible") is False:
                self.assertEqual(forbidden & set(details), set(),
                                 f"{event['id']} 脱敏期 details 里出现了正文字段")

    def assert_terminal_empty(self, run):
        """契约 §5 不变量 4：终态（completed/cancelled）后 allowed_actions 为空。"""
        self.assertIn(run["status"], ("completed", "cancelled"), f"当前不是终态：{run['status']}")
        self.assertEqual(run["allowed_actions"], [], "终态后不允许再有任何动作")

    def assert_readonly(self, run):
        """契约 §5 不变量 5：历史/回放快照没有写动作。"""
        self.assertTrue(run.get("replay"), "该快照不是历史版本（replay 不为真）")
        self.assertEqual(run["allowed_actions"], [], "回放态 allowed_actions 必须为空")

    # ------------------------------------------------------------ 代码质量

    def assert_no_literal_true_checks(self, directory=None):
        """扫 `workflow/*.py`（或指定的单个文件/目录），不许出现 `("标签", True)` 这种图章。

        命中时打印 文件:行号，方便直接定位。
        """
        root = Path(directory) if directory is not None else SCAN_DIR
        targets = [root] if root.is_file() else sorted(root.rglob("*.py"))
        hits = []
        for path in targets:
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for match in STAMP_PATTERN.finditer(line):
                    where = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
                    hits.append(f"{where}:{lineno}: {match.group(0)}")
        self.assertEqual(hits, [], "发现门禁图章（契约 §3 禁止字面量 True）：\n" + "\n".join(hits))

    def assert_unknown_not_zero(self, value, label):
        """未知值必须是 None / [] / 未登记，不许填 0（契约 §8 / G3 evidence）。"""
        self.assertFalse(value == 0 and not isinstance(value, bool),
                         f"{label} 把未知值填成了 0（应为 None/[]/未登记）")

    def assert_status_enum(self, status, allowed=("ready", "running", "waiting_human", "blocked",
                                                 "failed", "paused", "completed", "cancelled", "partial")):
        self.assertIn(status, allowed, f"status={status!r} 不在契约枚举内")

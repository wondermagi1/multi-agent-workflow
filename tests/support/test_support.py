"""夹具自测：TEST 也是"工具"，工具只检查别人是不行的（提示词 F5 / 本仓库 AGENTS.md 硬规矩三）。

覆盖：
1. `ScriptedProvider` 四种条目、按序 pop、用尽重复、线程安全的 `calls`；
2. `run_until` 步数用尽时 `AssertionError` 而不是死循环；
3. `Asserts` 九个辅助各有"该失败时必须失败"的负例；
4. `tests/workflow/__init__.py` 的包遮蔽守卫还在（删了它整组测试会崩，这条盯住它）。
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support import states  # noqa: E402
from support.assertions import Asserts  # noqa: E402
from support.builders import feed, make_engine, make_run, run_until  # noqa: E402
from support.scripted import (  # noqa: E402
    REUSED,
    ScriptedProvider,
    absent,
    provider_error,
    timeout,
)
from workflow.engine import WorkflowEngine, WorkflowError  # noqa: E402
from workflow.provider import ProviderError, _demo_data  # noqa: E402


def scripted_all():
    """所有 kind 都走演示轨迹的脚本条目（自测用，不依赖 engine 细节）。"""
    return {("*", kind): (lambda role, payload: _demo_data(role, payload))
            for kind in ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")}


class ScriptedProviderTests(unittest.TestCase):
    """夹具之一：脚本化 provider。"""

    def test_script_pops_in_order_then_repeats_last(self):
        provider = ScriptedProvider({("product", "proposal"): [{"title": "第一次"}, {"title": "第二次"}]})
        first = provider.generate("product", "", {"kind": "proposal"}, "balanced")
        second = provider.generate("product", "", {"kind": "proposal"}, "balanced")
        third = provider.generate("product", "", {"kind": "proposal"}, "balanced")
        self.assertEqual(first["data"]["title"], "第一次")
        self.assertEqual(second["data"]["title"], "第二次")
        self.assertEqual(third["data"]["title"], "第二次", "列表用尽后必须重复最后一个")
        self.assertEqual(provider.calls[0], ("product", "proposal"))
        self.assertEqual(provider.calls[-1], (REUSED, "proposal"), "用尽重复必须在 calls 里留痕")
        self.assertEqual(provider.count(role="product", kind="proposal"), 3, "reused 标记不算真实调用")

    def test_wildcard_role_and_default_fallback(self):
        provider = ScriptedProvider({("*", "proposal"): {"title": "通配"}})
        self.assertEqual(provider.generate("technology", "", {"kind": "proposal"}, "balanced")["data"]["title"], "通配")

        fallback = ScriptedProvider({}, default={"title": "兜底"})
        self.assertEqual(fallback.generate("x", "", {"kind": "unknown"}, "balanced")["data"]["title"], "兜底")

    def test_absent_timeout_and_exception_entries(self):
        provider = ScriptedProvider({
            ("evidence", "proposal"): absent("席位未响应"),
            ("technology", "proposal"): timeout(),
            ("product", "proposal"): provider_error("额度不足", error_class="rate_limited"),
        })
        self.assertEqual(provider.generate("evidence", "", {"kind": "proposal"}, "balanced")["data"],
                         {"absent": True, "reason": "席位未响应"})
        with self.assertRaises(ProviderError) as caught:
            provider.generate("technology", "", {"kind": "proposal"}, "balanced")
        self.assertEqual(caught.exception.error_class, "timeout")
        with self.assertRaises(ProviderError) as caught:
            provider.generate("product", "", {"kind": "proposal"}, "balanced")
        self.assertEqual(caught.exception.error_class, "rate_limited")

    def test_callable_entry_receives_role_and_payload(self):
        seen = []

        def build(role, payload):
            seen.append((role, payload["kind"]))
            return {"title": f"{role}-动态"}

        provider = ScriptedProvider({("product", "proposal"): build})
        self.assertEqual(provider.generate("product", "", {"kind": "proposal"}, "balanced")["data"]["title"],
                         "product-动态")
        self.assertEqual(seen, [("product", "proposal")])

    def test_calls_is_thread_safe(self):
        provider = ScriptedProvider({("*", "proposal"): {"title": "并发"}})

        def worker():
            for _ in range(25):
                provider.generate("product", "", {"kind": "proposal"}, "balanced")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(provider.calls), 200, "并发下 calls 不能丢条目（Lock 没生效就会少）")
        self.assertEqual(provider.count(kind="proposal"), 200)

    def test_envelope_passthrough_and_empty_list_loud_failure(self):
        envelope = {"data": {"title": "带外壳"}, "model": "自定模型", "usage": {"prompt_tokens": 3}}
        provider = ScriptedProvider({("product", "proposal"): envelope})
        result = provider.generate("product", "", {"kind": "proposal"}, "strong")
        self.assertEqual(result["model"], "自定模型", "显式给了 model 就不能被覆盖")

        empty = ScriptedProvider({("product", "proposal"): []})
        with self.assertRaises(AssertionError):
            empty.generate("product", "", {"kind": "proposal"}, "balanced")


class BuilderTests(Asserts):
    """夹具之二：状态构造与推进器。"""

    def test_run_until_raises_when_target_never_reached(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        with self.assertRaises(AssertionError) as caught:
            run_until(engine, run, node="不存在的节点", max_steps=2)
        self.assertIn("不存在的节点", str(caught.exception))

    def test_run_until_stops_at_blocked_instead_of_forcing_through(self):
        # 四席全 conditional → G1 必不通过 → 运行停在 N11 blocked，run_until 必须停在这里。
        conditional = {"stance": "conditional", "rationale": "待补证", "objections": []}
        overrides = {("product", "critique"): conditional, ("technology", "critique"): conditional,
                     ("evidence", "critique"): conditional, ("challenger", "critique"): conditional}
        provider = ScriptedProvider({**scripted_all(), **overrides})
        engine = make_engine(self, provider)
        run = run_until(engine, make_run(engine), node="N99", max_steps=25)
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["node"], "N11", "门禁未过时必须原地阻塞，不能被推进器绕过")

    def test_feed_generates_unique_command_ids_and_reuses_explicit_one(self):
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = feed(engine, make_run(engine), "advance")
        self.assertEqual(run["status"], "waiting_human")
        self.assertEqual(run["node"], "N02")
        # 同 command_id 重复提交同一动作：幂等，不新增事件。
        first = engine.command(run["id"], "approve", run["version"], note="确认", command_id="签名-1")
        repeat = engine.command(run["id"], "approve", run["version"], note="确认", command_id="签名-1")
        self.assertEqual(repeat["version"], first["version"], "重复命令标识不得新增事件")
        self.assertEqual(len(repeat["events"]), len(first["events"]))
        # 换 action 复用同一 command_id：409 duplicate_command。
        with self.assertRaises(WorkflowError) as caught:
            engine.command(first["id"], "return", first["version"], note="退回", command_id="签名-1")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "duplicate_command"))

    def test_reach_signoff_lands_on_n15_not_the_first_waiting_node(self):
        """回归：`reach_signoff` 曾经同时按 status 匹配，于是停在 N02（那里也是 waiting_human），
        部分签收用例全在错的节点上跑、还看不出来。这条盯住它。"""
        from support.builders import reach_signoff

        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = reach_signoff(engine, make_run(engine))
        self.assertEqual(run["node"], "N15")
        self.assertEqual(run["status"], "waiting_human")
        self.assertEqual(run["waiting"]["id"], "HITL-3")
        self.assertIsNone(run["waiting"].get("expires_at"))

    def test_demo_script_lets_full_run_complete(self):
        """夹具对现有实现的活体证明：脚本化 provider 也能跑完完整轨迹。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = run_until(engine, make_run(engine), status="completed", max_steps=60)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["stage"], "DEV")
        self.assertGreaterEqual(len(run["events"]), 60)
        self.assert_status_enum(run["status"])


class AssertionHelperNegativeTests(Asserts):
    """夹具之三：每个不变量断言都必须"该失败时失败"。"""

    def test_events_monotonic_catches_missing_and_misnumbered_events(self):
        good = {"version": 3, "events": [{"seq": 1, "id": "E-1"}, {"seq": 2, "id": "E-2"}, {"seq": 3, "id": "E-3"}]}
        self.assert_events_monotonic(good)
        with self.assertRaises(AssertionError):
            self.assert_events_monotonic({"version": 3, "events": good["events"][:2]})
        with self.assertRaises(AssertionError):
            self.assert_events_monotonic({"version": 9, "events": good["events"]})
        with self.assertRaises(AssertionError):
            self.assert_events_monotonic({"version": 1, "events": [{"seq": 1, "id": "E-99"}]})

    def test_no_gaps_catches_hole(self):
        self.assert_no_gaps({"id": "r", "events": [{"seq": 1}, {"seq": 2}]})
        with self.assertRaises(AssertionError):
            self.assert_no_gaps({"id": "r", "events": [{"seq": 1}, {"seq": 3}]})

    def test_gate_invariants_catch_inconsistent_result(self):
        self.assert_gate_invariants({"gates": [{
            "id": "G1", "passed": False, "verdict": "blocked", "blocking": ["G1.support"],
            "checks": [{"id": "G1.support", "passed": False}],
        }]})
        with self.assertRaises(AssertionError):  # passed=True 却还有 blocking
            self.assert_gate_invariants({"gates": [{
                "id": "G1", "passed": True, "verdict": "passed", "blocking": ["G1.support"],
                "checks": [{"id": "G1.support", "passed": False}],
            }]})
        with self.assertRaises(AssertionError):  # blocking 与未通过项对不上
            self.assert_gate_invariants({"gates": [{
                "id": "G1", "passed": False, "verdict": "blocked", "blocking": [],
                "checks": [{"id": "G1.support", "passed": False}],
            }]})
        with self.assertRaises(AssertionError):  # 空 checks 不是通过
            self.assert_gate_invariants({"gates": [{"id": "G1", "passed": True, "verdict": "passed",
                                                    "blocking": [], "checks": []}]})

    def test_release_hidden_catches_leak(self):
        self.assert_release_hidden({"proposal_release": False, "proposals": [], "events": [
            {"id": "E-1", "type": "agent.completed", "content_visible": False, "details": {"role": "product"}}]})
        with self.assertRaises(AssertionError):
            self.assert_release_hidden({"proposal_release": False, "proposals": [{"id": "P-1"}], "events": []})
        with self.assertRaises(AssertionError):  # 脱敏期 details 带正文
            self.assert_release_hidden({"proposal_release": False, "proposals": [], "events": [
                {"id": "E-1", "type": "agent.completed", "content_visible": False,
                 "details": {"content_visible": False, "summary": "泄漏的提要"}}]})

    def test_terminal_and_readonly(self):
        self.assert_terminal_empty({"status": "completed", "allowed_actions": []})
        with self.assertRaises(AssertionError):
            self.assert_terminal_empty({"status": "completed", "allowed_actions": ["retry"]})
        with self.assertRaises(AssertionError):
            self.assert_terminal_empty({"status": "ready", "allowed_actions": []})

        self.assert_readonly({"replay": True, "allowed_actions": []})
        with self.assertRaises(AssertionError):
            self.assert_readonly({"replay": True, "allowed_actions": ["advance"]})
        with self.assertRaises(AssertionError):
            self.assert_readonly({"replay": False, "allowed_actions": []})

    def test_literal_true_scan_catches_planted_stamp(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            planted = Path(folder) / "planted.py"
            planted.write_text('checks = [("四份提案已汇合", True)]\n', encoding="utf-8")
            with self.assertRaises(AssertionError) as caught:
                self.assert_no_literal_true_checks(folder)
            self.assertIn("planted.py:1", str(caught.exception), "命中必须打印 文件:行号")

            clean = Path(folder) / "clean.py"
            clean.write_text('checks = [("四份提案已汇合", ready)]\n', encoding="utf-8")
            planted.unlink()
            self.assert_no_literal_true_checks(folder)

    def test_unknown_not_zero(self):
        self.assert_unknown_not_zero(None, "usage.total_tokens")
        self.assert_unknown_not_zero([], "absent_seats")
        self.assert_unknown_not_zero("未登记", "scope")
        with self.assertRaises(AssertionError):
            self.assert_unknown_not_zero(0, "usage.total_tokens")

    def test_event_fields_catch_missing_contract_key(self):
        event = {"seq": 1, "id": "E-1", "run_id": "r", "type": "run.created", "title": "t",
                 "timestamp": "2026-12-02T00:00:00.000+00:00", "received_at": "2026-12-02T00:00:00.000+00:00",
                 "stage": "S0", "node": "N01", "parent_id": None, "related_ids": [],
                 "object_id": None, "object_version": 1, "input_snapshot_id": None,
                 "checksum": "sha256:" + "0" * 64, "cause": None, "details": {}}
        self.assert_event_fields(event)
        broken = dict(event)
        del broken["checksum"]
        with self.assertRaises(AssertionError):
            self.assert_event_fields(broken)


class PackageShadowingTests(unittest.TestCase):
    """守卫：`tests/workflow/` 必须把产品 `workflow` 包接回来。

    没有这段 `__path__` 补丁，`python -m unittest discover -s tests` 会让
    `from workflow.engine import ...` 失败（模块名被 tests/workflow 顶掉）。
    """

    def test_support_package_is_importable(self):
        from support.harness import Asserts as HarnessAsserts, ScriptedProvider as HarnessProvider  # noqa: F401
        self.assertTrue(HarnessAsserts)
        self.assertTrue(HarnessProvider)

    def test_tests_workflow_package_exposes_product_modules(self):
        import importlib

        package = importlib.import_module("workflow")
        self.assertTrue(hasattr(package, "__path__"))
        engine = importlib.import_module("workflow.engine")
        self.assertTrue(hasattr(engine, "WorkflowEngine"))
        if Path(package.__file__).name == "__init__.py" and "tests" in Path(package.__file__).parts:
            self.assertGreater(len(list(package.__path__)), 1,
                               "tests/workflow/__init__.py 丢了 __path__.append（包遮蔽守卫失效）")

    def test_flag_absence_never_regresses_product_behaviour(self):
        """合同 §5 不变量 1 的活体版本：用独立引擎跑一遍，确认基线没被测试夹具污染。"""
        engine = make_engine(self, ScriptedProvider(scripted_all()))
        run = make_run(engine)
        released = [event for event in run["events"] if event["type"] == "proposals.released"]
        self.assertEqual(released, [], "新建运行不应该已有 proposals.released")
        self.assertEqual(run["proposals"], [])
        self.assertFalse(WorkflowEngine.__name__ != "WorkflowEngine")


if __name__ == "__main__":
    unittest.main()

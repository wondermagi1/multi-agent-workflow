"""HTTP 接口契约回归（契约 §1 / §4 / §6，LEAD 的 `app.py`）。

用途：模块并行开发时，接口先定、实现后到。这里逐个把 12 个接口打一遍，
**断言状态码与顶层键**，而不是断言业务结果 —— 业务结果由 gates/workflow 组负责。

TRACE 还没接入的接口返回 `501 not_implemented`（契约允许的中间态），
用 `skipTest` 明确标注，不写 `assert False`（提示词 F6）。
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from support.harness import Asserts, ScriptedProvider, advance_all, make_engine, make_run  # noqa: E402
from workflow.provider import _demo_data  # noqa: E402

KINDS = ("brief", "proposal", "cluster", "critique", "plan", "evaluation", "requirements")


def scripted_all():
    return {("*", kind): (lambda role, payload: _demo_data(role, payload)) for kind in KINDS}


class HttpContractTests(Asserts):
    def setUp(self):
        from app import WorkbenchServer

        self.directory_engine = make_engine(self, ScriptedProvider(scripted_all()))
        self.server = WorkbenchServer(0, self.directory_engine, "demo", {"economy": "demo"})
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self._close)

    def _close(self):
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()

    def request(self, method, path, payload=None, headers=None):
        request_headers = dict(headers or {})
        body = None
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
            if "application/json" in response.headers.get("Content-Type", ""):
                raw = json.loads(raw)
            return response.status, raw
        finally:
            connection.close()

    # ------------------------------------------------------------ 元信息

    def test_health_and_info(self):
        status, body = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["provider"], "demo")

        status, body = self.request("GET", "/api/info")
        self.assertEqual(status, 200)
        self.assertIn("model_tiers", body)

    def test_actors_endpoint_returns_the_seven_seats(self):
        status, body = self.request("GET", "/api/actors")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["actors"]), 7)
        # `default` 可能是 `"host"`（席位别名）或 `"u-host"`（id）：两者都必须解析成同一个主持人。
        from workflow.permissions import normalize

        self.assertEqual(normalize(body["default"])["id"], "u-host")
        self.assertEqual(normalize(body["default"])["seat"], "host")
        self.assertIn("capabilities", body["actors"][0])

    # ------------------------------------------------------------ 运行 CRUD

    def test_create_and_list_runs(self):
        status, created = self.request("POST", "/api/runs", {"title": "契约演练", "idea": "设计一个可追溯的协作工作台"})
        self.assertEqual(status, 201, created)
        for key in ("id", "version", "stage", "node", "status", "allowed_actions",
                    "events", "phases", "usage", "node_label", "replay"):
            self.assertIn(key, created, f"契约 §5 / UI 依赖的状态键 {key} 缺失")
        self.assertEqual(created["stage"], "S0")
        self.assertEqual(created["node"], "N01")
        self.assertIs(created["replay"], False)

        status, index = self.request("GET", "/api/runs")
        self.assertEqual(status, 200)
        self.assertIn(created["id"], [item["id"] for item in index["runs"]])

    def test_get_run_and_required_state_keys(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, run = self.request("GET", f"/api/runs/{created['id']}")
        self.assertEqual(status, 200)
        required = {"id", "version", "stage", "node", "status", "allowed_actions", "events",
                    "phases", "usage", "node_label", "replay", "artifacts",
                    "proposals", "gates", "attempts", "decisions", "seats", "budget"}
        missing = required - set(run)
        self.assertEqual(missing, set(), f"契约 §5 要求的状态键缺失：{sorted(missing)}")

    def test_work_plan_appears_only_after_the_brief(self):
        """`work_plan` 在 N01 执行之前不存在（而不是给一个骗人的 `[]`）。

        `unknown ≠ 0`：还没有任务图时，键就该缺席或被 `/workflow` 用 409 拒绝，
        而不是返回空数组让人以为"任务图算出来是空的"。
        """
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        self.assertNotIn("work_plan", created,
                         "N01 之前不该有 work_plan；给空数组等于把未知当 0")
        status, body = self.request("GET", f"/api/runs/{created['id']}/workflow")
        self.assertEqual((status, body["error"]["code"]), (409, "plan_not_ready"))

        advanced = self.request("POST", f"/api/runs/{created['id']}/actions",
                                {"action": "advance", "expected_version": created["version"]})
        status, run = self.request("GET", f"/api/runs/{advanced[1]['id']}")
        self.assertEqual(status, 200)
        self.assertIn("work_plan", run)
        self.assertTrue(run["work_plan"])

    def test_actions_endpoint_advances_and_versions(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, after = self.request("POST", f"/api/runs/{created['id']}/actions",
                                     {"action": "advance", "expected_version": created["version"]})
        self.assertEqual(status, 200, after)
        self.assertGreater(after["version"], created["version"])
        self.assertEqual(after["node"], "N02")

    def test_events_endpoint_shape(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, body = self.request("GET", f"/api/runs/{created['id']}/events?after=0")
        self.assertEqual(status, 200)
        self.assertEqual({"version", "events", "gaps"}, set(body))
        self.assertEqual(body["gaps"], [])
        self.assert_event_fields(body["events"][0])

    def test_gaps_endpoint_shape(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, body = self.request("GET", f"/api/runs/{created['id']}/gaps")
        self.assertEqual(status, 200)
        self.assertEqual(body["gaps"], [])
        self.assertEqual(body["run_id"], created["id"])

    def test_history_endpoint_is_readonly(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, history = self.request("GET", f"/api/runs/{created['id']}/history?seq=1")
        self.assertEqual(status, 200)
        self.assertIs(history["replay"], True)
        self.assertEqual(history["allowed_actions"], [], "契约 §5 不变量 5")

    def test_workflow_export_shape(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        self.request("POST", f"/api/runs/{created['id']}/actions",
                     {"action": "advance", "expected_version": created["version"]})
        status, export = self.request("GET", f"/api/runs/{created['id']}/workflow")
        self.assertEqual(status, 200, export)
        self.assertEqual(set(export) >= {"format_version", "run_id", "run_version", "title", "tasks", "phases"}, True)
        self.assertTrue(export["tasks"])
        for task in export["tasks"]:
            self.assertTrue({"depends_on", "role", "difficulty", "tier"} <= set(task))

    # ------------------------------------------------------------ 错误契约

    def test_error_body_shape_and_codes(self):
        status, body = self.request("GET", "/api/runs/doesnotexist00")
        self.assertEqual(status, 404)
        self.assertEqual(set(body), {"error"})
        self.assertEqual(body["error"]["code"], "not_found")

        status, body = self.request("POST", "/api/runs", {"idea": "  "})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "missing_field")

    def test_stale_version_is_409_with_the_contract_code(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, body = self.request("POST", f"/api/runs/{created['id']}/actions",
                                    {"action": "advance", "expected_version": 99})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "stale_version")

    def test_local_host_guard(self):
        status, body = self.request("GET", "/api/health", headers={"Host": "unrelated.test"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "local_host_required")

    def test_cross_origin_post_is_rejected(self):
        status, body = self.request("POST", "/api/runs", {"idea": "x"},
                                    headers={"Origin": "https://example.test"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "origin_rejected")

    def test_unknown_route_is_404(self):
        status, body = self.request("GET", "/api/runs/doesnotexist00/unknown-subpath")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

    def test_actor_header_is_accepted(self):
        """契约 §4：接口必须接受 `X-Actor`（越权拦截由 engine 负责，见 [REQ-TO-ORCH] Issue 2）。"""
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        self.request("POST", f"/api/runs/{created['id']}/actions",
                     {"action": "advance", "expected_version": created["version"]},
                     headers={"X-Actor": "u-host"})
        status, run = self.request("GET", f"/api/runs/{created['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(run["node"], "N02")

    # ------------------------------------------------------------ TRACE 接口（中间态允许 501）

    def test_evidence_and_diff_are_available_or_501(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        run_id = created["id"]
        for path, name in ((f"/api/runs/{run_id}/evidence", "evidence_index"),
                           (f"/api/runs/{run_id}/diff?a=1&b=2", "diff")):
            status, body = self.request("GET", path)
            if status == 501:
                self.assertEqual(body["error"]["code"], "not_implemented",
                                 f"{name} 未接入时必须返回 501 not_implemented")
                self.skipTest(f"{name} 尚未接入（TRACE 未就位，契约允许的中间态）")
            if status == 409:
                # 该版本还没有事件 → replay_unavailable，这也是契约 §6 允许的答案。
                self.assertEqual(body["error"]["code"], "replay_unavailable")
                continue
            self.assertEqual(status, 200, body)
            self.assertIsInstance(body, dict)

    def test_branch_endpoint(self):
        _, created = self.request("POST", "/api/runs", {"idea": "设计一个可追溯的协作工作台"})
        status, body = self.request("POST", f"/api/runs/{created['id']}/branch",
                                    {"seq": 1, "reason": "换一条路重跑"})
        if status == 501:
            self.assertEqual(body["error"]["code"], "not_implemented")
            self.skipTest("branch 尚未接入（TRACE 未就位，契约允许的中间态）")
        self.assertEqual(status, 201, body)
        self.assertIn("id", body)


if __name__ == "__main__":
    unittest.main()

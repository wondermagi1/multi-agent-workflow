# -*- coding: utf-8 -*-
"""起一个真实工作台服务，跑出一条代表性的运行，供前端 DOM 验证与截图。"""
import json
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import WorkbenchServer  # noqa: E402
from workflow.engine import WorkflowEngine  # noqa: E402
from workflow.provider import DemoProvider  # noqa: E402
from workflow.store import RunStore  # noqa: E402


def call(port, method, path, payload=None, actor="host"):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body, method=method,
        headers={"Content-Type": "application/json", "X-Actor": actor},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def main():
    folder = tempfile.mkdtemp(prefix="uidump-")
    engine = WorkflowEngine(RunStore(Path(folder) / "db.sqlite3"), DemoProvider())
    server = WorkbenchServer(0, engine, "demo", {"economy": "demo", "balanced": "demo", "strong": "demo"})
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    port = server.server_port
    print(f"PORT {port}", flush=True)

    status, run = call(port, "POST", "/api/runs", {"title": "可观测性框架演示", "idea": "为小组交付一个能回查每个决定的工作台"})
    print(f"create {status} {run.get('id')}", flush=True)

    # 推到讨论阶段中途，让群体讨论页有东西可看
    for _ in range(30):
        if run["status"] in ("completed", "cancelled"):
            break
        actions = run.get("allowed_actions") or []
        if not actions:
            break
        action = "approve" if run["status"] == "waiting_human" else ("advance" if "advance" in actions else actions[0])
        status, run = call(port, "POST", f"/api/runs/{run['id']}/actions",
                           {"action": action, "expected_version": run["version"], "note": "演示推进"})
        if run.get("node") == "N11" and run.get("gates"):
            break

    Path(ROOT / "tmp" / "ui-sample.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"run {run['id']} node={run['node']} status={run['status']} "
          f"gates={[g['id'] for g in run.get('gates') or []]} "
          f"events={len(run.get('events') or [])} proposals={len(run.get('proposals') or [])}", flush=True)
    print("READY", flush=True)
    while True:
        time.sleep(5)


if __name__ == "__main__":
    main()

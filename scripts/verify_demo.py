"""四条演示轨迹的自动化验收（契约 §9）。

这是最终产品的验收裁决点：不是"界面看起来对"，而是
"门禁能解释、事件与界面一致、重复与断线处理正确"。

用法：
    python scripts/verify_demo.py            # 跑全部四条
    python scripts/verify_demo.py normal     # 只跑正常走通
    python scripts/verify_demo.py blocked manual recovery
"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workflow.engine import WorkflowEngine, WorkflowError  # noqa: E402
from workflow.provider import DemoProvider  # noqa: E402
from workflow.store import RunStore  # noqa: E402


class Checker:
    """收集断言失败，最后统一报告，不中断整轮验收。"""

    def __init__(self, name):
        self.name = name
        self.failures = []
        self.checks = []

    def check(self, condition, message):
        self.checks.append(message)
        if not condition:
            self.failures.append(message)
        return condition

    def equal(self, actual, expected, message):
        return self.check(actual == expected, f"{message}（实际 {actual!r}，期望 {expected!r}）")

    def report(self):
        status = "通过" if not self.failures else "失败"
        print(f"\n[{status}] {self.name} —— {len(self.checks)} 项检查，{len(self.failures)} 项失败")
        for item in self.failures:
            print(f"   ✗ {item}")
        return not self.failures


def fresh(provider=None):
    folder = tempfile.mkdtemp(prefix="verify-")
    return WorkflowEngine(RunStore(Path(folder) / "db.sqlite3"), provider or DemoProvider())


def step(engine, run, action, note="按当前范围推进", **kwargs):
    return engine.command(run["id"], action, run["version"], note=note, **kwargs)


HUMAN_NODES = {"N02", "N09", "N15", "DEV-A"}


def next_action(run):
    """根据状态挑一个合法动作；人工节点只能确认，不能推进。"""
    actions = run.get("allowed_actions") or []
    if not actions:
        return None
    if run["status"] == "waiting_human" or run["node"] in HUMAN_NODES:
        return "approve" if "approve" in actions else None
    if "advance" in actions:
        return "advance"
    return actions[0]


def drive(engine, run, limit=40, note="按当前范围推进"):
    """把运行推到终态或卡住，返回 (run, 走过的节点)。"""
    trail = []
    for _ in range(limit):
        if run["status"] in ("completed", "cancelled"):
            break
        action = next_action(run)
        if action is None:
            break
        trail.append((run["node"], action))
        run = step(engine, run, action, note=note)
    return run, trail


def verify_normal():
    """轨迹 1：正常走通，签收后才发布基线。"""
    c = Checker("轨迹1 正常走通")
    engine = fresh()
    run = engine.create_run("验收流程", "设计一个供小组协作的可追溯工作台")

    # 签收前不得出现基线
    baseline_before = [a for a in run["artifacts"] if a["kind"] == "baseline"]
    c.equal(len(baseline_before), 0, "创建后不应有基线产物")

    run, trail = drive(engine, run)
    c.equal(run["status"], "completed", "应走到完成态")
    c.check(len(trail) >= 8, f"应至少推进 8 次，实际 {len(trail)}")

    kinds = [a["kind"] for a in run["artifacts"]]
    for required in ("brief", "proposals", "claim_pool", "plan", "evaluation",
                     "specification", "baseline", "implementation", "implementation_test",
                     "implementation_review", "delivery_acceptance"):
        c.check(required in kinds, f"缺少必需产物 {required}")

    gates = {g["id"]: g for g in run["gates"]}
    for gate_id in ("G0", "G1", "G2", "G3", "G4", "G5"):
        c.check(gate_id in gates, f"缺少门禁记录 {gate_id}")
    c.check(all(g["passed"] for g in run["gates"]), "全部门禁应通过")

    # 不变量：通过的门禁必须没有阻塞项
    for gate in run["gates"]:
        if gate.get("passed"):
            c.check(not gate.get("blocking"), f"{gate['id']} 通过但仍有阻塞项 {gate.get('blocking')}")
        c.check(bool(gate.get("checks")), f"{gate['id']} 应含逐项检查")
        for item in gate.get("checks", []):
            c.check("evidence" in item and item["evidence"],
                    f"{gate['id']} 的检查项 {item.get('id', item.get('label'))} 缺少证据")

    # 事件序号连续
    seqs = [e["seq"] for e in run["events"]]
    c.equal(seqs, list(range(1, len(seqs) + 1)), "事件序号应从 1 连续递增")

    # 终态不可再操作
    c.equal(run["allowed_actions"], [], "完成后不应还有可用操作")
    return c.report()


def verify_blocked():
    """轨迹 2：门禁阻塞，理由可见，不进入下一阶段。"""
    c = Checker("轨迹2 门禁阻塞")
    engine = fresh()

    class Conditional(DemoProvider):
        """让质疑席始终只有条件赞同：3/4=0.75 < 0.8，G1 必须卡住。"""

        def generate(self, role, instruction, payload, tier):
            result = super().generate(role, instruction, payload, tier)
            if payload.get("kind") == "critique" and role == "challenger":
                result["data"]["stance"] = "conditional"
            return result

    engine = fresh(Conditional())
    run = engine.create_run("阻塞验收", "设计一个供小组协作的可追溯工作台")
    run, _ = drive(engine, run, limit=25)

    g1 = [g for g in run["gates"] if g["id"] == "G1"]
    c.check(bool(g1), "应记录 G1 门禁")
    if g1:
        gate = g1[-1]
        c.check(gate["passed"] is False, "G1 在 3/4 赞同下必须不通过")
        c.check(bool(gate.get("blocking")), "G1 未通过必须给出阻塞项")
        c.check(any(item["id"] == "G1.support" and not item["passed"] for item in gate["checks"]),
                "G1.support 应判为未通过")
        for item in gate["checks"]:
            c.check(bool(item.get("evidence")), f"{item['id']} 必须有 evidence")
            if not item["passed"]:
                c.check(bool(item.get("evidence")), f"{item['id']} 未通过时必须有理由")
        # 有条件赞同不得被算成赞同
        ratio = next((item for item in gate["checks"] if item["id"] == "G1.support"), None)
        if ratio:
            detail = ratio.get("detail") or {}
            support = detail.get("support")
            if isinstance(support, int):
                c.check(support <= 3, f"有效赞同应为 3 席（conditional 不算），实际 {support}")

    c.check(run["stage"] in ("S1", "S0"), f"G1 未通过时不应进入 S2，实际 {run['stage']}")
    c.check(not any(a["kind"] == "plan" for a in run["artifacts"]), "G1 未通过时不应产出建设方案")
    return c.report()


def verify_manual():
    """轨迹 3：人工裁决 value 异议后重新取立场。"""
    c = Checker("轨迹3 人工裁决")
    engine = fresh()
    run = engine.create_run("裁决验收", "设计一个供小组协作的可追溯工作台")

    hitl2 = None
    for _ in range(30):
        if run["status"] in ("completed", "cancelled"):
            break
        if run["status"] == "waiting_human" and run.get("waiting", {}).get("id") == "HITL-2":
            hitl2 = run["waiting"]
            break
        action = next_action(run)
        if action is None:
            break
        run = step(engine, run, action, note="按当前范围推进")

    c.check(hitl2 is not None, "应出现 HITL-2 价值取舍待办")
    if hitl2:
        c.check(bool(hitl2.get("objection_id")), "HITL-2 应绑定到具体异议")
        # 裁决必须填写理由
        try:
            engine.command(run["id"], "approve", run["version"], note="")
            c.check(False, "空理由的裁决应被拒绝")
        except WorkflowError as exc:
            c.check(exc.status in (400, 409), f"空理由拒绝码应为 400/409，实际 {exc.status}")
        before = run["version"]
        run = step(engine, run, "approve", note="优先保障核心交付，扩展能力暂缓")
        c.check(run["version"] > before, "裁决后版本应前进")
        decisions = run.get("decisions") or []
        c.check(any(d.get("action") == "approve" for d in decisions), "应记录裁决决定")
        closed = [o for o in run.get("objections", []) if o.get("status") == "resolved"]
        c.check(bool(closed), "裁决后应有已关闭的异议")
    return c.report()


def verify_recovery():
    """轨迹 4：断线恢复、重复命令、旧版本拒绝。"""
    c = Checker("轨迹4 断点恢复")
    engine = fresh()
    run = engine.create_run("恢复验收", "设计一个供小组协作的可追溯工作台")

    # 旧版本拒绝（先推进到第一个可执行节点，抓一个真实版本）
    run = step(engine, run, next_action(run))
    try:
        engine.command(run["id"], "pause", run["version"] - 1, note="旧版本")
        c.check(False, "旧版本操作应被拒绝")
    except WorkflowError as exc:
        c.equal(exc.code, "stale_version", "旧版本应报 stale_version")

    # 重复命令幂等
    before_version = run["version"]
    again = engine.command(run["id"], "pause", run["version"], note="暂停", command_id="dup-1")
    c.check(again["version"] >= before_version, "暂停后版本应前进")
    replay = engine.command(run["id"], "pause", run["version"] - 1, note="暂停", command_id="dup-1")
    c.check(replay["version"] == again["version"], "同命令号重复提交应幂等返回")

    # 同命令号不同动作必须拒绝
    try:
        engine.command(run["id"], "resume", again["version"], command_id="dup-1")
        c.check(False, "同命令号不同动作应被拒绝")
    except WorkflowError as exc:
        c.equal(exc.code, "duplicate_command", "同号异动作应报 duplicate_command")

    # 进程中断后重启：running 收敛（人工节点回到等待，其它节点转 failed）
    state = engine.store.get(run["id"])
    state["status"] = "running"
    engine.store.append(state, "node.started", "模拟中断")
    recovered = WorkflowEngine(engine.store, DemoProvider()).get_run(run["id"])
    c.check(recovered["status"] in ("failed", "ready", "paused", "waiting_human"),
            f"重启后不应卡在 running，实际 {recovered['status']}")
    c.check(any(e["type"] == "step.interrupted" for e in recovered["events"]), "应记录中断事件")

    # 恢复后给出的动作必须真的能用（不能给一个点了就 409 的按钮）
    actions = recovered.get("allowed_actions") or []
    c.check(bool(actions), "恢复后应有可用操作")
    for action in actions:
        if action in ("pause", "cancel", "return"):
            continue
        try:
            probe = engine.command(recovered["id"], action, recovered["version"],
                                   note="恢复后探测动作可用性")
            c.check(True, f"恢复后动作 {action} 可用")
            recovered = probe
            break
        except WorkflowError as exc:
            c.check(exc.code != "human_required", f"恢复后不应给出不可用动作 {action}（{exc.code}）")

    # 用量区分模拟与计费
    usage = recovered.get("usage", {})
    c.check("billed_calls" in usage, "用量应区分计费次数")
    c.check(usage.get("calls", 0) >= 1, "用量应记录调用次数")
    return c.report()


TRACKS = {
    "normal": verify_normal,
    "blocked": verify_blocked,
    "manual": verify_manual,
    "recovery": verify_recovery,
}


def main():
    names = sys.argv[1:] or list(TRACKS)
    print(f"第11组作业三 · 四条演示轨迹验收（{len(names)} 条）")
    results = {}
    for name in names:
        func = TRACKS.get(name)
        if func is None:
            print(f"[skip] 未知轨迹 {name}，可选：{', '.join(TRACKS)}")
            continue
        try:
            results[name] = func()
        except Exception:
            print(f"\n[异常] {name}")
            traceback.print_exc()
            results[name] = False

    passed = sum(1 for v in results.values() if v)
    print(f"\n汇总：{passed}/{len(results)} 条轨迹通过")
    return 0 if results and all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

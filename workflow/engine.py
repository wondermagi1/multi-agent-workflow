"""Versioned orchestration for the local multi-agent workbench."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import json
import logging
import math
from threading import Lock
from uuid import uuid4

from .store import VersionConflict, utcnow
from .provider import ProviderError
from .verification import assess_delivery, review_targets


PHASES = (
    ("S0", "想法与定题"), ("S1", "多体讨论"), ("S2", "建设方案"),
    ("S3", "多方评价"), ("S4", "需求规格"), ("S5", "需求确认"), ("DEV", "实现与交付"),
)
SEATS = ("product", "technology", "evidence", "challenger")
ROLE_LABELS = {
    "product": "产品与用户", "technology": "技术与可行性", "evidence": "证据与资源",
    "challenger": "独立质疑者", "recorder": "记录与整合", "user": "用户与验收",
}
EVALUATORS = (
    ("product", "价值、范围和资源分配", "balanced"),
    ("user", "真实使用场景、需求覆盖和可验收性", "balanced"),
    ("technology", "技术可行性、依赖约束和实施风险", "strong"),
)
EVALUATION_DIMENSIONS = ("价值", "可行性", "资源", "风险", "可验证性")
NODE_LABELS = {
    "N01": "整理议题与生成任务", "N02": "定题确认", "N03": "冻结简报并派单",
    "N04": "四路独立提案", "N05": "归类与汇总", "N06": "结构化审阅与表态",
    "N07": "反例与失败情境", "N08": "分歧分流", "N09": "人工取舍",
    "N10": "组合修订", "N11": "讨论门禁", "N12": "建设方案", "N13": "多方评价",
    "N14": "需求规格", "N15": "基线签收", "DEV-C": "实现计划", "DEV-T": "模拟测试",
    "DEV-R": "模拟评审", "DEV-A": "交付验收",
}
MAX_ROUNDS = 3
MIN_SUPPORT = 3
MAX_PLAN_REVISIONS = 2
TERMINAL = {"completed", "cancelled"}
AUTOMATION_ACTIONS = {"run_auto", "run_guided", "resume_automation"}
LOGGER = logging.getLogger(__name__)


class WorkflowError(Exception):
    def __init__(self, message, status=400, code="invalid_action"):
        super().__init__(message)
        self.status = status
        self.code = code


class InvalidOutput(Exception):
    """A provider returned unusable structured data."""


class StepFailure(Exception):
    """One or more model attempts could not complete a workflow step."""


def required_text(value, name, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise InvalidOutput(f"缺少有效字段 {name}")
    return value.strip()


def text_items(value, name, minimum=0, maximum=20):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise InvalidOutput(f"字段 {name} 的条目数无效")
    return [required_text(item, name) for item in value]


def numbered(prefix, items):
    return [{"id": f"{prefix}-{index}", **item} for index, item in enumerate(items, 1)]


def model_usage(value):
    value = value if isinstance(value, dict) else {}

    def integer(key, alternate):
        raw = value.get(key, value.get(alternate))
        return raw if type(raw) is int and raw >= 0 else None

    input_tokens = integer("prompt_tokens", "input_tokens")
    output_tokens = integer("completion_tokens", "output_tokens")
    total = integer("total_tokens", "total_tokens")
    if total is None and input_tokens is not None and output_tokens is not None:
        total = input_tokens + output_tokens
    cost = value.get("estimated_cost_usd")
    return {
        "input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total,
        "estimated_cost_usd": cost if type(cost) in (float, int) and math.isfinite(cost) and cost >= 0 else None,
        "source": str(value.get("source", "unknown"))[:40],
        "billed": value.get("billed") if type(value.get("billed")) is bool else None,
    }


class WorkflowEngine:
    def __init__(self, store, provider):
        self.store = store
        self.provider = provider
        self._registry_guard = Lock()
        self._run_locks = {}
        self._automation_guard = Lock()
        self._pause_requests = set()
        self._recover_incomplete_steps()

    def _recover_incomplete_steps(self):
        for state in self.store.list_runs():
            if state["status"] != "running" and not state.get("automatic_active"):
                continue
            if state.get("automatic_active"):
                state["resume_mode"] = state.get("automation_mode")
            state["automatic_active"] = False
            if state["status"] != "running":
                self.store.append(state, "automation.interrupted", "自动推进中断，可从当前节点继续")
                continue
            self._interrupt_node(state, "运行服务中断，可重试当前节点。")
            self.store.append(state, "step.interrupted", "检测到未完成的节点")

    @staticmethod
    def _interrupt_node(state, message):
        for attempt in state["attempts"]:
            if attempt["status"] == "running":
                attempt.update(status="failed", finished_at=utcnow(), error=message)
        state.update(status="failed", error=message)

    def _lock(self, run_id):
        with self._registry_guard:
            return self._run_locks.setdefault(run_id, Lock())

    def list_runs(self):
        keys = ("id", "title", "idea", "version", "stage", "node", "status", "created_at", "updated_at")
        states = self.store.list_runs()
        with self._automation_guard:
            return [{**{key: state[key] for key in keys},
                     "automatic_active": bool(state.get("automatic_active")),
                     "pause_requested": self._automation_key(state) in self._pause_requests}
                    for state in states]

    def create_run(self, title, idea, input_mode="own"):
        if input_mode not in ("own", "assisted"):
            raise WorkflowError("请选择需求输入方式。", code="invalid_run")
        try:
            if input_mode == "assisted" and isinstance(idea, str) and not idea.strip():
                idea = (title or "").strip() or "请提出面向日常学习或协作的轻量软件需求，列出假设和适用场景。"
            idea = required_text(idea, "议题", 12000)
            title = required_text(title or idea[:40], "标题", 120)
        except InvalidOutput as exc:
            raise WorkflowError(str(exc), code="invalid_run") from None
        state = {
            "id": uuid4().hex[:12], "title": title, "idea": idea, "version": 0, "created_at": utcnow(),
            "stage": "S0", "node": "N01", "status": "ready", "waiting": None, "error": None,
            "round": 1, "max_rounds": MAX_ROUNDS, "support_threshold": MIN_SUPPORT / len(SEATS),
            "input_mode": input_mode,
            "artifacts": [], "proposals": [], "claims": [], "stances": [], "objections": [], "gates": [],
            "attempts": [], "decisions": [], "candidates": [], "proposal_release": False,
        }
        self.store.append(state, "run.created", "新建工作流", {"to_node": "N01", "status": "ready"})
        return self.get_run(state["id"])

    def get_run(self, run_id, at=None):
        state = self.store.get(run_id, at=at)
        if state is None:
            raise WorkflowError("没有找到运行或历史版本。", 404, "not_found")
        current = next(index for index, item in enumerate(PHASES) if item[0] == state["stage"])
        phases = []
        for index, (phase, name) in enumerate(PHASES):
            if index < current or state["status"] == "completed":
                status = "completed"
            elif index == current:
                status = state["status"]
            else:
                status = "pending"
            phases.append({"id": phase, "label": name, "status": status})
        state["phases"] = phases
        state["events"] = self.store.events(run_id, through=state["version"])
        state["replay"] = at is not None
        if at is None:
            state["max_rounds"] = max(MAX_ROUNDS, state["round"])
            state["support_threshold"] = MIN_SUPPORT / len(SEATS)
        with self._automation_guard:
            state["pause_requested"] = at is None and self._automation_key(state) in self._pause_requests
        if at is not None:
            state["allowed_actions"] = []
        elif state.get("automatic_active"):
            state["allowed_actions"] = [] if state["pause_requested"] or state["status"] in TERMINAL else ["pause_after_step"]
        else:
            state["allowed_actions"] = self._allowed(state)
        if "run_auto" in state["allowed_actions"] and not self._review_checkpoint(state):
            state["allowed_actions"].insert(0, "run_guided")
        state["usage"] = self._total_usage(state["attempts"])
        state["node_label"] = NODE_LABELS[state["node"]]
        report = self._latest(state, "feasibility")
        if state["node"] == "DEV-A" and (report or at is None):
            # Older archives can be inspected without changing their version or sign-off.
            state["feasibility"] = report["content"] if report else assess_delivery(state)
            state["feasibility_origin"] = "recorded" if report else "retrospective"
        return {key: value for key, value in state.items() if not key.startswith("_")}

    def _total_usage(self, attempts):
        entries = [a["usage"] for a in attempts if "usage" in a]
        totals = {}
        for field in ("input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd"):
            known = [entry[field] for entry in entries if entry[field] is not None]
            totals[field] = (sum(known) if known else None) if attempts else 0
        return {
            **totals, "calls": len(attempts),
            "partial": len(entries) != len(attempts)
            or any(entry["total_tokens"] is None or entry["estimated_cost_usd"] is None for entry in entries),
            "billed_calls": sum(entry["billed"] is True for entry in entries),
        }

    def _allowed(self, state):
        status, node = state["status"], state["node"]
        if status in TERMINAL or status == "running":
            return []
        continuation = ["resume_automation"] if state.get("resume_mode") in ("guided", "auto") else []
        if status == "paused":
            return [*continuation, "resume", "cancel"]
        if status == "failed":
            return [*continuation, "retry", "cancel"]
        if status == "waiting_human":
            actions = [*continuation, "delegate", "run_auto", "return", "pause", "cancel"]
            if node == "N15":
                return ["approve", "edit_requirement", *actions]
            return actions if node == "N11" else ["approve", *actions]
        if status == "blocked":
            choices = ["return", "pause", "cancel"]
            if node == "N08" and any(self._open_nonvalue(objection) for objection in state["objections"]):
                choices[:0] = ["resolve_objection", "delegate", "run_auto"]
            elif node == "N11" and state["round"] < MAX_ROUNDS:
                choices[:0] = ["retry", "run_auto"]
            if self._legacy_gate(state):
                choices.insert(0, "advance")
                if "run_auto" not in choices:
                    choices.insert(1, "run_auto")
            if node == "N13" and state.get("_plan_revisions", 0) < MAX_PLAN_REVISIONS:
                choices.insert(0, "run_auto")
            if node == "DEV-A" and state.get("_delivery_revisions", 0) < 1:
                choices.insert(0, "run_auto")
            return [*continuation, *choices]
        return [*continuation, "advance", "run_auto", "pause", "cancel"]

    @staticmethod
    def _legacy_gate(state):
        gate = next((gate for gate in reversed(state["gates"]) if gate["id"] == "G1"), {})
        return state["status"] == "blocked" and state["node"] == "N11" and gate.get("threshold") == 0.8

    @staticmethod
    def _review_checkpoint(state):
        return state["status"] == "waiting_human" and state["node"] in ("N11", "N15")

    @staticmethod
    def _open_nonvalue(objection):
        return objection["status"] == "open" and objection["type"] != "value"

    @staticmethod
    def _validate_command(run_id, action, expected_version, note, command_id):
        if not isinstance(run_id, str):
            raise WorkflowError("没有找到运行。", 404, "not_found")
        if not isinstance(action, str) or type(expected_version) is not int or expected_version < 1:
            raise WorkflowError("必须提交操作及当前快照版本。", code="invalid_command")
        if not isinstance(note, str) or len(note) > 4000:
            raise WorkflowError("操作说明需为 4000 字以内的文字。", code="invalid_command")
        if command_id is not None and (
            not isinstance(command_id, str) or not command_id or len(command_id) > 120
        ):
            raise WorkflowError("命令标识格式无效。", code="invalid_command")

    def command_recorded(self, run_id, command_id, action):
        receipt = self.store.receipt(run_id, command_id) if command_id is not None else None
        if receipt is not None and receipt != action:
            raise WorkflowError("命令标识已被使用。", 409, "duplicate_command")
        return receipt == action

    def _check_command(self, state, action, expected_version):
        if state.get("automatic_active"):
            raise WorkflowError("这条运行正在自动推进。", 409, "automation_active")
        if expected_version != state["version"]:
            raise WorkflowError("快照版本已变化，请刷新后再次操作。", 409, "stale_version")
        choosing = action == "select_candidate" and state["node"] == "N11" and state["status"] == "waiting_human"
        allowed = self._allowed(state)
        guided = action == "run_guided" and "run_auto" in allowed and not self._review_checkpoint(state)
        if action not in allowed and not (choosing or guided):
            raise WorkflowError("当前状态不接受该操作。", 409, "transition_denied")

    def command(self, run_id, action, expected_version, note="", objection_id=None, command_id=None,
                candidate_id=None, requirement_edit=None):
        self._validate_command(run_id, action, expected_version, note, command_id)
        lock = self._lock(run_id)
        if not lock.acquire(blocking=False):
            if self.command_recorded(run_id, command_id, action):
                return self.get_run(run_id)
            state = self.store.get(run_id)
            if state is None:
                raise WorkflowError("没有找到运行。", 404, "not_found")
            self._check_command(state, action, expected_version)
            raise WorkflowError("这条运行正在处理另一个操作。", 409, "run_busy")
        try:
            state = self.store.get(run_id)
            if state is None:
                raise WorkflowError("没有找到运行。", 404, "not_found")
            if self.command_recorded(run_id, command_id, action):
                return self.get_run(run_id)
            self._check_command(state, action, expected_version)
            self._apply(state, action, note.strip(), objection_id, command_id, candidate_id, requirement_edit)
            return self.get_run(run_id)
        except VersionConflict:
            raise WorkflowError("快照版本已变化，请刷新后再次操作。", 409, "stale_version") from None
        finally:
            lock.release()

    def start_automation(self, run_id, action, expected_version, command_id=None):
        """Durably admit background work. The HTTP service owns its worker pool."""
        self._validate_command(run_id, action, expected_version, "", command_id)
        if action not in AUTOMATION_ACTIONS:
            raise WorkflowError("只支持在后台连续推进。")
        lock = self._lock(run_id)
        if not lock.acquire(blocking=False):
            if self.command_recorded(run_id, command_id, action):
                return self.get_run(run_id), False
            raise WorkflowError("这条运行正在处理另一个操作。", 409, "run_busy")
        try:
            state = self.store.get(run_id)
            if state is None:
                raise WorkflowError("没有找到运行。", 404, "not_found")
            if self.command_recorded(run_id, command_id, action):
                return self.get_run(run_id), False
            self._check_command(state, action, expected_version)
            receipt = {"command_id": command_id, "action": action}
            self._begin_automation(state, receipt, action)
            return self.get_run(run_id), True
        except VersionConflict:
            raise WorkflowError("快照版本已变化，请刷新后再次操作。", 409, "stale_version") from None
        finally:
            lock.release()

    def execute_automation(self, run_id, started_version):
        with self._lock(run_id):
            state = self.store.get(run_id)
            if state and state.get("automatic_active") and state.get("automation_started_version") == started_version:
                self._execute_automation(state)

    @staticmethod
    def _automation_key(state):
        return state["id"], state.get("automation_started_version")

    def request_pause(self, run_id, started_version):
        """Stop after the current node, without blocking or writing its in-flight snapshot."""
        if type(started_version) is not int or started_version < 1:
            raise WorkflowError("请提供本次自动推进的起始版本。", code="invalid_version")
        with self._automation_guard:
            state = self.store.get(run_id)
            if state is None:
                raise WorkflowError("没有找到运行。", 404, "not_found")
            if state.get("automation_started_version") != started_version:
                raise WorkflowError("自动推进轮次已变化，请刷新后再操作。", 409, "stale_automation")
            if state.get("automatic_active") and state["status"] not in TERMINAL:
                self._pause_requests.add((run_id, started_version))
            elif state["status"] != "paused" or not state.get("resume_mode"):
                raise WorkflowError("当前没有可暂停的自动推进。", 409, "automation_inactive")
        return self.get_run(run_id)

    def _apply(self, state, action, note, objection_id, command_id, candidate_id=None, requirement_edit=None):
        receipt = {"command_id": command_id, "action": action}
        if action in AUTOMATION_ACTIONS:
            self._begin_automation(state, receipt, action)
            self._execute_automation(state)
            return
        if action not in {"pause", "resume"}:
            state.pop("resume_mode", None)
        if action in {"advance", "retry"}:
            self._advance(state, receipt, repeat_discussion=action == "retry" and state["status"] == "blocked")
        elif action == "delegate":
            self._delegate(state, receipt)
        elif action == "select_candidate":
            self._select_candidate(state, candidate_id, note, receipt)
        elif action == "edit_requirement":
            self._edit_requirement(state, requirement_edit, receipt)
        elif action == "pause":
            state["_paused_status"] = state["status"]
            state["status"] = "paused"
            self.store.append(state, "run.paused", "暂停后续派发", {"note": note}, **receipt)
        elif action == "resume":
            state["status"] = state.pop("_paused_status", "ready")
            self.store.append(state, "run.resumed", "恢复原有状态", {"status": state["status"]}, **receipt)
        elif action == "cancel":
            state.update(status="cancelled", waiting=None)
            self.store.append(state, "run.cancelled", "运行已结束", {"note": note}, **receipt)
        elif action == "approve":
            self._approve(state, note, receipt)
        elif action == "return":
            self._return(state, note, receipt)
        elif action == "resolve_objection":
            self._resolve_objection(state, objection_id, note, receipt)

    def _advance(self, state, receipt=None, repeat_discussion=False):
        if repeat_discussion:
            self._reopen_discussion(state)
        state.update(status="running", error=None)
        self.store.append(state, "node.started", f"开始{NODE_LABELS[state['node']]}", **(receipt or {}))
        try:
            self._run_node(state)
        except (StepFailure, InvalidOutput) as exc:
            state.update(status="failed", error=str(exc))
            self.store.append(state, "node.failed", "当前节点未完成", {"reason": state["error"]})

    def _begin_automation(self, state, receipt, action):
        previous_mode = state.pop("resume_mode", None)
        mode = "guided" if action == "run_guided" else "auto"
        if action == "resume_automation":
            mode = previous_mode
        if state["status"] == "paused":
            state["status"] = state.pop("_paused_status", "ready")
        state.update(automatic_active=True, automation_mode=mode, automation_started_version=state["version"] + 1)
        self.store.append(state, "automation.started", "交给 AI 持续推进", {"mode": mode}, **receipt)

    def _execute_automation(self, state):
        key = self._automation_key(state)
        guided = state["automation_mode"] == "guided"
        retry_failed_node = state["status"] == "failed"
        interrupted = False
        try:
            for _ in range(60):
                with self._automation_guard:
                    if key in self._pause_requests:
                        break
                if retry_failed_node:
                    self._advance(state)
                    retry_failed_node = False
                    continue
                if guided and self._review_checkpoint(state):
                    break
                actions = self._allowed(state)
                if "advance" in actions:
                    self._advance(state)
                elif "delegate" in actions:
                    self._delegate(state, {})
                elif state["status"] == "blocked" and "retry" in actions:
                    self._advance(state, repeat_discussion=True)
                elif state["status"] == "blocked" and state["node"] == "N13" and "run_auto" in actions:
                    self._return(state, "根据评审反馈修订建设方案。", {}, actor="AI 自动推进")
                elif state["status"] == "blocked" and state["node"] == "DEV-A" and "run_auto" in actions:
                    self._return(state, "根据交付检查结果修订。", {}, actor="AI 自动推进")
                else:
                    break
        except Exception as exc:
            LOGGER.error("Automation %s interrupted: %s", state["id"], type(exc).__name__)
            # Recover the exact last committed state if a node threw after mutating its in-memory copy.
            committed = self.store.get(state["id"])
            if not committed or self._automation_key(committed) != key:
                raise
            state = committed
            interrupted = True
            state["error"] = "自动推进遇到意外错误，可从上一个已保存的状态继续。"
            if state["status"] == "running":
                self._interrupt_node(state, state["error"])

        with self._automation_guard:
            natural_checkpoint = guided and self._review_checkpoint(state) and not interrupted
            pause = key in self._pause_requests and state["status"] not in TERMINAL and not natural_checkpoint
            self._pause_requests.discard(key)
            state["automatic_active"] = False
            if pause:
                state["_paused_status"] = state["status"]
                state["status"] = "paused"
            if pause or (state["status"] not in TERMINAL and (interrupted or state["status"] == "failed")):
                state["resume_mode"] = state["automation_mode"]
            event = ("automation.finished", "连续推进已结束")
            if pause:
                event = ("automation.paused", "按请求在节点结束后暂停")
            elif interrupted:
                event = ("automation.interrupted", "自动推进异常中断")
            self.store.append(state, *event, {
                "status": state["status"], "node": state["node"], "mode": state["automation_mode"],
            })

    def _move(self, state, stage, node, status="ready", waiting=None, title=None, details=None, event_type="node.completed", **receipt):
        before = {"stage": state["stage"], "node": state["node"], "status": state["status"]}
        state.pop("_seat_checkpoints", None)
        state.update(stage=stage, node=node, status=status, waiting=waiting, error=None)
        self.store.append(
            state, event_type, title or f"进入{NODE_LABELS[node]}",
            {**(details or {}), "before": before, "after": {"stage": stage, "node": node, "status": status}},
            **receipt,
        )

    def _artifact(self, state, kind, title, data, node=None):
        artifact = {
            "id": f"A-{len(state['artifacts']) + 1}", "kind": kind, "title": title, "content": data,
            "node": node or state["node"], "version": state["version"] + 1, "created_at": utcnow(),
        }
        state["artifacts"].append(artifact)
        return artifact

    @staticmethod
    def _latest(state, kind):
        return next((artifact for artifact in reversed(state["artifacts"]) if artifact["kind"] == kind), None)

    @staticmethod
    def _gate(state, gate_id, checks):
        result = {"id": gate_id, "passed": all(passed for _, passed in checks), "node": state["node"],
                  "round": state["round"], "checks": [{"label": key, "passed": passed} for key, passed in checks]}
        state["gates"].append(result)
        return result

    def _invoke(self, state, jobs, validate=None, optional_roles=()):
        """Retry only failed calls and preserve the successful responses."""
        outputs = [None] * len(jobs)
        pending = []
        keys = {}
        # Only fully validated parallel replies are reusable. Discard them at each transition.
        cache = state.setdefault("_seat_checkpoints", {}) if len(jobs) > 1 and validate else None
        for index, job in enumerate(jobs):
            if cache is not None:
                signature = json.dumps([state["node"], state["round"], job], ensure_ascii=False, sort_keys=True)
                keys[index] = hashlib.sha256(signature.encode()).hexdigest()
                checkpoint = cache.get(keys[index])
                if checkpoint:
                    outputs[index] = deepcopy(checkpoint["result"])
                    self.store.append(state, "agent.reused", f"沿用{ROLE_LABELS[job[0]]}已完成的结果", {
                        "role": job[0], "attempt_id": checkpoint["attempt_id"], "kind": job[2]["kind"],
                    })
                    continue
            pending.append((index, job))
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            for retry in range(2):
                dispatched = {}
                for index, (role, instruction, payload, tier) in pending:
                    effective_tier = "balanced" if retry and role == "challenger" else tier
                    result_hint = "" if not retry else " 上次输出未通过校验，请严格遵守字段和引用编号，保持简短。"
                    attempt = {
                        "id": f"T-{len(state['attempts']) + 1}", "role": role, "node": state["node"],
                        "status": "running", "model": None, "tier": effective_tier, "started_at": utcnow(),
                        "task_ids": payload.get("task_ids", []), "retry": retry,
                    }
                    state["attempts"].append(attempt)
                    self.store.append(state, "agent.started", f"派发给{ROLE_LABELS[role]}", {
                        "attempt_id": attempt["id"], "role": role, "tier": effective_tier,
                        "kind": payload["kind"], "task_ids": attempt["task_ids"], "retry": retry,
                    })
                    future = pool.submit(self.provider.generate, role, instruction + result_hint, deepcopy(payload), effective_tier)
                    dispatched[future] = (index, attempt)
                pending = []
                for future in as_completed(dispatched):
                    index, attempt = dispatched[future]
                    role = attempt["role"]
                    result = None
                    try:
                        result = future.result()
                        if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
                            raise InvalidOutput("模型未返回结构化结果")
                        model = required_text(result.get("model"), "模型名称", 120)
                        data = validate(role, result["data"]) if validate else result["data"]
                    except Exception as exc:
                        if isinstance(exc, (InvalidOutput, ProviderError)):
                            reason = str(exc)
                        else:
                            reason = "模型调用异常"
                        attempt.update(status="failed", finished_at=utcnow(), error=reason)
                        usage = getattr(exc, "usage", None)
                        if usage is None and isinstance(result, dict):
                            usage = result.get("usage")
                        if usage is not None:
                            attempt["usage"] = model_usage(usage)
                        retryable = isinstance(exc, InvalidOutput) or getattr(exc, "retryable", False)
                        fallback_tier = role == "challenger" and getattr(exc, "status", None) in {400, 422}
                        if not retry and (retryable or fallback_tier):
                            pending.append((index, jobs[index]))
                        self.store.append(state, "agent.failed", f"{ROLE_LABELS[role]}调用失败", {
                            "attempt_id": attempt["id"], "role": role, "reason": reason,
                            "usage": attempt.get("usage"), "retrying": any(entry[0] == index for entry in pending),
                        })
                        continue
                    attempt.update(status="completed", model=model, finished_at=utcnow(), usage=model_usage(result.get("usage")))
                    outputs[index] = data
                    if cache is not None:
                        cache[keys[index]] = {"result": data, "attempt_id": attempt["id"]}
                    self.store.append(state, "agent.completed", f"{ROLE_LABELS[role]}已返回", {
                        "attempt_id": attempt["id"], "role": role, "model": model, "usage": attempt["usage"],
                        "content_visible": False, "retry": retry,
                    })
                if not pending:
                    break
        missing = [job[0] for job, result in zip(jobs, outputs) if result is None]
        required = [ROLE_LABELS[role] for role in missing if role not in optional_roles]
        if required:
            raise StepFailure(f"{'、'.join(required)}未完成，可在运行记录查看原因并重试。")
        for role in missing:
            self.store.append(state, "agent.degraded", f"{ROLE_LABELS[role]}缺席，本轮按实际结果继续", {
                "role": role, "kind": next(job[2]["kind"] for job in jobs if job[0] == role),
            })
        return outputs

    def _call(self, state, role, kind, instruction, payload, tier="balanced", validate=None, optional=False):
        return self._invoke(
            state, [(role, instruction, {"kind": kind, **payload}, tier)], validate,
            optional_roles=(role,) if optional else (),
        )[0]

    def _run_node(self, state):
        handlers = {
            "N01": self._brief, "N03": self._freeze, "N04": self._propose, "N05": self._cluster,
            "N06": self._critique, "N07": self._counterexamples, "N08": self._route, "N10": self._synthesize,
            "N11": self._check_consensus, "N12": self._plan, "N13": self._evaluate, "N14": self._requirements,
            "DEV-C": self._implementation, "DEV-T": self._testing, "DEV-R": self._review,
        }
        handlers[state["node"]](state)

    def _brief(self, state):
        raw = self._call(
            state, "product", "brief", "提炼目标、硬约束与假设。用户没有提供的限制不要当成硬约束，列为待验证假设。"
            "按依赖生成任务图，分配角色并判断难度。保留用户明确写出的需求。",
            {"idea": state["idea"], "title": state["title"], "seats": list(SEATS),
             "clarification": state.get("_brief_feedback", "")},
        )
        brief = {
            "summary": required_text(raw.get("summary"), "summary"),
            "goals": text_items(raw.get("goals"), "goals", 1),
            "constraints": text_items(raw.get("constraints"), "constraints"),
            "assumptions": text_items(raw.get("assumptions"), "assumptions"),
            "tasks": self._task_graph(raw.get("tasks")),
        }
        state["work_plan"] = brief["tasks"]
        artifact = self._artifact(state, "brief", "议题简报与任务拆解", brief)
        self._gate(state, "G0", [("议题和目标明确", True), ("约束、假设和任务依赖已登记", True)])
        self._move(state, "S0", "N02", "waiting_human", waiting={
            "id": "HITL-1", "title": "查看 AI 整理的议题", "description": "可确认、退回补充，也可交给 AI 继续。",
            "artifact_id": artifact["id"],
        })

    @staticmethod
    def _task_graph(raw):
        if not isinstance(raw, list) or not 1 <= len(raw) <= 20 or not all(isinstance(item, dict) for item in raw):
            raise InvalidOutput("任务图需要包含 1 至 20 个结构化任务")
        tiers = {"low": "economy", "medium": "balanced", "high": "strong"}
        tasks = []
        for item in raw:
            role, difficulty = item.get("role"), item.get("difficulty")
            if not isinstance(role, str) or role not in SEATS or not isinstance(difficulty, str) or difficulty not in tiers:
                raise InvalidOutput("任务的角色或难度无效")
            tasks.append({
                "id": required_text(item.get("id"), "task.id", 80),
                "title": required_text(item.get("title"), "task.title", 220),
                "role": role, "difficulty": difficulty, "tier": tiers[difficulty],
                "depends_on": text_items(item.get("depends_on"), "depends_on"),
            })
        dependencies = {item["id"]: set(item["depends_on"]) for item in tasks}
        if len(dependencies) != len(tasks) or any(not refs <= dependencies.keys() for refs in dependencies.values()):
            raise InvalidOutput("任务标识重复或引用了未知依赖")
        done = set()
        while len(done) < len(tasks):
            ready = {key for key, deps in dependencies.items() if key not in done and deps <= done}
            if not ready:
                raise InvalidOutput("任务图存在环形依赖")
            done.update(ready)
        return tasks

    def _freeze(self, state):
        draft = self._latest(state, "brief")
        self._artifact(state, "brief_baseline", "已冻结的议题简报", {**draft["content"], "source_id": draft["id"]})
        self._move(state, "S1", "N04", title="冻结简报，准备四席独立提案", details={"seats": list(SEATS)})

    def _propose(self, state):
        brief = self._latest(state, "brief_baseline")
        tier_order = ("economy", "balanced", "strong")
        jobs = []
        for role in SEATS:
            tasks = [item for item in brief["content"]["tasks"] if item["role"] == role]
            tier = max((item["tier"] for item in tasks), key=tier_order.index, default="balanced")
            payload = {"kind": "proposal", "brief": brief["content"], "brief_version": brief["version"],
                       "task_ids": [item["id"] for item in tasks]}
            jobs.append((role, "独立提出本角色观点，说明主张、依据与风险。", payload, tier))
        def validate(role, draft):
            return {
                "role": role, **{field: required_text(draft.get(field), field) for field in ("title", "summary", "rationale", "risk")},
            }
        drafts = self._invoke(state, jobs, validate, optional_roles=("challenger",))
        proposals = [draft for draft in drafts if draft is not None]
        state["proposals"] = numbered("P", proposals)
        state["proposal_release"] = True
        self._artifact(state, "proposals", "独立提案", {"items": deepcopy(state["proposals"]), "brief_id": brief["id"]})
        self._move(state, "S1", "N05", title=f"统一公开 {len(proposals)} 份独立提案", event_type="proposals.released")

    def _cluster(self, state):
        raw = self._call(state, "recorder", "cluster", "对已公开提案归类，每条观点标注全部来源提案标识。", {
            "proposals": deepcopy(state["proposals"]), "goal": self._latest(state, "brief_baseline")["content"]["summary"],
        }, "economy")
        claims = raw.get("claims")
        if not isinstance(claims, list) or not 1 <= len(claims) <= 24 or not all(isinstance(item, dict) for item in claims):
            raise InvalidOutput("观点归类结果无效")
        proposal_ids = {item["id"] for item in state["proposals"]}
        clean_claims = []
        for claim in claims:
            sources = text_items(claim.get("source_ids"), "source_ids", 1)
            if not set(sources) <= proposal_ids:
                raise InvalidOutput("观点引用了未知提案")
            clean_claims.append({"text": required_text(claim.get("text"), "claim.text"), "source_ids": sources})
        state["claims"] = numbered("C", clean_claims)
        self._artifact(state, "claim_pool", "结构化观点池", {"items": deepcopy(state["claims"])})
        self._move(state, "S1", "N06", title="登记观点及来源，开始交叉质询")

    def _critique(self, state):
        payload = {
            "kind": "critique", "round": state["round"],
            "claims": [{**item, "text": item["text"][:320]} for item in state["claims"]],
            "proposals": [{"id": item["id"], "title": item["title"][:120], "risk": item["risk"][:260]}
                          for item in state["proposals"]],
            "objections": [{"id": item["id"], "claim_id": item["claim_id"], "status": item["status"],
                            "summary": item["summary"][:180]} for item in state["objections"][-16:]],
            "decisions": [{"action": item["action"], "note": item["note"][:160]} for item in state["decisions"][-6:]],
        }
        jobs = [(role, "基于公开观点独立表态。最多给三条新的分歧；没有依据的风险请标为待验证。"
                 "每条分歧需绑定已有观点，只有会阻止当前方案继续的风险才标记阻塞。",
                 payload, "strong" if role == "challenger" else "balanced") for role in SEATS]
        known_claims = {item["id"] for item in state["claims"]}

        def validate(role, review):
            stance = review.get("stance")
            if stance not in ("support", "conditional", "oppose"):
                raise InvalidOutput("质询结果缺少明确立场")
            position = {
                "role": role, "stance": stance, "rationale": required_text(review.get("rationale"), "rationale"),
                "round": state["round"],
            }
            pending = review.get("objections")
            if not isinstance(pending, list) or len(pending) > 12 or not all(isinstance(item, dict) for item in pending):
                raise InvalidOutput("异议清单格式无效")
            clean = []
            for item in pending:
                kind, claim_id, blocking = item.get("type"), item.get("claim_id"), item.get("blocking")
                if (kind not in ("fact", "value", "tradeoff") or not isinstance(claim_id, str)
                        or claim_id not in known_claims or type(blocking) is not bool):
                    raise InvalidOutput("异议类型或来源观点无效")
                clean.append({
                    "type": kind, "claim_id": claim_id, "role": role, "blocking": blocking,
                    "summary": required_text(item.get("summary"), "objection.summary"),
                    "status": "open", "round": state["round"],
                })
            return position, clean

        reviews = self._invoke(state, jobs, validate, optional_roles=("challenger",))
        objections = deepcopy(state["objections"])
        stances = []
        for result in reviews:
            if result is None:
                continue
            position, pending = result
            stances.append(position)
            for item in pending:
                if not any(ob["claim_id"] == item["claim_id"] and ob["summary"] == item["summary"] for ob in objections):
                    objections.append({"id": f"O-{len(objections) + 1}", **item})
        state.update(stances=stances, objections=objections)
        self._artifact(state, "review_round", f"第 {state['round']} 轮表态与分歧", {
            "stances": deepcopy(stances), "objections": deepcopy(objections),
        })
        self._move(state, "S1", "N07", title="公开本轮质询与各席位表态")

    def _counterexamples(self, state):
        challenger = next((item for item in state["stances"] if item["role"] == "challenger"), None)
        self._artifact(state, "challenge", "独立质疑与反例", {
            "review": deepcopy(challenger),
            "objection_ids": [item["id"] for item in state["objections"] if item["role"] == "challenger"],
            "proposal_risks": [{"source_id": item["id"], "risk": item["risk"]} for item in state["proposals"]],
            "coverage": "已记录质疑席立场" if challenger else "质疑席暂缺，保留现有提案的风险，交由下一阶段复核",
        })
        self._move(state, "S1", "N08", title="按分歧类型安排处理路径")

    @staticmethod
    def _blocking(state):
        return [item for item in state["objections"] if item["status"] == "open" and item["blocking"]]

    def _route(self, state):
        blocking = self._blocking(state)
        value = next((item for item in blocking if item["type"] == "value"), None)
        if value:
            self._move(state, "S1", "N09", "waiting_human", waiting={
                "id": "HITL-2", "title": "价值取舍待处理", "description": value["summary"], "objection_id": value["id"],
            }, title="价值分歧等待人工决定")
        elif blocking:
            self._move(state, "S1", "N08", "blocked", title="等待补证或权衡依据", details={
                "objection_ids": [item["id"] for item in blocking],
            })
        else:
            self._move(state, "S1", "N10", title="关键分歧已处理，形成可比较方向")

    def _synthesize(self, state):
        proposals = state["proposals"]
        source_ids = {item["id"] for item in proposals}
        candidates = [{"id": item["id"], "title": item["title"], "summary": item["summary"],
                       "tradeoff": item["risk"], "sources": [item["id"]]} for item in proposals[:3]]
        recommended = candidates[0]["id"] if candidates else None
        if state.get("input_mode") == "assisted":
            def validate(_role, data):
                raw_options = data.get("options")
                if not isinstance(raw_options, list) or not 2 <= len(raw_options) <= 3 or not all(
                    isinstance(item, dict) for item in raw_options
                ):
                    raise InvalidOutput("需要生成 2 至 3 个可比较选项")
                options = []
                for index, raw in enumerate(raw_options, 1):
                    sources = text_items(raw.get("source_ids"), "source_ids", 1)
                    if not set(sources) <= source_ids:
                        raise InvalidOutput("选项引用了未知提案")
                    options.append({"id": f"OPT-{index}", "sources": sources, **{
                        key: required_text(raw.get(key), key, limit)
                        for key, limit in (("title", 80), ("summary", 400), ("tradeoff", 300))
                    }})
                choice = data.get("recommended_index")
                if type(choice) is not int or not 1 <= choice <= len(options):
                    raise InvalidOutput("推荐选项编号超出范围")
                return options, options[choice - 1]["id"], required_text(data.get("reason"), "reason", 300)

            result = self._call(state, "recorder", "options", "用用户听得懂的话提供 2 至 3 个确实不同的方案。"
                                "比较交付价值与取舍，推荐最贴合输入的方案，保留实质分歧。", {
                "brief": self._latest(state, "brief_baseline")["content"]["summary"][:800],
                "proposals": [{"id": item["id"], "title": item["title"][:100], "summary": item["summary"][:500],
                               "risk": item["risk"][:300]} for item in proposals],
                "objections": [item["summary"][:200] for item in state["objections"][-12:]],
                "decisions": [item["note"][:200] for item in state["decisions"][-6:]],
            }, validate=validate, optional=True)
            if result:
                candidates, recommended, reason = result
                state["recommendation_reason"] = reason
            else:
                state["recommendation_reason"] = "综合推荐暂不可用，优先比较产品席提出的核心范围。"
        if len(candidates) < 2:
            raise InvalidOutput("目前能够比较的提案不足两份")
        state["candidates"] = candidates
        state["recommended_candidate_id"] = recommended
        self._artifact(state, "candidates", "候选方向与取舍记录", {
            "candidates": candidates, "decisions": deepcopy(state["decisions"]),
            "recommended_candidate_id": recommended, "recommendation_reason": state.get("recommendation_reason"),
            "unresolved": [item["id"] for item in state["objections"] if item["status"] != "resolved"],
        })
        self._move(state, "S1", "N11", title="候选方向已整理，执行 G1")

    def _check_consensus(self, state):
        stances = {item["role"]: item["stance"] for item in state["stances"] if item["round"] == state["round"]}
        support_count = sum(stances.get(role) == "support" for role in SEATS)
        conditional_count = sum(stances.get(role) == "conditional" for role in SEATS)
        eligible = support_count + conditional_count
        gate = self._gate(state, "G1", [
            ("至少三席已提交独立提案", state["proposal_release"] and len(state["proposals"]) >= MIN_SUPPORT),
            ("至少两个候选方向可比较", len(state["candidates"]) >= 2),
            ("没有尚未解决的阻塞异议", not self._blocking(state)),
            ("至少三席赞同或有条件赞同", eligible >= MIN_SUPPORT),
        ])
        gate.update(support_count=support_count, conditional_count=conditional_count, seat_count=len(SEATS),
                    min_support=MIN_SUPPORT, threshold=MIN_SUPPORT / len(SEATS))
        if gate["passed"]:
            if state.get("input_mode") == "assisted":
                self._move(state, "S1", "N11", "waiting_human", waiting={
                    "id": "CHOICE", "title": "选一个建设方向", "description": "比较各方案的用途和取舍，也可以采用 AI 推荐。",
                }, title="可选择方案方向", details={"gate": gate}, event_type="gate.checked")
            else:
                self._move(state, "S2", "N12", title="G1 通过，进入建设方案", details={"gate": gate}, event_type="gate.checked")
        else:
            at_limit = state["round"] >= MAX_ROUNDS
            if at_limit:
                self._artifact(state, "conditional_result", "讨论上限与待决清单", {
                    "gate": gate, "blocking": self._blocking(state),
                    "resume_condition": "重新框定目标或补足证据后重新开始。",
                })
            self._move(state, "S1", "N11", "blocked", title="G1 未通过，保留待决项" if at_limit else "G1 未通过，可继续讨论",
                       details={"gate": gate}, event_type="gate.checked")

    def _plan(self, state):
        candidates = deepcopy(state["candidates"])
        chosen = next((item for item in candidates if item["id"] == state.get("selected_candidate_id")), None)
        conditions = list(dict.fromkeys([
            *(item["summary"] for item in state["objections"] if item["status"] != "resolved"),
            *(item["rationale"] for item in state["stances"] if item["stance"] in ("oppose", "conditional")),
        ]))
        raw = self._call(state, "recorder", "plan", "整理建设方案，说明范围、路径、资源、风险和验证方法。"
                         "如有已选方向，按它编写方案并遵守原始需求与硬约束。"
                         "对尚待验证的风险提出验证方式或缩小范围，不得假定已经解决。", {
            "brief": self._latest(state, "brief_baseline")["content"], "claims": deepcopy(state["claims"]),
            "candidates": candidates, "selected_candidate": chosen, "conditions": conditions,
            "revision_note": state.get("_revision_note", ""),
            "review_feedback": state.get("_review_feedback", []),
        }, "strong")
        plan = {field: required_text(raw.get(field), field) for field in ("title", "scope", "approach", "resources")}
        plan.update(id="PLAN-1", candidates=candidates, selected_candidate_id=chosen["id"] if chosen else None,
                    conditions=conditions, risks=text_items(raw.get("risks"), "risks", 1),
                    validation=text_items(raw.get("validation"), "validation", 1))
        self._artifact(state, "plan", "建设方案", plan)
        gate = self._gate(state, "G2", [("范围、路径和资源齐全", True), ("风险及验证方式已说明", True)])
        self._move(state, "S3", "N13", title="G2 通过，提交方案评价", details={"gate": gate}, event_type="gate.checked")

    def _evaluate(self, state):
        plan = self._latest(state, "plan")
        brief = self._latest(state, "brief_baseline")
        inputs = {
            "plan_id": plan["id"], "plan_version": plan["version"],
            "brief_id": brief["id"], "brief_version": brief["version"],
            "objection_ids": [objection["id"] for objection in state["objections"]],
        }
        payload = {
            "kind": "evaluation", "references": inputs, "dimensions": list(EVALUATION_DIMENSIONS),
            "plan": deepcopy(plan["content"]), "brief": deepcopy(brief["content"]),
            "objections": deepcopy(state["objections"]),
        }
        jobs = [(role, f"独立评价并重点检查{focus}。按 dimensions 逐项给 1–5 分，5 分最佳。"
                       "违反任一硬约束时，将 passed 设为 false 并在 constraint_violations 中逐项列出原因。",
                 payload, tier) for role, focus, tier in EVALUATORS]
        focus_by_role = {role: focus for role, focus, _tier in EVALUATORS}
        reviews = self._invoke(state, jobs, lambda role, raw: self._clean_evaluation(raw, role, focus_by_role[role], inputs))
        violations = list(dict.fromkeys(item for review in reviews for item in review["constraint_violations"]))
        passed_count = sum(review["passed"] for review in reviews)
        passed = passed_count >= 2 and not violations
        review_conditions = [review["reason"] for review in reviews if not review["passed"]]
        scores = [
            {"dimension": dimension, "score": round(sum(review["scores"][index]["score"] for review in reviews) / len(reviews), 2),
             "review_count": len(reviews)}
            for index, dimension in enumerate(EVALUATION_DIMENSIONS)
        ]
        evaluation = {
            "passed": passed, "reason": " / ".join(f"{ROLE_LABELS[review['role']]}：{review['reason']}" for review in reviews),
            "scores": scores, "score_scale": {"min": 1, "max": 5}, "reviews": reviews,
            "plan_id": plan["id"], "constraint_violations": violations, "conditions": review_conditions,
        }
        self._artifact(state, "evaluation", "独立评价与评分依据", evaluation)
        gate = self._gate(state, "G3", [
            ("至少两席同意推进，少数意见随规格保留", passed_count >= 2), ("无已登记的硬约束违反", not violations),
            ("无尚未解决的阻塞异议", not self._blocking(state)),
        ])
        if gate["passed"]:
            self._move(state, "S4", "N14", title="G3 通过，形成需求规格", details={"gate": gate}, event_type="gate.checked")
        else:
            self._move(state, "S3", "N13", "blocked", title="G3 未通过，等待退回方案", details={"gate": gate}, event_type="gate.checked")

    @staticmethod
    def _clean_evaluation(raw, role, focus, inputs):
        if type(raw.get("passed")) is not bool:
            raise InvalidOutput("评价结果缺少明确结论")
        scores = raw.get("scores")
        if not isinstance(scores, list) or len(scores) != len(EVALUATION_DIMENSIONS) or not all(isinstance(item, dict) for item in scores):
            raise InvalidOutput("评价结果缺少评分明细")
        clean_scores = {}
        for item in scores:
            score = item.get("score")
            if type(score) not in (int, float) or not 1 <= score <= 5:
                raise InvalidOutput("评价分数无效")
            dimension = required_text(item.get("dimension"), "dimension", 80)
            if dimension not in EVALUATION_DIMENSIONS or dimension in clean_scores:
                raise InvalidOutput("评价维度未知或重复")
            clean_scores[dimension] = score
        violations = text_items(raw.get("constraint_violations", []), "constraint_violations")
        return {
            "role": role, "focus": focus, "inputs": deepcopy(inputs),
            "verdict": raw["passed"], "passed": raw["passed"] and not violations,
            "reason": required_text(raw.get("reason"), "reason"),
            "scores": [{"dimension": dimension, "score": clean_scores[dimension]} for dimension in EVALUATION_DIMENSIONS],
            "constraint_violations": violations,
        }

    def _requirements(self, state):
        plan = self._latest(state, "plan")
        known = {item["id"] for item in state["claims"]} | {plan["id"], plan["content"]["id"]}
        evaluation = self._latest(state, "evaluation")["content"]
        conditions = list(dict.fromkeys(plan["content"].get("conditions", []) + evaluation.get("conditions", [])))

        def validate(_role, raw):
            rows = raw.get("requirements")
            if not isinstance(rows, list) or not 1 <= len(rows) <= 20 or not all(isinstance(item, dict) for item in rows):
                raise InvalidOutput("需求规格需要包含可核验的条目")
            clean = []
            for row in rows:
                source = required_text(row.get("source_id"), "source_id", 120)
                if source not in known:
                    raise InvalidOutput("需求引用了未知方案或观点")
                clean.append({"title": required_text(row.get("title"), "title", 240),
                              "acceptance": required_text(row.get("acceptance"), "acceptance"), "source_id": source})
            return clean

        previous = self._latest(state, "specification")
        previous_rows = previous["content"]["requirements"] if previous and previous["content"].get("plan_id") == plan["id"] else []
        clean = self._call(state, "recorder", "requirements", "将建设方案写为可测试的需求，每条注明验收标准和来源标识。"
                           "修订同一方案时以给定的上一版需求为基础，保留用户已明确的文字，按退回意见修改。"
                           "将待验证条件纳入验收与范围说明。", {
            "plan": deepcopy(plan["content"]), "claims": deepcopy(state["claims"]),
            "previous_requirements": previous_rows,
            "valid_source_ids": sorted(known), "conditions": conditions,
            "original_request": state["idea"], "brief": self._latest(state, "brief_baseline")["content"]["summary"],
            "targets": review_targets(state["idea"], self._latest(state, "brief_baseline")["content"]),
            "revision_note": state.get("_spec_feedback", ""),
        }, validate=validate)
        draft = self._artifact(state, "specification", "需求规格草案", {
            "requirements": numbered("REQ", clean), "plan_id": plan["id"], "conditions": conditions,
        })
        gate = self._gate(state, "G4", [("每条需求可追溯且可验收", True)])
        self._move(state, "S5", "N15", "waiting_human", waiting={
            "id": "HITL-3", "title": "查看需求定稿", "description": "可以确认当前版本、退回补充，也可以交给 AI 按校验结果定稿。",
            "artifact_id": draft["id"],
        }, title="G4 通过，等待最终需求确认", details={"gate": gate}, event_type="gate.checked")

    def _edit_requirement(self, state, edit, receipt):
        draft = self._latest(state, "specification")
        if not isinstance(edit, dict) or set(edit) != {"spec_id", "requirement_id", "title", "acceptance"}:
            raise WorkflowError("请提供草案编号、需求编号、需求描述和验收条件。")
        if not draft or edit["spec_id"] != draft["id"] or state["waiting"].get("artifact_id") != draft["id"]:
            raise WorkflowError("草案已经更新，请打开最新版本再修改。", 409, "stale_draft")
        content = deepcopy(draft["content"])
        row = next((r for r in content["requirements"] if r["id"] == edit["requirement_id"]), None)
        if row is None:
            raise WorkflowError("当前草案中没有这条需求。")
        try:
            title = required_text(edit["title"], "需求描述", 240)
            acceptance = required_text(edit["acceptance"], "验收条件")
        except InvalidOutput as exc:
            raise WorkflowError(str(exc)) from exc
        if (title, acceptance) == (row["title"], row["acceptance"]):
            raise WorkflowError("内容和当前草案相同。", code="no_change")
        row.update(title=title, acceptance=acceptance)
        content.update(previous_spec_id=draft["id"], edited_requirement_id=row["id"])
        updated = self._artifact(state, "specification", "人工修订的需求草案", content)
        decision = self._decision(state, "edit_requirement", f"修改 {row['id']}，等待确认。",
                                  previous_spec_id=draft["id"], artifact_id=updated["id"], requirement_id=row["id"])
        state["waiting"]["artifact_id"] = updated["id"]
        self.store.append(state, "human.requirement_edited", f"已修订 {row['id']}，等待签收", {"decision": decision}, **receipt)

    def _decision(self, state, action, note, **details):
        decision = {"id": f"D-{len(state['decisions']) + 1}", "node": state["node"], "action": action,
                    "note": note, "timestamp": utcnow(), "version": state["version"], "actor": "本地主持人", **details}
        state["decisions"].append(decision)
        return decision

    def _approve(self, state, note, receipt, actor="本地主持人"):
        node = state["node"]
        waiting = state["waiting"]
        if node == "DEV-A":
            assessment = assess_delivery(state)
            report = self._latest(state, "feasibility")
            if not report or report["content"] != assessment:
                report = self._artifact(state, "feasibility", "交付可行性检查", assessment)
            if assessment["verdict"] == "revise":
                self._move(state, "DEV", node, "blocked", title="交付检查发现缺口，等待修订",
                           details={"report_id": report["id"]}, event_type="delivery.blocked", **receipt)
                return
        automatic = actor == "AI 自动推进"
        default_value = node == "N09" and not note
        note = note or ("先推进已明确的核心范围，扩展需求留待验证。" if default_value else "确认当前版本与范围。")
        action = "delegate" if automatic else "approve"
        event = "decision.automatic" if automatic else "human.approved"
        decision = self._decision(state, action, note, actor=actor, artifact_id=waiting.get("artifact_id"),
                                  objection_id=waiting.get("objection_id"))
        details = {"decision": decision, "request_id": waiting["id"]}
        if node == "N02":
            self._move(state, "S0", "N03", title="议题已确认，可以开始讨论", details=details, event_type=event, **receipt)
        elif node == "N09":
            objection = next(item for item in state["objections"] if item["id"] == waiting["objection_id"])
            objection.update(status="deferred" if default_value else "resolved", resolution=note, decision_id=decision["id"])
            self._after_resolution(state, details, receipt)
        elif node == "N15":
            if self._blocking(state):
                raise WorkflowError("仍有阻塞异议，无法签收。", 409, "blocking_objection")
            spec = self._latest(state, "specification")
            baseline = self._artifact(state, "baseline", "AI 定稿的需求基线" if automatic else "已签收的需求基线", {
                **deepcopy(spec["content"]), "source_id": spec["id"], "confirmation": decision,
            })
            gate = self._gate(state, "G5", [("当前版本与范围已确认", True), ("无阻塞项", True)])
            self._move(state, "DEV", "DEV-C", title="G5 通过并冻结需求基线", details={
                **details, "gate": gate, "baseline_id": baseline["id"],
            }, event_type=event, **receipt)
        elif node == "DEV-A":
            self._artifact(state, "delivery_acceptance", "原型交付确认", {
                "confirmation": decision, "review_id": self._latest(state, "implementation_review")["id"], "simulated": True,
                "feasibility_id": report["id"], "verdict": assessment["verdict"],
            })
            self._move(state, "DEV", "DEV-A", "completed", title="原型交付已验收", details=details, event_type="run.completed", **receipt)

    def _select_candidate(self, state, candidate_id, note, receipt, actor="本地主持人"):
        chosen = next((item for item in state["candidates"] if item["id"] == candidate_id), None)
        if chosen is None:
            raise WorkflowError("请选择当前版本的方案。", code="invalid_candidate")
        state["selected_candidate_id"] = candidate_id
        decision = self._decision(state, "select_candidate", note or f"采用「{chosen.get('title', candidate_id)}」",
                                  actor=actor, candidate_id=candidate_id)
        self._move(state, "S2", "N12", title="建设方向已选定", details={"decision": decision}, event_type="decision.option", **receipt)

    def _delegate(self, state, receipt):
        if state["node"] == "N11":
            self._select_candidate(state, state["recommended_candidate_id"], state.get("recommendation_reason"),
                                   receipt, actor="AI 自动推进")
        elif state["node"] in {"N08", "N09"}:
            blockers = self._blocking(state)
            note = "先推进已明确的核心范围，相关争议保留为待验证条件，后续方案须交代处理方式。"
            decision = self._decision(state, "delegate", note, actor="AI 自动推进",
                                      objection_ids=[item["id"] for item in blockers])
            for item in blockers:
                item.update(status="deferred", resolution=note, decision_id=decision["id"])
            self._move(state, "S1", "N10", title="已保留待验证条件，继续比较方案",
                       details={"decision": decision}, event_type="decision.automatic", **receipt)
        else:
            notes = {"N02": "采用议题简报，保留其中尚待核实的假设。", "N15": "按规格校验结果定稿，保留待验证条件。",
                     "DEV-A": "按模拟交付检查结果归档。"}
            self._approve(state, notes[state["node"]], receipt, actor="AI 自动推进")

    def _resolve_objection(self, state, objection_id, note, receipt):
        objection = next((item for item in state["objections"] if item["id"] == objection_id), None)
        if objection is None or not self._open_nonvalue(objection):
            raise WorkflowError("请选择待处理的事实或权衡异议。", code="invalid_objection")
        action = "resolved" if note else "deferred"
        reason = note or "暂未提供处理依据，后续方案需验证此项。"
        decision = self._decision(state, "resolve_objection", reason, objection_id=objection_id)
        objection.update(status=action, resolution=reason, decision_id=decision["id"])
        self._after_resolution(state, {"decision": decision}, receipt)

    def _after_resolution(self, state, details, receipt):
        blocking = self._blocking(state)
        other_value = next((item for item in blocking if item["type"] == "value"), None)
        if other_value:
            self._move(state, "S1", "N09", "waiting_human", waiting={
                "id": "HITL-2", "title": "价值取舍待处理", "description": other_value["summary"],
                "objection_id": other_value["id"],
            }, title="已记录取舍，继续处理剩余价值分歧", details=details, event_type="objection.resolved", **receipt)
        elif blocking:
            self._move(state, "S1", "N08", "blocked", title="已记录处理依据，仍有阻塞异议",
                       details=details, event_type="objection.resolved", **receipt)
        elif state["round"] >= MAX_ROUNDS:
            self._move(state, "S1", "N10", title="已记录处理依据，准备比较候选方向",
                       details=details, event_type="objection.resolved", **receipt)
        else:
            self._reopen_discussion(state)
            self._move(state, "S1", "N06", title="依据新决定重新获取各席位立场",
                       details=details, event_type="objection.resolved", **receipt)

    @staticmethod
    def _reopen_discussion(state):
        state.update(stage="S1", node="N06", status="ready", round=state["round"] + 1, stances=[], waiting=None)

    def _return(self, state, note, receipt, actor="本地主持人"):
        node = state["node"]
        decision = self._decision(state, "return", note, actor=actor)
        state["_revision_note"] = note
        if node in ("N02", "N11"):
            state.update(proposals=[], claims=[], stances=[], objections=[], candidates=[], round=1,
                         work_plan=[], proposal_release=False, _brief_feedback=note, selected_candidate_id=None,
                         recommendation_reason=None, _plan_revisions=0, _review_feedback=[])
            stage, target = "S0", "N01"
        elif node == "N09" or node == "N08":
            if state["round"] >= MAX_ROUNDS:
                stage, target = "S1", "N11"
            else:
                self._reopen_discussion(state)
                stage, target = "S1", "N06"
        elif node == "N13":
            review = self._latest(state, "evaluation")["content"]
            state["_review_feedback"] = list(dict.fromkeys(review["constraint_violations"] + review.get("conditions", [])))
            state["_plan_revisions"] = state.get("_plan_revisions", 0) + 1
            stage, target = "S2", "N12"
        elif node == "N15":
            state["_spec_feedback"] = note
            stage, target = "S4", "N14"
        elif node == "DEV-A" and state["status"] == "blocked":
            report = self._latest(state, "feasibility")["content"]
            target = report["repair_node"]
            stage = {"N12": "S2", "N14": "S4", "DEV-R": "DEV", "DEV-C": "DEV"}[target]
            feedback = "\n".join([*report["feedback"], note])
            state["_spec_feedback"] = state["_revision_note"] = feedback
            state["_delivery_revisions"] = state.get("_delivery_revisions", 0) + 1 if actor == "AI 自动推进" else 0
        else:
            stage, target = "DEV", "DEV-C"
        self._move(state, stage, target, title=f"已退回{NODE_LABELS[target]}", details={"decision": decision},
                   event_type="human.returned", **receipt)

    def _implementation(self, state):
        baseline = self._latest(state, "baseline")
        tasks = [{"requirement_id": item["id"], "title": item["title"], "acceptance": item["acceptance"]}
                 for item in baseline["content"]["requirements"]]
        self._artifact(state, "implementation", "模拟实现交接", {"baseline_id": baseline["id"], "tasks": tasks, "simulated": True})
        self._move(state, "DEV", "DEV-T", title="已生成模拟实现交接单")

    def _testing(self, state):
        implementation = self._latest(state, "implementation")
        coverage = [{"requirement_id": item["requirement_id"], "check": "存在可检查的验收条件", "passed": bool(item["acceptance"])}
                    for item in implementation["content"]["tasks"]]
        self._artifact(state, "implementation_test", "模拟验收覆盖检查", {
            "implementation_id": implementation["id"], "checks": coverage, "simulated": True,
        })
        self._move(state, "DEV", "DEV-R", title="完成模拟覆盖检查")

    def _review(self, state):
        tests = self._latest(state, "implementation_test")
        baseline = self._latest(state, "baseline")
        targets = review_targets(state["idea"], self._latest(state, "brief_baseline")["content"])
        requirements = baseline["content"]["requirements"]
        requirement_ids = {item["id"] for item in requirements}

        def validate(_role, data):
            rows = data.get("findings")
            if not isinstance(rows, list) or len(rows) != len(targets) or not all(isinstance(r, dict) for r in rows):
                raise InvalidOutput("核验须覆盖原始请求、每项目标及硬约束")
            by_target = {required_text(r.get("target_id"), "target_id", 30): r for r in rows}
            findings = []
            for target in targets:
                row = by_target.get(target["id"], {})
                status = row.get("status")
                refs = text_items(row.get("requirement_ids"), "requirement_ids")
                if status not in ("covered", "uncertain", "gap") or not set(refs) <= requirement_ids or (status == "covered" and not refs):
                    raise InvalidOutput("需求核验缺少有效结论或引用了未知需求")
                findings.append({"target_id": target["id"], "text": target["text"], "status": status,
                                 "requirement_ids": list(dict.fromkeys(refs)), "reason": required_text(row.get("reason"), "reason")})
            return findings

        findings = self._call(state, "user", "alignment",
                             "独立核对已签收规格。逐条对照 targets，判断用户原话中的要求是否遗漏、验收条件能否验证目标。"
                             "covered 表示规格中有具体判据，引用对应需求编号；gap 表示明确遗漏或违反，说明怎样修订；"
                             "uncertain 表示需要试做或真实数据，写明验证方法。对每个 target_id 返回一项。",
                             {"targets": targets, "requirements": requirements}, validate=validate)
        self._artifact(state, "alignment", "用户验收席逐项目标核验", {
            "baseline_id": baseline["id"], "model": state["attempts"][-1]["model"], "findings": findings,
        })
        review = self._artifact(state, "implementation_review", "模拟交付评审", {
            "test_id": tests["id"], "baseline_id": baseline["id"],
            "scope": "需求和验收条件的关联检查", "simulated": True,
        })
        assessment = assess_delivery(state)
        report = self._artifact(state, "feasibility", "交付可行性检查", assessment)
        if assessment["verdict"] == "revise":
            self._move(state, "DEV", "DEV-A", "blocked", title="交付检查发现缺口，等待修订",
                       details={"report_id": report["id"]}, event_type="delivery.blocked")
            return
        self._move(state, "DEV", "DEV-A", "waiting_human", waiting={
            "id": "DELIVERY", "title": "确认原型交付", "description": "到「需求与交付」查看可行性结论和试做时应验证的事项。",
            "artifact_id": review["id"],
        }, title="等待人工确认原型交付")

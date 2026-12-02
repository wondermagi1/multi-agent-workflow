"""Versioned orchestration for the local multi-agent workbench."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import math
from threading import Lock
from uuid import uuid4

from .store import VersionConflict, utcnow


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
MAX_ROUNDS = 5
SUPPORT_THRESHOLD = 0.8
TERMINAL = {"completed", "cancelled"}
# 需要人工操作、不能由 advance 驱动的节点（契约 §5）。
HUMAN_NODES = {"N02", "N09", "N15", "DEV-A"}

# 阶段被流程模板裁掉时，顺延进去的入口节点。
STAGE_ENTRY = {
    "S0": "N01", "S1": "N04", "S2": "N12", "S3": "N13",
    "S4": "N14", "S5": "N15", "DEV": "DEV-C",
}
PHASE_ORDER = ("S0", "S1", "S2", "S3", "S4", "S5", "DEV")

# 操作 → 能力（契约 §4 CAPABILITIES）。人工节点按所在节点细分，见 _authorize。
ACTION_CAPABILITY = {
    "advance": "advance", "retry": "retry", "pause": "pause", "resume": "resume",
    "return": "return", "cancel": "advance", "resolve_objection": "resolve_fact",
    # 补签与签收是同一项能力：只有主持人能补。
    "signoff_rest": "signoff_hitl3",
}
# 人工确认按节点区分能力：定题 / 价值裁决 / 签收 / 交付验收。
APPROVE_CAPABILITY = {
    "N02": "approve_hitl1", "N09": "approve_hitl2", "N15": "signoff_hitl3", "DEV-A": "approve_delivery",
}

# 契约 §5 O2：错误分类。只暴露稳定类别，不回显提供方原文。
ERROR_CLASSES = {"timeout", "connection", "rate_limited", "invalid_output", "provider_error", "unknown"}
ERROR_REASONS = {
    "timeout": "模型调用超时，可重试当前节点。",
    "connection": "无法连接模型提供方，请检查网络与配置。",
    "rate_limited": "被提供方限流，稍后可重试。",
    "invalid_output": "输出格式无效。",
    "provider_error": "模型请求失败，请检查提供方配置与可用性。",
    "unknown": "模型请求失败，原因未知。",
}


def classify_error(exc):
    """把异常归到一个稳定类别。优先用提供方给的 error_class，其次按名字猜。"""
    declared = getattr(exc, "error_class", None)
    if isinstance(declared, str) and declared in ERROR_CLASSES:
        return declared
    name = type(exc).__name__.lower()
    text = f"{name} {exc}".lower()
    if "timeout" in name or "timed out" in text or "超时" in str(exc):
        return "timeout"
    if any(word in text for word in ("connection", "connect", "unreachable", "连不上", "网络")):
        return "connection"
    if "429" in str(exc) or "rate" in text:
        return "rate_limited"
    return "unknown"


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
        self._recover_incomplete_steps()

    def _recover_incomplete_steps(self):
        for state in self.store.list_runs():
            if state["status"] != "running":
                continue
            for attempt in state["attempts"]:
                if attempt["status"] == "running":
                    attempt.update(status="failed", finished_at=utcnow(), error="运行服务中断，结果未知")
            if state["node"] in HUMAN_NODES and state.get("waiting"):
                # 中断发生在等人处理时：回到等待态，不是失败态。
                # 人工节点没有"重跑"语义，标成 failed 会给出点不动的重试按钮。
                state.update(status="waiting_human", error="运行服务中断，待办仍然有效。")
                self.store.append(state, "step.interrupted", "检测到中断，人工待办保持有效")
                continue
            state.update(status="failed", error="运行服务中断，可重试当前节点。")
            self.store.append(state, "step.interrupted", "检测到未完成的节点")

    def _lock(self, run_id):
        with self._registry_guard:
            return self._run_locks.setdefault(run_id, Lock())

    def list_runs(self):
        keys = ("id", "title", "idea", "version", "stage", "node", "status", "created_at", "updated_at")
        return [{key: state[key] for key in keys} for state in self.store.list_runs()]

    def create_run(self, title, idea, template_id=None):
        try:
            idea = required_text(idea, "议题", 12000)
            title = required_text(title or idea[:40], "标题", 120)
        except InvalidOutput as exc:
            raise WorkflowError(str(exc), code="invalid_run") from None
        # 作业三：同一套工作台要能在不同项目类型下用不同的流程，
        # 这里按选中的模板裁剪阶段、轮次上限与同意阈值。
        from . import workflows

        template = workflows.get(template_id)
        state = {
            "id": uuid4().hex[:12], "title": title, "idea": idea, "version": 0, "created_at": utcnow(),
            "stage": "S0", "node": "N01", "status": "ready", "waiting": None, "error": None,
            "round": 1, "max_rounds": template["discussion_rounds"],
            "support_threshold": template["support_threshold"],
            "workflow": {
                "id": template["id"], "label": template["label"],
                "stages": list(template["stages"]), "gates": list(template["gates"]),
                "requires_signoff": template["requires_signoff"],
                "fallback": template.get("fallback", False),
                "requested": template.get("requested"),
            },
            "artifacts": [], "proposals": [], "claims": [], "stances": [], "objections": [], "gates": [],
            "attempts": [], "decisions": [], "candidates": [], "proposal_release": False,
            # 契约 §3 G1：点名席位必须可核对，否则「缺席不从分母移除」无从验证。
            # 字段名对齐 workflow/rules.py 的 _seat_rows：role / label / required。
            "seats": [{"id": role, "role": role, "label": ROLE_LABELS[role], "required": True} for role in SEATS],
            "confirmations": [],
            "budget": {"max_calls": None, "max_tokens": None},
        }
        self.store.append(state, "run.created", "新建工作流", {
            "to_node": "N01", "status": "ready",
            "workflow": state["workflow"]["id"], "stages": state["workflow"]["stages"],
        })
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
        state["allowed_actions"] = self._allowed(state) if at is None else []
        state["usage"] = self._total_usage(state["attempts"], state.get("_reused"))
        # 契约 §5 O4：复用的席位要以只读条目出现在 `attempts` 视图里（带 reused_from），
        # 但**不写入持久化状态**——写进去会让 len(attempts) 虚高，下一次预算就算错。
        reused_view = [
            {"id": f"R-{index}", "role": item["role"], "node": item["node"],
             "status": "reused", "kind": item.get("kind"),
             "reused_from": item["reused_from"], "round": item.get("round")}
            for index, item in enumerate(state.get("_reused") or [], 1)
        ]
        state["reused_attempts"] = reused_view
        state["node_label"] = NODE_LABELS[state["node"]]
        # 契约 §5 O4：`attempts` 视图里也要能看到复用条目（带 reused_from），
        # 但它们只存在于返回值，不写回持久化状态，避免 len(attempts) 虚高。
        view = {key: value for key, value in state.items() if not key.startswith("_")}
        if reused_view:
            view["attempts"] = list(view["attempts"]) + reused_view
        return view

    def _total_usage(self, attempts, reused=None):
        entries = [a["usage"] for a in attempts if "usage" in a]
        totals = {}
        for field in ("input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd"):
            known = [entry[field] for entry in entries if entry[field] is not None]
            totals[field] = (sum(known) if known else None) if attempts else 0
        reused = reused or []
        return {
            **totals, "calls": len(attempts),
            "partial": len(entries) != len(attempts)
            or any(entry["total_tokens"] is None or entry["estimated_cost_usd"] is None for entry in entries),
            "billed_calls": sum(entry["billed"] is True for entry in entries),
            # 契约 §5 O4：复用掉的席位单独计数，不计费、不计入 calls。
            "reused_calls": len(reused),
        }

    def _allowed(self, state):
        status, node = state["status"], state["node"]
        if status in TERMINAL or status == "running":
            return []
        if status == "paused":
            return ["resume", "cancel"]
        if status == "failed":
            # 人工节点无法"重跑"恢复，只能重新向人请求确认；给 retry 会把人带到
            # human_required 的 409 上（契约 §5：失败后可用动作必须真的可用）。
            if node in HUMAN_NODES and state.get("waiting"):
                return ["approve", "return", "cancel"]
            return ["retry", "return", "cancel"]
        if status == "waiting_human":
            return ["approve", "return", "pause", "cancel"]
        if status == "partial":
            # 契约 §5 O6：部分签收后只能补签或退回，不能直接推进。
            return ["signoff_rest", "return", "pause", "cancel"]
        if status == "blocked":
            choices = ["return", "pause", "cancel"]
            if node == "N08" and any(self._open_nonvalue(objection) for objection in state["objections"]):
                choices.insert(0, "resolve_objection")
            elif node == "N11" and state["round"] < MAX_ROUNDS:
                choices.insert(0, "retry")
            return choices
        return ["advance", "pause", "cancel"]

    @staticmethod
    def _open_nonvalue(objection):
        return objection["status"] == "open" and objection["type"] != "value"

    def command(self, run_id, action, expected_version, note="", objection_id=None, command_id=None,
                actor=None, scope=None, scope_items=None):
        if not isinstance(run_id, str) or not self.store.get(run_id):
            raise WorkflowError("没有找到运行。", 404, "not_found")
        if not isinstance(action, str) or type(expected_version) is not int or expected_version < 1:
            raise WorkflowError("必须提交操作及当前快照版本。", code="invalid_command")
        if not isinstance(note, str) or len(note) > 4000:
            raise WorkflowError("操作说明需为 4000 字以内的文字。", code="invalid_command")
        if command_id is not None and (
            not isinstance(command_id, str) or not command_id or len(command_id) > 120
        ):
            raise WorkflowError("命令标识格式无效。", code="invalid_command")
        with self._lock(run_id):
            state = self.store.get(run_id)
            if command_id is not None:
                receipt = self.store.receipt(run_id, command_id)
                if receipt == action:
                    return self.get_run(run_id)
                if receipt is not None:
                    raise WorkflowError("命令标识已被使用。", 409, "duplicate_command")
            if expected_version != state["version"]:
                raise WorkflowError("快照版本已变化，请刷新后再次操作。", 409, "stale_version")
            if action not in self._allowed(state):
                raise WorkflowError("当前状态不接受该操作。", 409, "transition_denied")
            # 契约 §4：身份决定能力。只判「这个状态能不能做」不够，
            # 还要判「这个身份能不能做」——否则任何席位都能冒充主持人签收。
            self._authorize(state, action, actor, objection_id)
            note = note.strip()
            if action in {"return", "resolve_objection"} or (action == "approve" and state["node"] == "N09"):
                if not note:
                    raise WorkflowError("请填写决定理由或可核验的处理依据。", code="note_required")
            try:
                self._apply(state, action, note, objection_id, command_id,
                            actor=actor, scope=scope, scope_items=scope_items)
            except VersionConflict:
                raise WorkflowError("快照版本已变化，请刷新后再次操作。", 409, "stale_version") from None
            return self.get_run(run_id)

    def _authorize(self, state, action, actor, objection_id=None):
        """契约 §4：把「操作」翻译成「能力」，交给 permissions 判定。

        未知能力（例如内部动作）放行，避免漏配能力表就把整个流程卡死；
        已知能力一律以权限矩阵为准，越权 403 forbidden。
        """
        from . import permissions

        capability = ACTION_CAPABILITY.get(action)
        if action == "approve":
            # 四类人工节点各自一项能力，不能都用同一个。
            capability = APPROVE_CAPABILITY.get(state.get("node"), "approve_hitl1")
        if capability is None:
            return
        if not permissions.can(actor, capability, state):
            who = actor if isinstance(actor, str) else (actor or {}).get("name") or "未声明身份"
            raise WorkflowError(f"当前身份（{who}）没有执行「{action}」的权限。", 403, "forbidden")

    def _apply(self, state, action, note, objection_id, command_id,
               actor=None, scope=None, scope_items=None):
        receipt = {"command_id": command_id, "action": action}
        if action in {"advance", "retry"}:
            if state["status"] == "blocked" and state["node"] == "N11":
                self._reopen_discussion(state)
            state["_before_status"] = state["status"] if state["status"] != "paused" else "waiting_human"
            state.update(status="running", error=None)
            self._emit(state, "node.started", f"开始{NODE_LABELS[state['node']]}", {},
                       cause=f"run:{action}:{state['node']}", **receipt)
            try:
                self._run_node_safe(state)
            except (StepFailure, InvalidOutput) as exc:
                state.update(status="failed", error=str(exc))
                self._emit(state, "node.failed", "当前节点未完成", {"reason": state["error"]})
            except WorkflowError as exc:
                if exc.code == "budget_exceeded":
                    # 预算不足是「业务结论」，不是误触：保留 blocked 状态与事件，
                    # 让人看到"为什么停"。命令本身视为已生效（状态已转 blocked），
                    # 所以不抛出去，返回带 blocked 状态与原因的快照。
                    return
                # 人工节点被 advance 误触：状态回滚，命令被拒，不能让运行卡在 running。
                state.update(status=state.pop("_before_status", "waiting_human"), error=None)
                # 契约 §2 的 type 是封闭词表，这里只能复用 gate.checked，
                # 用 details.kind 区分「门禁结论」与「命令被拒」。
                self.store.append(state, "gate.checked", "该节点需要人工处理",
                                  {"kind": "command_rejected", "reason": str(exc)})
                raise
            return
        if action == "pause":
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
            self._approve(state, note or "确认当前版本与范围", receipt, scope=scope, scope_items=scope_items)
        elif action == "signoff_rest":
            self._signoff_rest(state, note, receipt)
        elif action == "return":
            self._return(state, note, receipt)
        elif action == "resolve_objection":
            self._resolve_objection(state, objection_id, note, receipt)

    def _move(self, state, stage, node, status="ready", waiting=None, title=None, details=None, event_type="node.completed", **receipt):
        before = {"stage": state["stage"], "node": state["node"], "status": state["status"]}
        state.update(stage=stage, node=node, status=status, waiting=waiting, error=None)
        self._emit(
            state, event_type, title or f"进入{NODE_LABELS[node]}",
            {**(details or {}), "before": before, "after": {"stage": stage, "node": node, "status": status}},
            cause=f"move:{before['node']}->{node}",
            **receipt,
        )

    def _goto(self, state, stage, node, status="ready", waiting=None, title=None, details=None, event_type="node.completed", **receipt):
        """进入某个阶段；该阶段被流程模板裁掉时，顺延到下一个启用的阶段。

        作业三「可定制」的落点：模板没列出的阶段不执行、不开门禁。
        这里只做「顺延」，阶段本身的语义一律不变。
        """
        from . import workflows

        template = state.get("workflow") or {}
        target_stage, target_node = stage, node
        skipped = []
        guard = 0
        while not workflows.accepts(template, target_stage) and guard < len(PHASE_ORDER):
            guard += 1
            skipped.append(target_stage)
            index = PHASE_ORDER.index(target_stage)
            if index + 1 >= len(PHASE_ORDER):
                # 模板到最后一个启用的阶段就到头了（例如 explore 不进 DEV）：
                # 这是「按设计跑完」，不是错误，正常收尾。
                state.update(status="completed", waiting=None, error=None)
                self._emit(state, "run.completed", "按流程模板完成", {
                    "skipped": skipped, "template": template.get("id"),
                    "ended_at": target_stage,
                })
                return
            target_stage = PHASE_ORDER[index + 1]
            target_node = STAGE_ENTRY[target_stage]
        if skipped:
            details = {**(details or {}), "skipped_stages": skipped,
                       "template": template.get("id")}
        self._move(state, target_stage, target_node, status=status, waiting=waiting,
                   title=title, details=details, event_type=event_type, **receipt)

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

    def _gate(self, state, gate_id, checks=None):
        """记录一道门禁。

        契约 §3：门禁结论必须来自 workflow.rules.evaluate 的逐项真计算，
        每项带 id / kind / evidence。`checks` 参数只为兼容旧调用点保留，
        传进来也不再用它做判定 —— 那样会把门禁变回图章。
        """
        from . import rules

        try:
            config = rules.rule_config()
            # 流程模板的轮次/阈值要真正生效：把它们注入这一次求值的规则配置，
            # 而不是改全局默认值（那样会污染其它运行）。
            if isinstance(state.get("support_threshold"), (int, float)):
                config["support_threshold"] = state["support_threshold"]
            if isinstance(state.get("max_rounds"), int):
                config["max_rounds"] = state["max_rounds"]
            result = rules.evaluate(gate_id, {"state": state, "rule_config": config, "actor": None})
        except Exception as exc:  # 门禁求值出问题时不能把整个流程打崩
            result = {
                "id": gate_id, "gate_id": gate_id, "rule_version": "unknown",
                "passed": False, "verdict": "blocked",
                "checks": [{"id": f"{gate_id}.internal", "label": "门禁计算未出错", "passed": False,
                            "kind": "fact", "evidence": f"计算异常 {type(exc).__name__}"}],
                "blocking": [f"{gate_id}.internal"], "next_actions": ["检查 state 结构"],
                "computed_at": utcnow(), "input_version": state.get("version"), "config_fallback": True,
            }
        result["node"] = state["node"]
        result["round"] = state["round"]
        state["gates"].append(result)
        return result

    def _emit(self, state, event_type, title, details=None, *, cause=None,
              related_ids=None, object_id=None, **receipt):
        """写事件并自动挂上因果链。

        契约 §2：因果不靠时间戳，靠 parent_id / related_ids / cause。
        这里把「上一条事件」记为父事件，调用方可再补 related_ids / cause。
        """
        parent_id = state.get("_last_event_id")
        event = self.store.append(
            state, event_type, title, details or {},
            parent_id=parent_id, related_ids=related_ids, object_id=object_id,
            object_version=state.get("version"), cause=cause, **receipt,
        )
        event_id = (event or {}).get("id") if isinstance(event, dict) else None
        if event_id:
            state["_last_event_id"] = event_id
        return event

    def _budget_exceeded(self, state, jobs=()):
        """契约 §5 O3：派发前检查预算。超限不派发，节点转 blocked。

        未知上限（None）表示不限制——这是演示模式的默认，
        不能把「没配预算」误判成「预算为零」。
        """
        budget = state.get("budget") or {}
        attempts = state.get("attempts") or []
        used = budget.get("used") if isinstance(budget.get("used"), dict) else {}
        # 已用量 = 夹具/先前记录的基数 + 本运行真实发生的调用。
        # 用 max 而不是覆盖：夹具可能把基数设得比 attempts 少，取真实发生的较大者。
        base_calls = used.get("calls") if isinstance(used.get("calls"), int) else 0
        base_tokens = used.get("tokens") if isinstance(used.get("tokens"), int) else 0
        real_calls = len(attempts)
        real_tokens = sum((a.get("usage") or {}).get("total_tokens") or 0 for a in attempts)
        used_calls = max(base_calls, real_calls)
        used_tokens = max(base_tokens, real_tokens)
        budget["used"] = {**used, "calls": used_calls, "tokens": used_tokens}
        state["budget"] = budget
        max_calls = budget.get("max_calls")
        max_tokens = budget.get("max_tokens")
        pending = len(jobs)
        reasons = []
        if isinstance(max_calls, int) and used_calls + pending > max_calls:
            reasons.append(f"调用次数 {used_calls}+{pending} > 上限 {max_calls}")
        if isinstance(max_tokens, int) and max_tokens > 0 and used_tokens >= max_tokens:
            reasons.append(f"已用 token {used_tokens} >= 上限 {max_tokens}")
        return reasons

    def _enforce_budget(self, state, jobs=()):
        reasons = self._budget_exceeded(state, jobs)
        if not reasons:
            return
        detail = "；".join(reasons)
        state.update(status="blocked", error=f"预算不足：{detail}")
        self._emit(state, "budget.exceeded", "预算不足，停止派发", {
            "reasons": reasons, "node": state["node"],
            "attempts": len(state.get("attempts") or []),
        }, cause=f"budget:{state['node']}")
        raise WorkflowError(f"预算不足：{detail}", 409, "budget_exceeded")

    def _run_node_safe(self, state):
        """执行当前节点；人工节点不执行，直接进入等待。

        基线缺陷：_apply 对 advance 无条件 _run_node，而 N02/N15/DEV-A 没有 handler，
        会 KeyError 打崩请求。这里显式区分人工节点。
        """
        if state["node"] in HUMAN_NODES:
            raise WorkflowError("该节点需要人工处理，请使用确认操作。", 409, "human_required")
        self._run_node(state)

    def _reusable(self, state, jobs):
        """找出本节点里可以复用的成功产物，**仅供失败重试使用**。

        只复用「同一节点 + 同一 role + 同一 kind + 同一轮次」且状态为 completed 的尝试。
        带轮次是因为讨论会重开（N06 第 1 轮 → 第 2 轮），
        若只按 role+kind 复用，新一轮会直接拿到上一轮的立场，讨论就永远不前进。
        """
        kinds = {role: payload.get("kind") for role, _i, payload, _t in jobs}
        round_now = state.get("round")
        reusable = {}
        for attempt in state.get("attempts") or []:
            if attempt.get("node") != state["node"] or attempt.get("status") != "completed":
                continue
            if attempt.get("round", round_now) != round_now:
                continue
            role = attempt.get("role")
            if role not in kinds:
                continue
            reusable[(role, kinds[role])] = attempt
        return reusable

    def _invoke(self, state, jobs):
        """Each parallel call receives an input snapshot fixed before any dispatch."""
        attempts = []
        fixed_jobs = [(role, instruction, deepcopy(payload), tier) for role, instruction, payload, tier in jobs]
        # 契约 §5 O3：派发前先看预算，超了就不派（一个都不派）。
        self._enforce_budget(state, fixed_jobs)
        # 契约 §5 O4：重试只重跑失败的席位，已成功的直接复用产物，
        # 否则每次重试都把三席成功的重新买单一遍（用量翻倍且不可追溯）。
        reuse = self._reusable(state, fixed_jobs)
        outputs = [None] * len(fixed_jobs)
        for order_index, (role, instruction, payload, tier) in enumerate(fixed_jobs):
            payload_kind = payload.get("kind")
            output_key = f"{state['node']}|{role}|{payload_kind}|{state.get('round')}"
            done = reuse.get((role, payload_kind))
            reused = state.setdefault("_outputs", {}).get(output_key)
            if done is not None and reused is not None:
                # 已成功且产物还在：不再派发，只留一条复用记录。
                outputs[order_index] = deepcopy(reused)
                # 契约 §5 O4：复用的席位要能在 attempts 与用量里被识别出来。
                state.setdefault("_reused", []).append({
                    "role": role, "node": state["node"], "kind": payload_kind,
                    "reused_from": done["id"], "round": state.get("round"),
                })
                self._emit(state, "agent.completed", f"{ROLE_LABELS[role]}结果复用", {
                    "attempt_id": done["id"], "role": role, "reused_from": done["id"],
                    "reused": True, "content_visible": False,
                }, object_id=done["id"], cause=f"reuse:{done['id']}")
                continue
            attempt = {
                "id": f"T-{len(state['attempts']) + 1}", "role": role, "node": state["node"],
                "status": "running", "model": None, "tier": tier, "started_at": utcnow(),
                "round": state.get("round"), "task_ids": payload.get("task_ids", []),
            }
            state["attempts"].append(attempt)
            attempts.append(attempt)
            # 并行派发的因果：同一节点的多路 agent 共享同一个父事件（节点开始），
            # 用 object_id 指向各自 attempt，合流时靠 related_ids 串起来。
            started = self._emit(state, "agent.started", f"派发给{ROLE_LABELS[role]}", {
                "attempt_id": attempt["id"], "role": role, "tier": tier, "kind": payload["kind"],
                "task_ids": attempt["task_ids"],
            }, object_id=attempt["id"], cause=f"dispatch:{state['node']}:{role}")
            attempt["_started_event"] = (started or {}).get("id") if isinstance(started, dict) else None
        # 只派发没有被复用的席位；复用过的直接跳过，不产生新 attempt。
        pending = [(index, job) for index, job in enumerate(fixed_jobs) if outputs[index] is None]
        pending_attempts = [attempt for attempt in attempts]
        failed = []
        if pending:
            with ThreadPoolExecutor(max_workers=max(1, len(pending))) as pool:
                futures = {pool.submit(self.provider.generate, *job): (index, job, attempt)
                           for (index, job), attempt in zip(pending, pending_attempts)}
                for future in as_completed(futures):
                    index, (role, _instruction, payload, _tier), attempt = futures[future]
                    if not self._settle(state, future, attempt, role, payload, outputs, index):
                        failed.append(attempt)
        if any(value is None for value in outputs) and failed:
            # 契约 §5 O1：缺席不等于失败。只有「失败」才让节点失败；
            # 缺席要如实留在 attempts 里（status=absent），由门禁去判定放不放行。
            raise StepFailure("必需的 Agent 返回未收齐，可重试当前节点。")
        return outputs

    def _settle(self, state, future, attempt, role, payload, outputs, index):
        """结算一路并行调用：成功 / 缺席 / 失败，分别记事件与状态。返回是否成功或缺席。"""
        result = None
        try:
            result = future.result()
            if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
                raise InvalidOutput("模型未返回结构化结果")
            # 契约 §5 O1：席位缺席 ≠ 调用失败。缺席要单独记，
            # 否则 G1 会把"没来"算成"来了但反对"，分母口径就错了。
            if result.get("absent") is True or result["data"].get("absent") is True:
                reason = result.get("reason") or result["data"].get("reason") \
                    or f"{ROLE_LABELS[role]}未参与"
                reason = required_text(str(reason), "absent.reason", 200)
                attempt.update(status="absent", finished_at=utcnow(), error=reason)
                self._emit(state, "agent.absent", f"{ROLE_LABELS[role]}缺席", {
                    "attempt_id": attempt["id"], "role": role, "reason": reason,
                }, object_id=attempt["id"], cause=f"agent:{attempt['id']}:absent")
                return True
            model = required_text(result.get("model"), "模型名称", 120)
        except Exception as exc:
            # 契约 §5 O2：错误要分类，不能一律说成"模型请求失败"。
            # 分类只暴露稳定类别，绝不回显提供方原文（可能含机密输入）。
            error_class = getattr(exc, "error_class", None)
            if isinstance(exc, InvalidOutput):
                reason, error_class = "输出格式无效", "invalid_output"
            elif error_class not in ERROR_CLASSES:
                error_class = classify_error(exc)
                reason = ERROR_REASONS[error_class]
            else:
                reason = ERROR_REASONS.get(error_class, "模型请求失败，请检查提供方配置与可用性")
            attempt.update(status="failed", finished_at=utcnow(), error=reason,
                           error_class=error_class)
            usage = getattr(exc, "usage", None)
            if usage is None and isinstance(result, dict):
                usage = result.get("usage")
            if usage is not None:
                attempt["usage"] = model_usage(usage)
            # 超时单独一种事件类型：它和"调用被拒绝"是不同的可观测事实。
            event_type = "agent.timeout" if error_class == "timeout" else "agent.failed"
            title = f"{ROLE_LABELS[role]}调用超时" if error_class == "timeout" \
                else f"{ROLE_LABELS[role]}调用失败"
            self._emit(state, event_type, title, {
                "attempt_id": attempt["id"], "role": role, "reason": reason,
                "error_class": error_class, "usage": attempt.get("usage"),
            }, object_id=attempt["id"], cause=f"agent:{attempt['id']}:{error_class}")
            return False
        attempt.update(status="completed", model=model, finished_at=utcnow(),
                       usage=model_usage(result.get("usage")))
        outputs[index] = result["data"]
        # O4：把产物留在状态里，重试时同节点同 role 同 kind 可直接复用。
        cache = state.setdefault("_outputs", {})
        cache[f"{state['node']}|{role}|{payload.get('kind')}|{state.get('round')}"] = deepcopy(result["data"])
        self._emit(state, "agent.completed", f"{ROLE_LABELS[role]}已返回", {
            "attempt_id": attempt["id"], "role": role, "model": model, "usage": attempt["usage"],
            "content_visible": False,
        }, object_id=attempt["id"], cause=f"agent:{attempt['id']}:completed")
        return True

    def _call(self, state, role, kind, instruction, payload, tier="balanced"):
        return self._invoke(state, [(role, instruction, {"kind": kind, **payload}, tier)])[0]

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
            state, "product", "brief", "提炼目标、硬约束与假设。按依赖生成任务图，分配角色并判断难度。",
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
        # G0 不在派发时求值：它包含「HITL-1 已确认」，必须等主持人确认之后才算，
        # 否则记录下来的永远是"未确认"的假结论。见 _freeze。
        self._move(state, "S0", "N02", "waiting_human", waiting={
            "id": "HITL-1", "title": "确认议题简报", "description": "核对目标、硬约束、假设与任务拆解。",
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
        # G0 在这里求值：此时 HITL-1 的确认记录已经存在，结论才有意义。
        gate = self._gate(state, "G0")
        self._goto(state, "S1", "N04", title="冻结简报，准备四席独立提案",
                   details={"seats": list(SEATS), "gate": gate}, event_type="gate.checked")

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
        drafts = self._invoke(state, jobs)
        proposals = [{
            "role": role, **{field: required_text(draft.get(field), field) for field in ("title", "summary", "rationale", "risk")},
        } for role, draft in zip(SEATS, drafts) if draft is not None]
        state["proposals"] = numbered("P", proposals)
        # 契约 §3 G1 / 作业三 §9「N04 仅收到 3/4」：
        # 只有必需席位全部到齐才允许「统一公开」，少一席就保持未公开，
        # 更不能把 status 写成「收齐并公开」——那是谎报。
        required = {seat["role"] for seat in state.get("seats", []) if seat.get("required")}
        present = {item["role"] for item in proposals}
        missing = sorted(required - present)
        state["proposal_release"] = not missing
        if missing:
            absent_roles = [role for role in missing]
            self._move(state, "S1", "N04", "blocked",
                       title=f"提案未收齐，等待 {len(missing)} 席", details={
                           "missing_roles": missing,
                           "absent_labels": [ROLE_LABELS.get(role, role) for role in absent_roles],
                           "received": len(proposals), "required": len(required),
                       }, event_type="gate.checked")
            return
        self._artifact(state, "proposals", "四席独立提案", {"items": deepcopy(state["proposals"]), "brief_id": brief["id"]})
        self._move(state, "S1", "N05", title="四路提案收齐并统一公开", event_type="proposals.released")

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
            "kind": "critique", "round": state["round"], "claims": deepcopy(state["claims"]),
            "proposals": deepcopy(state["proposals"]), "objections": deepcopy(state["objections"]),
            "decisions": deepcopy(state["decisions"]),
        }
        jobs = [(role, "基于公开观点独立表态，说明理由；每条分歧需绑定观点，标注类型和阻塞性。",
                 payload, "strong" if role == "challenger" else "balanced") for role in SEATS]
        reviews = self._invoke(state, jobs)
        known_claims = {item["id"] for item in state["claims"]}
        objections = deepcopy(state["objections"])
        stances = []
        for role, review in zip(SEATS, reviews):
            stance = review.get("stance")
            if stance not in ("support", "conditional", "oppose"):
                raise InvalidOutput("质询结果缺少明确立场")
            stances.append({
                "role": role, "stance": stance, "rationale": required_text(review.get("rationale"), "rationale"),
                "round": state["round"],
            })
            pending = review.get("objections")
            if not isinstance(pending, list) or len(pending) > 12 or not all(isinstance(item, dict) for item in pending):
                raise InvalidOutput("异议清单格式无效")
            for item in pending:
                kind, claim_id, blocking = item.get("type"), item.get("claim_id"), item.get("blocking")
                if (kind not in ("fact", "value", "tradeoff") or not isinstance(claim_id, str)
                        or claim_id not in known_claims or type(blocking) is not bool):
                    raise InvalidOutput("异议类型或来源观点无效")
                summary = required_text(item.get("summary"), "objection.summary")
                if any(ob["claim_id"] == claim_id and ob["summary"] == summary for ob in objections):
                    continue
                objections.append({
                    "id": f"O-{len(objections) + 1}", "type": kind, "claim_id": claim_id, "role": role,
                    "blocking": blocking, "summary": summary, "status": "open", "round": state["round"],
                })
        state.update(stances=stances, objections=objections)
        self._artifact(state, "review_round", f"第 {state['round']} 轮表态与分歧", {
            "stances": deepcopy(stances), "objections": deepcopy(objections),
        })
        self._move(state, "S1", "N07", title="公开本轮质询与各席位表态")

    def _counterexamples(self, state):
        challenger = next(item for item in state["stances"] if item["role"] == "challenger")
        self._artifact(state, "challenge", "独立质疑与反例", {
            "review": deepcopy(challenger),
            "objection_ids": [item["id"] for item in state["objections"] if item["role"] == "challenger"],
        })
        self._move(state, "S1", "N08", title="按分歧类型安排处理路径")

    @staticmethod
    def _blocking(state):
        return [item for item in state["objections"] if item["status"] == "open" and item["blocking"]]

    def _route(self, state):
        """契约 §3 / RULE-03：分歧按类型分流，路径来自 rules.route，不在这里硬编码。"""
        from . import rules

        blocking = self._blocking(state)
        routed = [(item, rules.route(item)) for item in blocking]
        # 价值分歧必须人工裁决（HITL-2）；其余按规则给出的 path 决定等待还是退回。
        value = next((item for item, plan in routed if plan["path"] == "human"), None)
        if value:
            self._move(state, "S1", "N09", "waiting_human", waiting={
                "id": "HITL-2", "title": "价值取舍待处理", "description": value["summary"],
                "objection_id": value["id"],
            }, title="价值分歧等待人工决定", details={
                "objection_ids": [item["id"] for item, _ in routed],
                "paths": {item["id"]: plan["path"] for item, plan in routed},
            })
        elif blocked_by_evidence := [item for item, plan in routed if plan["path"] == "evidence"]:
            self._move(state, "S1", "N08", "blocked", title="等待补证或权衡依据", details={
                "objection_ids": [item["id"] for item in blocked_by_evidence],
                "paths": {item["id"]: plan["path"] for item, plan in routed},
            })
        elif routed:
            self._move(state, "S1", "N08", "blocked", title="等待补证或权衡依据", details={
                "objection_ids": [item["id"] for item, _ in routed],
                "paths": {item["id"]: plan["path"] for item, plan in routed},
            })
        else:
            self._move(state, "S1", "N10", title="关键分歧已处理，形成可比较方向")

    def _synthesize(self, state):
        candidates = [{"id": claim["id"], "summary": claim["text"], "sources": claim["source_ids"]}
                      for claim in state["claims"][:3]]
        if len(candidates) < 2:
            candidates = [{"id": item["id"], "summary": item["summary"], "sources": [item["id"]]}
                          for item in state["proposals"][:3]]
        state["candidates"] = candidates
        self._artifact(state, "candidates", "候选方向与取舍记录", {
            "candidates": candidates, "decisions": deepcopy(state["decisions"]),
            "unresolved": [item["id"] for item in state["objections"] if item["status"] == "open"],
        })
        self._move(state, "S1", "N11", title="候选方向已整理，执行 G1")

    def _check_consensus(self, state):
        stances = {item["role"]: item["stance"] for item in state["stances"] if item["round"] == state["round"]}
        support_count = sum(stances.get(role) == "support" for role in SEATS)
        # 判定一律来自 rules.evaluate，这里不再自带一份 checks（避免两份判据漂移）。
        gate = self._gate(state, "G1")
        gate.update(support_count=support_count, seat_count=len(SEATS),
                    threshold=(state.get("workflow") or {}).get("support_threshold", SUPPORT_THRESHOLD))
        if gate["passed"]:
            self._goto(state, "S2", "N12", title="G1 通过，进入建设方案", details={"gate": gate}, event_type="gate.checked")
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
        raw = self._call(state, "recorder", "plan", "整理建设方案，说明范围、路径、资源、风险和验证方法。"
                         "按定题约束比较候选方向，在 approach 中说明保留哪些候选方向及理由。", {
            "brief": self._latest(state, "brief_baseline")["content"], "claims": deepcopy(state["claims"]),
            "candidates": candidates, "decisions": deepcopy(state["decisions"]),
            "revision_note": state.get("_revision_note", ""),
        }, "strong")
        plan = {field: required_text(raw.get(field), field) for field in ("title", "scope", "approach", "resources")}
        plan.update(id="PLAN-1", candidates=candidates, risks=text_items(raw.get("risks"), "risks", 1),
                    validation=text_items(raw.get("validation"), "validation", 1))
        self._artifact(state, "plan", "建设方案", plan)
        gate = self._gate(state, "G2")
        self._goto(state, "S3", "N13", title="G2 通过，提交方案评价", details={"gate": gate}, event_type="gate.checked")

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
        raw_reviews = self._invoke(state, jobs)
        reviews = [self._clean_evaluation(raw, role, focus, inputs)
                   for (role, focus, _tier), raw in zip(EVALUATORS, raw_reviews)]
        passed = all(review["passed"] for review in reviews)
        violations = list(dict.fromkeys(item for review in reviews for item in review["constraint_violations"]))
        scores = [
            {"dimension": dimension, "score": round(sum(review["scores"][index]["score"] for review in reviews) / len(reviews), 2),
             "review_count": len(reviews)}
            for index, dimension in enumerate(EVALUATION_DIMENSIONS)
        ]
        evaluation = {
            "passed": passed, "reason": " / ".join(f"{ROLE_LABELS[review['role']]}：{review['reason']}" for review in reviews),
            "scores": scores, "score_scale": {"min": 1, "max": 5}, "reviews": reviews,
            "plan_id": plan["id"], "constraint_violations": violations,
        }
        self._artifact(state, "evaluation", "独立评价与评分依据", evaluation)
        gate = self._gate(state, "G3")
        if gate["passed"]:
            self._goto(state, "S4", "N14", title="G3 通过，形成需求规格", details={"gate": gate}, event_type="gate.checked")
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
        # 流程模板可能裁掉 S3（多方评价），此时没有评价产物可用，
        # 传 None 而不是崩掉——需求生成不该因为流程裁剪而失败。
        evaluation = self._latest(state, "evaluation")
        raw = self._call(state, "recorder", "requirements", "将推荐方案写为可测试的需求，每条注明验收标准和来源标识。"
                         "如收到签收退回意见，按意见修订并遵守已确认的约束。", {
            "plan": deepcopy(plan["content"]), "claims": deepcopy(state["claims"]),
            "evaluation": evaluation["content"] if evaluation else None,
            "revision_note": state.get("_spec_feedback", ""),
            # 作业三：输入是设计规格。这里把用户原文带进去，需求条目才能真正体现项目内容。
            "spec_text": state.get("idea", ""), "title": state.get("title", ""),
        }, "balanced")
        rows = raw.get("requirements")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 20 or not all(isinstance(item, dict) for item in rows):
            raise InvalidOutput("需求规格需要包含可核验的条目")
        # 流程模板可能裁掉 S1（群体讨论），此时没有 claim 可引用，
        # 允许需求直接溯源到方案本身；否则「可追溯」这条会把合法流程卡死。
        known = {item["id"] for item in state["claims"]} | {plan["id"], plan["content"]["id"]}
        if plan.get("id"):
            known.add(plan["id"])
        clean = []
        for row in rows:
            source = required_text(row.get("source_id"), "source_id", 120)
            if source not in known:
                raise InvalidOutput("需求引用了未知方案或观点")
            clean.append({"title": required_text(row.get("title"), "title", 240),
                          "acceptance": required_text(row.get("acceptance"), "acceptance"), "source_id": source})
        draft = self._artifact(state, "specification", "需求规格草案", {
            "requirements": numbered("REQ", clean), "plan_id": plan["id"],
            # 契约 §3 G4：未决项必须显式登记（可为空列表，"没写"和"没有"要能区分）。
            "unresolved": [],
        })
        gate = self._gate(state, "G4")
        # 模板若不要求签收（例如探索验证型），规格出来就算完成，不开 HITL-3、不算 G5。
        requires_signoff = (state.get("workflow") or {}).get("requires_signoff")
        if requires_signoff is False:
            state["waiting"] = None
            state.update(status="completed", error=None)
            self._emit(state, "run.completed", "规格已产出，按流程模板无需签收", {
                "gate": gate, "artifact_id": draft["id"],
                "template": (state.get("workflow") or {}).get("id"),
            })
            return
        self._goto(state, "S5", "N15", "waiting_human", waiting={
            "id": "HITL-3", "title": "需求基线待签收", "description": "核对需求范围、验收标准和追溯依据。",
            "artifact_id": draft["id"],
        }, title="G4 通过，等待最终需求确认", details={"gate": gate}, event_type="gate.checked")

    def _decision(self, state, action, note, actor=None, **details):
        # 身份要存成可追溯的 id（u-host），不能是「本地主持人」这种展示名——
        # 审计与界面都拿 decisions[].actor 做身份追溯。
        from . import permissions

        identity, seat = "u-host", "host"
        try:
            who = permissions.normalize(actor)
            identity, seat = who["id"], who["seat"]
        except Exception:
            # 身份无法归一（例如未传）时退回默认主持人，但字段仍是可用的 id。
            pass
        decision = {"id": f"D-{len(state['decisions']) + 1}", "node": state["node"], "action": action,
                    "note": note, "timestamp": utcnow(), "version": state["version"],
                    "actor": identity, "seat": seat, **details}
        state["decisions"].append(decision)
        return decision

    def _approve(self, state, note, receipt, scope=None, scope_items=None):
        node = state["node"]
        waiting = state["waiting"]
        # 契约 §3 G5：签收必须写明 scope=all|partial；默认全部签收。
        extra = {"artifact_id": waiting.get("artifact_id"), "objection_id": waiting.get("objection_id"),
                 "scope": scope or "all", "scope_items": list(scope_items or [])}
        decision = self._decision(state, "approve", note, **extra)
        details = {"decision": decision, "request_id": waiting["id"]}
        if node == "N02":
            self._move(state, "S0", "N03", title="主持人已确认议题", details=details, event_type="human.approved", **receipt)
        elif node == "N09":
            objection = next(item for item in state["objections"] if item["id"] == waiting["objection_id"])
            objection.update(status="resolved", resolution=note, decision_id=decision["id"])
            self._after_resolution(state, details, receipt)
        elif node == "N15":
            if self._blocking(state):
                raise WorkflowError("仍有阻塞异议，无法签收。", 409, "blocking_objection")
            spec = self._latest(state, "specification")
            # 契约 §3 G5：确认记录必须写明确认的是哪一版规格（spec_version）。
            decision["spec_version"] = spec["version"]
            all_ids = [item["id"] for item in spec["content"].get("requirements", [])]
            signed = [item for item in (scope_items or []) if isinstance(item, str)]
            # 契约 §5 O6：部分签收只冻结被勾选的范围，剩下的留待补签。
            if decision.get("scope") == "partial":
                outside = [item for item in signed if item not in all_ids]
                if not signed:
                    raise WorkflowError("部分签收需要勾选具体需求条目。", 400, "invalid_scope")
                if outside:
                    raise WorkflowError(
                        f"签收范围包含不存在的需求：{'、'.join(outside)}", 400, "invalid_scope")
                remaining = [item for item in all_ids if item not in signed]
                decision["scope_items"] = signed
                baseline = self._artifact(state, "baseline", "已部分签收的需求基线（待补签）", {
                    **deepcopy(spec["content"]),
                    "requirements": [row for row in spec["content"]["requirements"] if row["id"] in signed],
                    "source_id": spec["id"], "confirmation": decision,
                    "signed_requirement_ids": signed, "pending_requirement_ids": remaining,
                })
                state["baseline_id"] = baseline["id"]
                state["pending_requirements"] = remaining
                self._move(state, "S5", "N15", "partial", waiting={
                    "id": "HITL-3", "title": "需求基线待补签",
                    "description": f"已签收 {len(signed)} 条，还有 {len(remaining)} 条待补签。",
                    "artifact_id": baseline["id"],
                }, title="已部分签收，剩余条目待补签",
                    details={**details, "signed": signed, "pending": remaining},
                    event_type="human.approved", **receipt)
                return
            baseline = self._artifact(state, "baseline", "已签收的需求基线", {
                **deepcopy(spec["content"]), "source_id": spec["id"], "confirmation": decision,
                # 契约 §7：记录签收当时被确认的条目集合，供后续核对基线是否被改动。
                "signed_requirement_ids": [item["id"] for item in spec["content"].get("requirements", [])],
            })
            gate = self._gate(state, "G5")
            self._goto(state, "DEV", "DEV-C", title="G5 通过并冻结需求基线", details={
                **details, "gate": gate, "baseline_id": baseline["id"],
            }, event_type="human.approved", **receipt)
        elif node == "DEV-A":
            self._artifact(state, "delivery_acceptance", "原型交付确认", {
                "confirmation": decision, "review_id": self._latest(state, "implementation_review")["id"], "simulated": True,
            })
            self._move(state, "DEV", "DEV-A", "completed", title="原型交付已验收", details=details, event_type="run.completed", **receipt)

    def _signoff_rest(self, state, note, receipt):
        """契约 §5 O6：补签剩余条目，凑齐后才冻结完整基线并进 DEV。"""
        pending = list(state.get("pending_requirements") or [])
        if not pending:
            raise WorkflowError("没有待补签的条目。", 409, "nothing_pending")
        spec = self._latest(state, "specification")
        decision = self._decision(state, "signoff_rest", note or "补签剩余条目",
                                  artifact_id=(spec or {}).get("id"), scope="all")
        decision["spec_version"] = spec["version"]
        state["pending_requirements"] = []
        baseline = self._artifact(state, "baseline", "已签收的需求基线", {
            **deepcopy(spec["content"]), "source_id": spec["id"], "confirmation": decision,
            "signed_requirement_ids": [item["id"] for item in spec["content"].get("requirements", [])],
        })
        state["baseline_id"] = baseline["id"]
        gate = self._gate(state, "G5")
        self._goto(state, "DEV", "DEV-C", title="补签完成，G5 通过并冻结需求基线", details={
            "decision": decision, "gate": gate, "baseline_id": baseline["id"],
            "signed": len(spec["content"].get("requirements") or []),
        }, event_type="human.approved", **receipt)

    def _resolve_objection(self, state, objection_id, note, receipt):
        objection = next((item for item in state["objections"] if item["id"] == objection_id), None)
        if objection is None or not self._open_nonvalue(objection):
            raise WorkflowError("请选择待处理的事实或权衡异议。", code="invalid_objection")
        decision = self._decision(state, "resolve_objection", note, objection_id=objection_id)
        objection.update(status="resolved", resolution=note, decision_id=decision["id"])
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
            state["stances"] = []
            self._move(state, "S1", "N11", title="已记录处理依据，按轮次上限执行 G1",
                       details=details, event_type="objection.resolved", **receipt)
        else:
            self._reopen_discussion(state)
            self._move(state, "S1", "N06", title="依据新决定重新获取各席位立场",
                       details=details, event_type="objection.resolved", **receipt)

    @staticmethod
    def _reopen_discussion(state):
        state.update(stage="S1", node="N06", status="ready", round=state["round"] + 1, stances=[], waiting=None)

    def _return(self, state, note, receipt):
        node = state["node"]
        decision = self._decision(state, "return", note)
        state["_revision_note"] = note
        if node in ("N02", "N04", "N11"):
            # N04 退回同样要清空讨论态：它意味着"提案没收齐/不合格，重新来"，
            # 绝不能落到 else 被当成交付退回推进到 DEV-C（基线缺陷）。
            cleared = {"proposals": [], "claims": [], "stances": [], "objections": [],
                       "candidates": [], "round": 1, "work_plan": [], "proposal_release": False}
            if node == "N04":
                # 提案阶段退回：保留已冻结的简报，只重做提案。
                cleared.pop("work_plan")
                stage, target = "S1", "N04"
            else:
                cleared["_brief_feedback"] = note
                stage, target = "S0", "N01"
            state.update(**cleared)
        elif node == "N09" or node == "N08":
            if state["round"] >= MAX_ROUNDS:
                stage, target = "S1", "N11"
            else:
                self._reopen_discussion(state)
                stage, target = "S1", "N06"
        elif node == "N13":
            stage, target = "S2", "N12"
        elif node == "N15":
            state["_spec_feedback"] = note
            stage, target = "S4", "N14"
        else:
            stage, target = "DEV", "DEV-C"
        self._move(state, stage, target, title=f"已退回{NODE_LABELS[target]}", details={"decision": decision},
                   event_type="human.returned", **receipt)

    def _implementation(self, state):
        baseline = self._latest(state, "baseline")
        # 契约 §9：签收之后才允许进入实现。没有基线就明确拒绝，不要 None 崩溃。
        if baseline is None:
            raise WorkflowError("尚未签收需求基线，不能进入实现阶段。", 409, "baseline_required")
        tasks = [{"requirement_id": item["id"], "title": item["title"], "acceptance": item["acceptance"]}
                 for item in baseline["content"]["requirements"]]
        # 契约 §5 O5：编码必须产出可追溯的提交标识，
        # 后面的测试与评审都要引用同一个 commit_id，否则证据链断在实现阶段。
        # 键集合严格是契约要求的 4 个。
        # 注意 files 只记「这次提交对应哪些需求的产出」，不编造不存在的源文件路径——
        # 演示模式下并没有真的往磁盘写代码，列 src/*.py 是误导。
        commit = {
            "id": f"C-{len(state.get('commits') or []) + 1}",
            "base": baseline["id"],
            "files": [f"{item['requirement_id']}（模拟产出，未写入磁盘）" for item in tasks],
            "summary": f"覆盖 {len(tasks)} 条已签收需求的模拟提交（不生成真实代码）",
        }
        state.setdefault("commits", []).append(commit)
        # 提交与需求的对应关系单独存，便于追溯；不污染 commit 本身的字段集。
        state.setdefault("commit_requirements", {})[commit["id"]] = \
            [item["requirement_id"] for item in tasks]
        # 记下实现依据的是哪一版基线：基线在签收后被改动时，这个版本号就不匹配了。
        artifact = self._artifact(state, "implementation", "模拟实现交接", {
            "baseline_id": baseline["id"], "baseline_version": baseline["version"], "tasks": tasks,
            "commits": [commit], "commit_id": commit["id"], "simulated": True,
        })
        self._emit(state, "delivery.committed", "生成模拟提交", {
            "commit_id": commit["id"], "base": commit["base"], "files": len(commit["files"]),
        }, related_ids=[artifact["id"]], object_id=commit["id"], cause=f"dev:{commit['id']}")
        self._move(state, "DEV", "DEV-T", title="已生成模拟实现交接单",
                   details={"commit_id": commit["id"]})

    def _testing(self, state):
        implementation = self._latest(state, "implementation")
        commit_id = implementation["content"].get("commit_id")
        coverage = [{"requirement_id": item["requirement_id"], "check": "存在可检查的验收条件", "passed": bool(item["acceptance"])}
                    for item in implementation["content"]["tasks"]]
        # 契约 §7：基线里没有被实现任务覆盖的需求，也必须算「未通过」。
        # 只看 implementation.tasks 会漏掉签收后新增/漏派的需求（那正是要抓的情形）。
        baseline = self._latest(state, "baseline")
        if baseline:
            covered = {item["requirement_id"] for item in coverage}
            for item in baseline["content"].get("requirements", []):
                if item["id"] not in covered:
                    coverage.append({
                        "requirement_id": item["id"], "check": "该需求是否有对应实现任务",
                        "passed": False, "reason": "未派发实现任务",
                    })
        artifact = self._artifact(state, "implementation_test", "模拟验收覆盖检查", {
            "implementation_id": implementation["id"], "commit_id": commit_id,
            "checks": coverage, "simulated": True,
            "passed": sum(1 for item in coverage if item["passed"]), "total": len(coverage),
        })
        self._emit(state, "delivery.tested", "完成模拟测试", {
            "commit_id": commit_id, "passed": artifact["content"]["passed"],
            "total": artifact["content"]["total"],
        }, related_ids=[artifact["id"]], object_id=commit_id, cause=f"dev:test:{commit_id}")
        failed = [item["requirement_id"] for item in coverage if not item["passed"]]
        if failed:
            # 契约 §7：测试有未通过项，不能进入评审与交付确认——
            # 否则"一条没通过验收的需求"仍然能被点确认交付。
            self._move(state, "DEV", "DEV-R", "blocked", title="测试未全部通过，停止交付", details={
                "commit_id": commit_id, "failed_requirements": failed,
                "passed": artifact["content"]["passed"], "total": artifact["content"]["total"],
            }, event_type="delivery.tested")
            return
        self._move(state, "DEV", "DEV-R", title="完成模拟覆盖检查", details={"commit_id": commit_id})

    def _review(self, state):
        tests = self._latest(state, "implementation_test")
        commit_id = tests["content"].get("commit_id")
        implementation = self._latest(state, "implementation")
        impl_commit = implementation["content"].get("commit_id")
        baseline = self._latest(state, "baseline")
        # 签收后基线被改动（新增/修改需求）→ 实现依据已经过期，不能直接交付。
        baseline_drift = []
        if baseline is not None:
            # 以「签收当时确认的条目集合」为准，而不是基线工件当前内容——
            # 基线在签收后被追加条目时，当前内容会包含那些从未被确认过的新需求。
            signed_ids = set(baseline["content"].get("signed_requirement_ids")
                             or [item["id"] for item in baseline["content"].get("requirements", [])])
            implemented_ids = {t["requirement_id"] for t in implementation["content"].get("tasks", [])}
            current_ids = {item["id"] for item in baseline["content"].get("requirements", [])}
            # 签收后新增的条目、以及没被实现任务覆盖的条目，都算未覆盖。
            baseline_drift = sorted((current_ids - signed_ids) | (signed_ids - implemented_ids))
        # 契约 §7：评审必须核对「同一提交 + 测试全过 + 覆盖全部需求」，
        # 任一不成立就不能进交付确认。
        test_failed = [c["requirement_id"] for c in tests["content"].get("checks", []) if not c["passed"]]
        expected = {item["id"] for item in baseline["content"]["requirements"]}
        covered = {c["requirement_id"] for c in tests["content"].get("checks", []) if c["passed"]}
        uncovered = sorted(expected - covered)
        mismatch = commit_id != impl_commit
        blockers = []
        if mismatch:
            blockers.append(f"测试提交 {commit_id} 与实现提交 {impl_commit} 不一致")
        if test_failed:
            blockers.append(f"未通过用例：{'、'.join(test_failed)}")
        if uncovered:
            blockers.append(f"需求未被覆盖：{'、'.join(uncovered)}")
        if baseline_drift:
            blockers.append(f"签收后新增或未实现的需求：{'、'.join(baseline_drift)}")
        review = self._artifact(state, "implementation_review", "模拟交付评审", {
            "test_id": tests["id"], "baseline_id": baseline["id"],
            "commit_id": commit_id, "implementation_commit_id": impl_commit,
            "commit_matches_test": not mismatch,
            "test_passed": not test_failed, "uncovered_requirements": sorted(set(uncovered) | set(baseline_drift)),
            "blockers": blockers, "scope": "需求和验收条件的关联检查", "simulated": True,
        })
        self._emit(state, "delivery.reviewed", "完成模拟评审", {
            "commit_id": commit_id, "test_id": tests["id"],
            "commit_matches_test": not mismatch, "blockers": blockers,
        }, related_ids=[review["id"], tests["id"]], object_id=commit_id,
            cause=f"dev:review:{commit_id}")
        if blockers:
            self._move(state, "DEV", "DEV-R", "blocked", title="评审未通过，停止交付", details={
                "commit_id": commit_id, "blockers": blockers,
            }, event_type="delivery.reviewed")
            return
        self._move(state, "DEV", "DEV-A", "waiting_human", waiting={
            "id": "DELIVERY", "title": "确认原型交付", "description": "查看需求基线、模拟实现、验收覆盖与评审记录。",
            "artifact_id": review["id"],
        }, title="等待人工确认原型交付", details={"commit_id": commit_id})

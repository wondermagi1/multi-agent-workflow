"""身份 · 席位 · 能力矩阵（RULE-02 / 契约 §4）。

纯函数库：不读数据库、不写文件、不碰 HTTP。唯一的输入是 `state` 快照与 `Actor`。

术语：身份（Actor）/ 席位（seat）/ 角色（role）/ 能力（capability）。
契约 §4 的 `CAPABILITIES` 表逐字照抄；本模块只做"从能力推导可用动作"。

设计要点
--------
1. 默认单人本地模式：身份缺省为 `DEFAULT_ACTOR`（主持人 host）。
2. **未知身份不降级为 host**：`normalize()` 直接抛 `Forbidden`；`can()` 返回 False。
3. 回放/历史模式（`state["replay"] is True`）与终态（completed/cancelled）
   一律没有写命令 —— 契约 §5 不变量 4/5。
4. `describe_actors()` **零参数**返回 7 条目录，`app.py` 的 `/api/actors` 直接消费。
"""

from __future__ import annotations

# 契约 §4：seat / role 封闭枚举。
SEATS = ("product", "technology", "evidence", "challenger", "recorder", "host", "observer")
ROLES = ("participant", "host", "operator", "observer")

SEAT_LABELS = {
    "product": "产品与用户",
    "technology": "技术与可行性",
    "evidence": "证据与资源",
    "challenger": "独立质疑者",
    "recorder": "记录与整合",
    "host": "主持人",
    "observer": "观察者",
}
ROLE_LABELS = {
    "participant": "参与者",
    "host": "主持人",
    "operator": "值班操作员",
    "observer": "只读观察者",
}

# 契约 §4：能力矩阵（逐字照抄，只新增，不删改）。
CAPABILITIES = {
    "submit_proposal": {"seat": ["product", "technology", "evidence", "challenger"], "self_only": True},
    "critique": {"seat": ["product", "technology", "evidence", "challenger"], "self_only": True},
    "resolve_fact": {"role": ["participant", "host"]},
    "resolve_tradeoff": {"role": ["host"]},
    "resolve_value": {"role": ["host"]},
    "approve_hitl1": {"role": ["host"]},
    "approve_hitl2": {"role": ["host"]},
    "signoff_hitl3": {"role": ["host"]},
    "return": {"role": ["host"]},
    "pause": {"role": ["host", "operator"]},
    "resume": {"role": ["host", "operator"]},
    "retry": {"role": ["host", "operator"]},
    "advance": {"role": ["host", "operator"]},
    "read": {"role": ["participant", "host", "operator", "observer"]},
    # 契约 §4 的补充项：DEV-A「确认原型交付」是人工节点（engine 里 waiting.id == "DELIVERY"），
    # 原表没有对应能力。补一条 host 专属能力，避免交付确认落进"无能力可用"。
    "approve_delivery": {"role": ["host"]},
}

# 契约 §4：默认单人本地模式。
DEFAULT_ACTOR = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}

# 契约 §4 / F6：错误码常量。ORCH/LEAD 只许引用，不许再写字面量。
FORBIDDEN = "forbidden"                    # 403
STALE_VERSION = "stale_version"            # 409
DUPLICATE_COMMAND = "duplicate_command"    # 409
REPLAY_READONLY = "replay_readonly"        # 403
TRANSITION_DENIED = "transition_denied"    # 409
# 基线 engine 已经在用的码，一并收编，避免各写各的。
BLOCKING_OBJECTION = "blocking_objection"  # 409
NOTE_REQUIRED = "note_required"            # 400
INVALID_OBJECTION = "invalid_objection"    # 400
NOT_FOUND = "not_found"                    # 404
INVALID_ACTION = "invalid_action"          # 400

TERMINAL_STATUSES = ("completed", "cancelled")
# 人工节点：只能由人工命令推进，不存在"自动 advance"（LEAD 在 INTEGRATION-NOTES 里点过）。
HUMAN_NODES = ("N02", "N09", "N15", "DEV-A")

# 人机待办 → 所需能力。DELIVERY 是 DEV-A 的确认编号。
WAITING_CAPABILITIES = {
    "HITL-1": "approve_hitl1",
    "HITL-2": "approve_hitl2",
    "HITL-3": "signoff_hitl3",
    "DELIVERY": "approve_delivery",
}

# 动作 → 能力。approve / resolve_objection 按上下文再细分（见 _action_capabilities）。
ACTION_CAPABILITIES = {
    "advance": ("advance",),
    "retry": ("retry",),
    "pause": ("pause",),
    "resume": ("resume",),
    "cancel": ("pause",),
    "return": ("return",),
}
OBJECTION_CAPABILITIES = {
    "fact": "resolve_fact",
    "tradeoff": "resolve_tradeoff",
    "value": "resolve_value",
}


class Forbidden(Exception):
    """越权。ORCH 应转成 HTTP 403 `forbidden`，不要吞掉。"""

    status = 403
    code = FORBIDDEN

    def __init__(self, message, code=FORBIDDEN):
        super().__init__(message)
        self.code = code


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _as_list(value):
    return value if isinstance(value, list) else []


def _seat_actor(seat):
    """席位 → 该席位的默认演示身份（只用于目录与字符串解析，不含真实姓名）。"""
    return {
        "id": f"u-{seat}",
        "name": SEAT_LABELS[seat],
        "seat": seat,
        "role": "host" if seat == "host" else ("observer" if seat == "observer" else "participant"),
    }


def _directory():
    seeds = (
        ("u-host", "host", "host"),
        ("u-product", "product", "participant"),
        ("u-technology", "technology", "participant"),
        ("u-evidence", "evidence", "participant"),
        ("u-challenger", "challenger", "participant"),
        ("u-recorder", "recorder", "participant"),
        ("u-observer", "observer", "observer"),
    )
    return [{"id": actor_id, "name": SEAT_LABELS[seat], "seat": seat, "role": role}
            for actor_id, seat, role in seeds]


_ACTORS = {actor["id"]: actor for actor in _directory()}
# 字符串解析：id、seat 名、"host" 这类都会落到同一个 Actor。
_BY_ALIAS = {}
for _actor in _directory():
    _BY_ALIAS[_actor["id"]] = _actor
    _BY_ALIAS[_actor["seat"]] = _actor
    _BY_ALIAS[_actor["name"]] = _actor


def normalize(actor):
    """str | dict | None → Actor。

    None            → DEFAULT_ACTOR（契约 §4 的默认单人本地模式）
    "u-host"/"host" → 目录里对应的 Actor
    dict            → 校验 seat/role 在枚举内；缺 role 时按 seat 推导（不降级、不猜 host）
    其它            → 抛 Forbidden（**未知身份不许降级成 host**）
    """
    if actor is None:
        return dict(DEFAULT_ACTOR)
    if isinstance(actor, str):
        key = actor.strip()
        if not key:
            return dict(DEFAULT_ACTOR)
        found = _BY_ALIAS.get(key)
        if found is None:
            raise Forbidden(f"未知身份：{key}")
        return dict(found)
    if isinstance(actor, dict):
        seat = actor.get("seat")
        role = actor.get("role")
        if not isinstance(seat, str) or seat not in SEATS:
            raise Forbidden("身份缺少有效席位")
        if role is None:
            role = _seat_actor(seat)["role"]
        if not isinstance(role, str) or role not in ROLES:
            raise Forbidden("身份缺少有效角色")
        actor_id = actor.get("id")
        if not isinstance(actor_id, str) or not actor_id.strip():
            actor_id = f"u-{seat}"
        name = actor.get("name")
        if not isinstance(name, str) or not name.strip():
            name = SEAT_LABELS[seat]
        return {"id": actor_id.strip(), "name": name.strip(), "seat": seat, "role": role}
    raise Forbidden("身份格式无效")


def capabilities_of(actor):
    """该 Actor 实际拥有的能力列表（顺序同 CAPABILITIES 声明顺序）。"""
    try:
        who = normalize(actor)
    except Forbidden:
        return []
    return [name for name in CAPABILITIES if _matrix_allows(name, who, None)]


def _matrix_allows(capability, who, target):
    """只按 CAPABILITIES 表判断，不看 state。"""
    spec = CAPABILITIES.get(capability)
    if not isinstance(spec, dict):
        return False
    if "seat" in spec and who["seat"] not in spec["seat"]:
        return False
    if "role" in spec and who["role"] not in spec["role"]:
        return False
    if spec.get("self_only"):
        if target is None:
            # 未指定目标：视为"对自己席位操作"，席位已在 seat 白名单内即可。
            return who["seat"] in spec.get("seat", ())
        try:
            other = normalize(target)
        except Forbidden:
            return False
        # 只能对自己席位动手；换个席位（哪怕同角色）一律不算。
        return other["seat"] == who["seat"]
    return True


def describe_actors():
    """零参数！返回 7 个席位的目录，`app.py` 的 `/api/actors` 直接调用。"""
    return [{**actor, "capabilities": capabilities_of(actor)} for actor in _directory()]


def can(actor, capability, state, target=None):
    """是否允许该 Actor 在当前快照上做该能力。越权只返回 False，不抛。"""
    state = _as_dict(state)
    try:
        who = normalize(actor)
    except Forbidden:
        return False
    if not isinstance(capability, str) or capability not in CAPABILITIES:
        return False
    # 契约 §5 不变量 5：回放/历史模式任何写操作一律拒绝。
    if state.get("replay") is True and capability != "read":
        return False
    # 契约 §5 不变量 4：终态之后没有动作。
    if state.get("status") in TERMINAL_STATUSES and capability != "read":
        return False
    return _matrix_allows(capability, who, target)


def require(actor, capability, state, target=None):
    """越权抛 Forbidden；放行返回 None。ORCH 在 command() 入口调用。"""
    if can(actor, capability, state, target):
        return None
    if _as_dict(state).get("replay") is True:
        raise Forbidden("历史回放只读，不能执行写操作。", REPLAY_READONLY)
    try:
        who = normalize(actor)
    except Forbidden as exc:
        raise Forbidden(str(exc)) from None
    raise Forbidden(f"{who['name']}（{who['seat']}）无权执行 {capability}。")


def _open_objections(state):
    return [item for item in _as_list(state.get("objections"))
            if isinstance(item, dict) and item.get("status") == "open"]


def _state_actions(state):
    """把 engine._allowed 的语义搬到这里：状态 × 节点 → 候选动作集合。"""
    status = state.get("status")
    node = state.get("node")
    if status in TERMINAL_STATUSES or status == "running":
        return []
    if status == "paused":
        return ["resume", "cancel"]
    if status == "failed":
        return ["retry", "cancel"]
    if status == "waiting_human":
        return ["approve", "return", "pause", "cancel"]
    if status == "partial":
        # 契约 §5 O6：部分签收后只能补签或退回。
        return ["signoff_rest", "return", "pause", "cancel"]
    if status == "blocked":
        actions = ["return", "pause", "cancel"]
        rounds = state.get("round")
        max_rounds = state.get("max_rounds")
        if node == "N08" and any(item.get("type") != "value" for item in _open_objections(state)):
            actions.insert(0, "resolve_objection")
        elif node == "N11" and isinstance(max_rounds, int) and isinstance(rounds, int) and rounds < max_rounds:
            actions.insert(0, "retry")
        return actions
    if status == "ready":
        return ["advance", "pause", "cancel"]
    return []


def _action_capabilities(action, state):
    """动作 → 需要的能力（多选一即通过）。未知上下文返回空元组 = 谁都做不了。"""
    if action in ACTION_CAPABILITIES:
        return ACTION_CAPABILITIES[action]
    if action == "approve":
        waiting = _as_dict(state.get("waiting"))
        waiting_id = waiting.get("id")
        capability = WAITING_CAPABILITIES.get(waiting_id)
        return (capability,) if capability else ()
    if action == "resolve_objection":
        caps = []
        for item in _open_objections(state):
            capability = OBJECTION_CAPABILITIES.get(item.get("type"))
            if capability and capability not in caps:
                caps.append(capability)
        return tuple(caps)
    return ()


def allowed_commands(state, actor=None, target=None):
    """当前快照下该身份可用的动作（顺序稳定，去重）。

    契约 §5 不变量 4/5 由这里保证：
    - `status in {completed, cancelled}` → []
    - `state["replay"] is True` → []
    - 未知身份 → []（**不降级成 host**）
    """
    state = _as_dict(state)
    if not state:
        return []
    if state.get("replay") is True:
        return []
    if state.get("status") in TERMINAL_STATUSES:
        return []
    try:
        who = normalize(actor)
    except Forbidden:
        return []
    commands = []
    for action in _state_actions(state):
        capabilities = _action_capabilities(action, state)
        if not capabilities:
            continue
        if any(_matrix_allows(capability, who, target) for capability in capabilities):
            if action not in commands:
                commands.append(action)
    return commands


def describe_permissions():
    """演示/文档用：能力 → 允许的席位与角色。零参数，纯数据。"""
    rows = []
    for name, spec in CAPABILITIES.items():
        rows.append({
            "capability": name,
            "seats": list(spec.get("seat", [])),
            "roles": list(spec.get("role", [])),
            "self_only": bool(spec.get("self_only")),
        })
    return rows

"""事件构造、字段校验与校验和（契约 §2，DATA-02）。

本模块是事件形状的唯一出口：`store.append()` 调 `build()` 落库，TRACE 用
`checksum()` 比对重建结果，TEST 用 `validate()` 造断言。**不读写数据库**，
也**不 import store / engine / rules**（否则与 store 形成循环依赖）。

设计要点：

1. 封闭词表：`EVENT_TYPES` 与 `docs/CONTRACT.md` §2 逐字一致，29 个。
   `build()` 遇到词表外的 type 直接抛 `ValueError`——新增事件类型必须先改契约。
2. 字段：契约 §2 的 16 个键**永远都在**（未知写 `None`，绝不用 0 顶替），
   外加上层可选的 `content_visible`（脱敏标记提到顶层，方便 TEST 断言）。
3. `checksum` 只覆盖"业务内容"：`received_at` 与 `checksum` 本身不参与，
   否则读一次抖一次、永远校验不过（DATA.md §5 禁止事项 4）。
"""

from datetime import datetime, timezone
import hashlib
import json
import re

# ---------------------------------------------------------------- 词表与字段

# 契约 §2 的封闭词表。顺序按契约原文分组，便于与文档逐行对照。
EVENT_TYPES = (
    "run.created", "run.paused", "run.resumed", "run.cancelled", "run.completed", "run.forked",
    "node.started", "node.completed", "node.failed", "node.blocked", "gate.checked",
    "agent.started", "agent.completed", "agent.failed", "agent.absent", "agent.timeout",
    "proposals.released", "objection.raised", "objection.resolved", "discussion.reopened",
    "human.requested", "human.approved", "human.returned", "step.interrupted",
    "budget.exceeded", "evidence.linked", "delivery.committed", "delivery.tested",
    "delivery.reviewed",
)

# 必须存在且不得为空的字段（缺一个就不是合格事件）。
REQUIRED_FIELDS = ("seq", "id", "run_id", "type", "title", "timestamp", "received_at", "stage", "node")

# 老前端只认这几个键，任何改造都必须保留（契约 §2 末尾"向后兼容"）。
LEGACY_FIELDS = ("seq", "type", "title", "timestamp", "stage", "node", "details")

# 契约 §2 示例里的完整字段顺序（checksum 在 cause 之前）。
CONTRACT_FIELDS = (
    "seq", "id", "run_id", "type", "title", "timestamp", "received_at", "stage", "node",
    "parent_id", "related_ids", "object_id", "object_version", "input_snapshot_id",
    "checksum", "cause", "details",
)

# 事件里允许出现在顶层的可选键（不存在也不能是别的意思）。
OPTIONAL_FIELDS = ("content_visible",)

# 脱敏：content_visible=false 时，details 里出现这些"正文字段名"即为违规。
FORBIDDEN_WHEN_HIDDEN = frozenset({"proposal", "proposals", "summary", "rationale", "text"})

# 每个 type 的"谁触发、必带 details、因果怎么指"，同时被文档与 describe_types() 使用。
EVENT_META = {
    "run.created": {"label": "新建运行", "nodes": ("N01",), "details": ("to_node", "status"),
                    "parent": "无（首事件）", "related": "空；分支运行由 run.forked 关联"},
    "run.paused": {"label": "暂停派发", "nodes": (), "details": ("note",),
                   "parent": "不指", "related": "空"},
    "run.resumed": {"label": "恢复运行", "nodes": (), "details": ("status",),
                    "parent": "指向对应的 run.paused", "related": "空"},
    "run.cancelled": {"label": "取消运行", "nodes": (), "details": ("note",),
                      "parent": "不指", "related": "空"},
    "run.completed": {"label": "运行完成", "nodes": ("DEV-A",), "details": ("decision", "request_id"),
                      "parent": "指向最后一条 node.completed", "related": "签收决议 id"},
    "run.forked": {"label": "分支重跑", "nodes": (), "details": ("parent_run_id", "fork_seq", "fork_reason"),
                   "parent": "指向被分叉的 run.created", "related": "父运行 id"},
    "node.started": {"label": "节点开始", "nodes": ("全部节点",), "details": (),
                     "parent": "不指", "related": "空"},
    "node.completed": {"label": "节点完成", "nodes": ("全部节点",), "details": ("before", "after"),
                       "parent": "指向该节点 node.started", "related": "涉及产物 id"},
    "node.failed": {"label": "节点失败", "nodes": ("全部节点",), "details": ("reason",),
                    "parent": "指向该节点 node.started", "related": "失败 attempt id"},
    "node.blocked": {"label": "节点阻塞", "nodes": ("N08", "N11", "N13"), "details": ("objection_ids",),
                     "parent": "指向 gate.checked", "related": "阻塞异议 id"},
    "gate.checked": {"label": "门禁判定", "nodes": ("N11", "N12", "N13", "N14", "N15", "N02"),
                     "details": ("gate",), "parent": "指向上一个节点事件",
                     "related": "门禁相关产物/异议 id；object_id=GATE-<gid>"},
    "agent.started": {"label": "派发席位", "nodes": ("N01", "N04", "N06", "N12", "N13", "N14"),
                      "details": ("attempt_id", "role", "tier", "kind", "task_ids"),
                      "parent": "不指", "related": "task_ids"},
    "agent.completed": {"label": "席位返回", "nodes": ("N01", "N04", "N06", "N12", "N13", "N14"),
                        "details": ("attempt_id", "role", "model", "usage", "content_visible"),
                        "parent": "指向对应的 agent.started", "related": "attempt_id"},
    "agent.failed": {"label": "席位失败", "nodes": ("N01", "N04", "N06", "N12", "N13", "N14"),
                     "details": ("attempt_id", "role", "reason", "usage", "error_class"),
                     "parent": "指向对应的 agent.started", "related": "attempt_id"},
    "agent.absent": {"label": "席位缺席", "nodes": ("N01", "N04", "N06", "N12", "N13", "N14"),
                     "details": ("attempt_id", "role", "reason", "required"),
                     "parent": "指向对应的 agent.started", "related": "attempt_id"},
    "agent.timeout": {"label": "席位超时", "nodes": ("N01", "N04", "N06", "N12", "N13", "N14"),
                      "details": ("attempt_id", "role", "error_class", "usage"),
                      "parent": "指向对应的 agent.started", "related": "attempt_id"},
    "proposals.released": {"label": "提案统一公开", "nodes": ("N04",), "details": ("seats",),
                           "parent": "指向最后一条 agent.completed", "related": "提案产物 id"},
    "objection.raised": {"label": "登记异议", "nodes": ("N06",),
                         "details": ("objection_id", "type", "claim_id", "blocking"),
                         "parent": "指向对应 agent.completed", "related": "观点与提案 id"},
    "objection.resolved": {"label": "异议已处理", "nodes": ("N08", "N09"),
                           "details": ("objection_id", "decision_id"),
                           "parent": "指向对应 human.approved / 处理事件", "related": "异议 id + 决议 id"},
    "discussion.reopened": {"label": "重开讨论", "nodes": ("N06",), "details": ("round", "reason"),
                            "parent": "指向 objection.resolved", "related": "触发重开的异议 id"},
    "human.requested": {"label": "请求人工", "nodes": ("N02", "N09", "N15", "DEV-A"),
                        "details": ("request_id", "artifact_id"),
                        "parent": "指向上一个节点事件", "related": "待确认产物 id"},
    "human.approved": {"label": "人工确认", "nodes": ("N02", "N09", "N15", "DEV-A"),
                       "details": ("decision", "request_id"),
                       "parent": "指向对应 human.requested", "related": "决议 id + 产物 id"},
    "human.returned": {"label": "人工退回", "nodes": ("N02", "N09", "N13", "N15", "DEV-A"),
                       "details": ("decision",), "parent": "指向对应 human.requested",
                       "related": "决议 id"},
    "step.interrupted": {"label": "断电中断", "nodes": ("全部节点",), "details": ("reason",),
                         "parent": "不指", "related": "中断 attempt id"},
    "budget.exceeded": {"label": "预算超限", "nodes": ("全部节点",), "details": ("budget",),
                        "parent": "不指", "related": "空"},
    "evidence.linked": {"label": "证据关联", "nodes": ("DEV-C", "DEV-T", "DEV-R"),
                        "details": ("requirement_id", "artifact_id"),
                        "parent": "指向对应交付事件", "related": "需求 id + 产物 id"},
    "delivery.committed": {"label": "提交实现", "nodes": ("DEV-C",),
                           "details": ("commit_id", "base", "files"),
                           "parent": "指向 G5 事件", "related": "基线 id"},
    "delivery.tested": {"label": "模拟测试", "nodes": ("DEV-T",), "details": ("commit_id", "checks"),
                        "parent": "指向 delivery.committed", "related": "commit_id"},
    "delivery.reviewed": {"label": "模拟评审", "nodes": ("DEV-R",),
                          "details": ("commit_id", "scope"),
                          "parent": "指向 delivery.tested", "related": "commit_id + 测试 id"},
}

_ID_PATTERN = re.compile(r"^E-(\d+)$")
_ISO_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


class EventValidationError(ValueError):
    """事件字段不合格（build 阶段的硬错误，不做静默修复）。"""

    code = "invalid_event"


# ---------------------------------------------------------------- 基础工具


def utcnow():
    """统一时间格式：毫秒精度 + `+00:00`。TRACE 与前端都按它解析，别改。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def checksum(payload):
    """`"sha256:" + 64 hex`。排除 `checksum` 与 `received_at`（IO 抖动不进校验和）。"""
    body = {key: value for key, value in payload.items() if key not in ("checksum", "received_at")}
    return "sha256:" + hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def is_event_type(event_type):
    return event_type in EVENT_TYPES


def describe_types():
    """给文档 / UI / TEST 用的词表元数据（label / 触发节点 / details / 因果规则）。"""
    return [{"type": name, **EVENT_META[name]} for name in EVENT_TYPES]


def _parse_time(value):
    if not isinstance(value, str) or not _ISO_PATTERN.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


# ---------------------------------------------------------------- 构造


def build(seq, run_id, event_type, title, *, stage, node, details=None, parent_id=None,
          related_ids=None, object_id=None, object_version=None, input_snapshot_id=None,
          cause=None, received_at=None, content_visible=None):
    """按契约 §2 的字段顺序产出一个事件 dict（含 checksum）。

    未知一律写 `None`（JSON 里是 `null`），**不许写 0**——"没有这个版本"和
    "第 0 版"是两件事。
    """
    if event_type not in EVENT_TYPES:
        raise EventValidationError(
            f"事件类型 {event_type!r} 不在契约 §2 的封闭词表里；新增类型须先改 docs/CONTRACT.md"
        )
    if type(seq) is not int or seq < 1:
        raise EventValidationError("seq 必须是 >= 1 的整数")
    if not isinstance(run_id, str) or not run_id:
        raise EventValidationError("run_id 必须是非空字符串")
    if not isinstance(title, str) or not title.strip():
        raise EventValidationError("title 必须是非空字符串")
    if not isinstance(stage, str) or not stage:
        raise EventValidationError("stage 必须是非空字符串")
    if not isinstance(node, str) or not node:
        raise EventValidationError("node 必须是非空字符串")
    if details is not None and not isinstance(details, dict):
        raise EventValidationError("details 必须是对象")

    stamp = utcnow()
    related = [] if related_ids is None else [str(item) for item in related_ids]
    if content_visible is None and isinstance(details, dict):
        content_visible = details.get("content_visible")

    body = {
        "seq": seq,
        "id": f"E-{seq}",
        "run_id": run_id,
        "type": event_type,
        "title": title,
        "timestamp": stamp,
        "received_at": received_at or stamp,
        "stage": stage,
        "node": node,
        "parent_id": parent_id,
        "related_ids": related,
        "object_id": object_id,
        "object_version": object_version,
        "input_snapshot_id": input_snapshot_id,
        "cause": cause,
        "details": dict(details or {}),
    }
    if content_visible is not None:
        # 脱敏标记同时留在顶层，TEST 与 UI 不用翻 details。
        body["content_visible"] = bool(content_visible)
    # checksum 落在 input_snapshot_id 之后、cause 之前，与契约 §2 的示例键序一致。
    digest = checksum(body)
    event = {}
    for key in CONTRACT_FIELDS:
        event[key] = digest if key == "checksum" else body[key]
    if content_visible is not None:
        event["content_visible"] = bool(content_visible)
    return event


# ---------------------------------------------------------------- 校验


def validate(event, prev_seq=None):
    """返回问题列表，空列表 = 合格。**不抛异常**，调用方自己决定怎么处理。"""
    problems = []
    if not isinstance(event, dict):
        return ["事件必须是 dict"]

    for field in REQUIRED_FIELDS:
        if field not in event:
            problems.append(f"缺少必需字段 {field}")
        elif event[field] is None or event[field] == "":
            problems.append(f"必需字段 {field} 为空")

    seq = event.get("seq")
    if type(seq) is not int or seq < 1:
        problems.append("seq 必须是 >= 1 的整数")
        seq = None

    if seq is not None and event.get("id") != f"E-{seq}":
        problems.append(f"id 必须等于 E-{seq}，实际为 {event.get('id')!r}")

    if prev_seq is not None and seq is not None and seq != prev_seq + 1:
        problems.append(f"seq 不连续：期望 {prev_seq + 1}，实际 {seq}")

    if "type" in event and event.get("type") not in EVENT_TYPES:
        problems.append(f"type {event.get('type')!r} 不在封闭词表内")

    if not isinstance(event.get("run_id"), str):
        problems.append("run_id 必须是字符串")
    elif event.get("run_id") == "":
        problems.append("run_id 不得为空")

    for field in ("title", "stage", "node"):
        value = event.get(field)
        if value is not None and not isinstance(value, str):
            problems.append(f"{field} 必须是字符串")

    for field in ("timestamp", "received_at"):
        if field in event and _parse_time(event.get(field)) is None:
            problems.append(f"{field} 不是合法的带时区 ISO 时间")

    parent = event.get("parent_id")
    if parent is not None:
        if not isinstance(parent, str):
            problems.append("parent_id 必须是字符串或 null")
        else:
            matched = _ID_PATTERN.match(parent)
            if matched is None:
                problems.append(f"parent_id {parent!r} 不是 E-<seq> 形式")
            elif seq is not None and int(matched.group(1)) >= seq:
                problems.append(f"parent_id {parent} 指向未来或自身（seq={seq}）")

    related = event.get("related_ids")
    if related is not None and not isinstance(related, list):
        problems.append("related_ids 必须是列表")
    elif isinstance(related, list) and any(not isinstance(item, str) for item in related):
        problems.append("related_ids 的元素必须是字符串")

    version = event.get("object_version")
    if version is not None:
        if type(version) is not int or version < 1:
            problems.append("object_version 必须是 >= 1 的整数或 null（未知不是 0）")

    snapshot_id = event.get("input_snapshot_id")
    if snapshot_id is not None and not isinstance(snapshot_id, str):
        problems.append("input_snapshot_id 必须是字符串或 null")

    cause = event.get("cause")
    if cause is not None and not isinstance(cause, str):
        problems.append("cause 必须是字符串或 null")

    details = event.get("details", {})
    if not isinstance(details, dict):
        problems.append("details 必须是对象")
        details = {}

    hidden = event.get("content_visible") is False or details.get("content_visible") is False
    if hidden:
        leaked = sorted(FORBIDDEN_WHEN_HIDDEN & set(details))
        if leaked:
            problems.append(f"content_visible=False 时 details 不得带正文字段：{', '.join(leaked)}")

    recorded = event.get("checksum")
    if not isinstance(recorded, str) or not recorded.startswith("sha256:"):
        problems.append("checksum 缺失或格式不是 sha256:<hex>")
    elif len(recorded) != 7 + 64:
        problems.append("checksum 长度不对（应为 sha256: + 64 hex）")
    elif recorded != checksum(event):
        problems.append("checksum 与内容不匹配（事件被改过或 received_at 参与了校验）")

    return problems

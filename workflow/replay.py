"""TRACE · 历史重建、版本差异、分支重跑与证据索引（契约 §6）。

四条通道，一条红线：

* `rebuild(store, run_id, seq)` —— 从检查点 + 增量把某条事件序号那一刻的运行状态
  只读重建出来，并报告缺口。
* `diff(store, run_id, a, b)` —— 两个历史版本之间到底变了什么（六类字段 + 人话影响）。
* `branch(store, engine, run_id, seq, reason)` —— 从某条事件处分叉出一个**新运行**，
  父运行的任何一行都不动。
* `evidence_index(store, run_id)` —— 从需求出发把观点 / 提案 / 提交 / 测试 / 评审 / 签收
  串成一条链，半成品也能出结果。

**红线（契约 §6 首条）**：回放不产生新事件、不重新请求模型、不重做人工决定。
所以本模块只有 `rebuild / diff / evidence_index` 是纯读；唯一的写入点在 `branch`
里，且只写新 run_id 那几行。历史门禁结论一律原样带出（`gates[].rule_version`
区分规则版本），绝不拿当前规则重算历史。

字段命名口径：id 用英文，文案用中文；未知一律 `None`，缺口一律 `[]`
（`unknown != 0`，`没有确认` != `确认了 0 项`）。
"""

from copy import deepcopy
from uuid import uuid4

from .store import MAX_EVENTS_PER_CALL, VersionConflict, utcnow

# 每次 rebuild 最多回溯多少条事件（超出按分页拉，见 _all_events）。
_PAGE = MAX_EVENTS_PER_CALL
# integrity 逐版本探测的上限：超过就不猜，把 missing_snapshots 标成未知。
_INTEGRITY_PROBE_LIMIT = 200
# 引擎注入到接口返回里的展示字段，重建时不属于"状态"本身，要剥掉。
_VIEW_KEYS = ("events", "phases", "allowed_actions", "usage", "node_label", "replay", "readonly")
_SECTIONS = ("scalars", "gates", "objections", "stances", "artifacts", "confirmations")


class ReplayUnavailable(Exception):
    """该历史时点无法回放（事件编号不存在 / 运行不存在 / 事件链断裂无法重建）。

    `app.py` 会把它映射成 409 `replay_unavailable`，与 500 区分开：
    "你问的那个点不存在"是**可解释的拒绝**，不是服务器坏了。
    """

    code = "replay_unavailable"

    def __init__(self, message, run_id=None, seq=None):
        super().__init__(message)
        self.run_id = run_id
        self.seq = seq


# ------------------------------------------------------------------ 读事件


def _all_events(store, run_id):
    """按页拉全量事件（`store.events` 单次有上限），按 seq 升序去重。"""
    collected, cursor = [], 0
    while True:
        batch = store.events(run_id, after=cursor)
        if not batch:
            break
        collected.extend(batch)
        highest = max(event["seq"] for event in batch)
        if highest <= cursor:
            break
        cursor = highest
        if len(batch) < _PAGE:
            break
    seen, ordered = set(), []
    for event in sorted(collected, key=lambda item: item["seq"]):
        if event["seq"] in seen:
            continue
        seen.add(event["seq"])
        ordered.append(event)
    return ordered


def _require_run(store, run_id):
    """运行存在性检查；不存在就明确报"这里没有东西可回放"。"""
    current = store.get(run_id)
    if current is None:
        raise ReplayUnavailable(f"没有找到运行 {run_id!r}，无法回放。", run_id=run_id)
    return current


def _clean(state):
    """剥掉下划线私有键与接口展示键，得到"状态本身"。"""
    if not isinstance(state, dict):
        return {}
    return {
        key: deepcopy(value)
        for key, value in state.items()
        if not key.startswith("_") and key not in _VIEW_KEYS
    }


def _checkpoint_base(store, run_id, seq):
    """选 ≤ seq 的最近检查点作为重放起点；没有就返回 `None`（退化成兜底读取）。

    `store.get(run_id, at=k)` 的读取顺序是 DATA 写死的：
    检查点命中 → 最近检查点 + 逐条增量 → 老 `events.snapshot` 兜底。
    这里不复刻那套逻辑（复刻就等于有两份真相），只把 DATA 选中的起点**报出来**，
    让"这次重建是从哪一份快照接上去的"可核对。
    """
    best = None
    for checkpoint in store.checkpoints_after(run_id, 0):
        if checkpoint["seq"] <= seq:
            best = checkpoint
        else:
            break
    return best


# ------------------------------------------------------------------ F1 重建


def rebuild(store, run_id, seq=None):
    """只读重建"第 seq 条事件之后"的运行状态（契约 §6）。

    `seq=None` 表示当前版本（`branch` 造完新运行后要读回最新状态时会用到）。

    缺口语义（契约 §6 / TRACE F1）：

    * `seq` 之前有缺号 → `complete=False`，`gaps` 列出全部缺号，**不抛异常**，
      仍然给出尽力重建的部分状态（"能回放多少给多少"比"什么都没有"有用）。
    * `seq` 这条事件本身不存在（被删 / 还没发生）→ `gaps` 含它，`state` 取
      最近可用版本；仍不抛异常。
    * 只有"整个运行不存在"或"编号不是正整数"才抛 `ReplayUnavailable`。

    返回值里 `replay=True` 与 `allowed_actions=[]` 是契约 §5 不变量 5 的硬约束：
    回放态不许出现任何可写动作。
    """
    current = _require_run(store, run_id)
    highest = current.get("version")
    if seq is None:
        seq = highest
    if type(seq) is not int or seq < 1:
        raise ReplayUnavailable("回放的事件编号必须是 >= 1 的整数。", run_id=run_id, seq=seq)

    events = _all_events(store, run_id)
    present = {event["seq"] for event in events}
    missing = [gap for gap in _gaps(store, run_id) if gap < seq]
    if seq not in present:
        missing = sorted(set(missing) | {seq})
    complete = not missing

    # 目标版本缺失时退到最近可用版本；连一条都没有就只能给空状态。
    effective, state = None, None
    if seq in present:
        effective, state = seq, store.get(run_id, at=seq)
    if state is None:
        for fallback in sorted(present, reverse=True):
            if fallback >= seq:
                continue
            state = store.get(run_id, at=fallback)
            if state is not None:
                effective = fallback
                break
            missing = sorted(set(missing) | {fallback})

    checkpoint = _checkpoint_base(store, run_id, effective or seq)
    replayed = [
        event for event in events
        if effective is not None and checkpoint is not None
        and checkpoint["seq"] < event["seq"] <= effective
    ]
    at_event = next((event for event in events if event["seq"] == effective), None)

    if state is None:
        # 一条也读不出来：仍然返回结构化结果，让界面能显示"这个点没有了"。
        return {
            "run_id": run_id, "seq": seq, "complete": False, "gaps": missing,
            "version": None, "replay": True, "allowed_actions": [], "state": {},
            "at_event": None, "readonly": True,
            "source": {
                "checkpoint": None, "checkpoint_seq": None, "replayed_events": 0,
                "events_available": len(events), "max_seq": highest, "resolved_seq": None,
                "degraded": True,
            },
        }

    clean = _clean(state)
    return {
        "run_id": run_id,
        "seq": seq,
        "complete": complete,
        "gaps": missing,
        "version": clean.get("version"),
        "replay": True,
        "allowed_actions": [],
        "state": clean,
        "at_event": _event_head(at_event),
        "readonly": True,
        "source": {
            "checkpoint": f"S-{checkpoint['seq']}" if checkpoint else None,
            "checkpoint_seq": checkpoint["seq"] if checkpoint else None,
            "replayed_events": len(replayed),
            "events_available": len(events),
            "max_seq": highest,
            "resolved_seq": effective,
            "degraded": False,
            "checksum": checkpoint.get("checksum") if checkpoint else None,
        },
    }


def _gaps(store, run_id):
    """缺号（升序）。DATA 没就绪时退化成空列表，不让回放整体不可用。"""
    reader = getattr(store, "gaps", None)
    return list(reader(run_id) or []) if callable(reader) else []


def _event_head(event):
    if not isinstance(event, dict):
        return None
    return {
        "seq": event.get("seq"), "id": event.get("id"), "type": event.get("type"),
        "title": event.get("title"), "timestamp": event.get("timestamp"),
        "stage": event.get("stage"), "node": event.get("node"),
    }


def integrity(store, run_id):
    """完整性自检：缺口 + 每个版本能否取回 + checksum 是否可信。

    `missing_snapshots` 是"有事件但快照链断在这里"的版本号；超过探测上限就
    返回 `None` 并把 `probed` 标 False —— 未知就写未知，不写"没问题"。
    """
    current = _require_run(store, run_id)
    gaps = _gaps(store, run_id)
    events = _all_events(store, run_id)
    verify = None
    checker = getattr(store, "verify", None)
    if callable(checker):
        verify = checker(run_id)

    probes = [event["seq"] for event in events]
    probed = len(probes) <= _INTEGRITY_PROBE_LIMIT
    missing, checked = [], 0
    if probed:
        for seq in probes:
            checked += 1
            if store.get(run_id, at=seq) is None:
                missing.append(seq)

    checksums_ok = verify.get("ok") if isinstance(verify, dict) else None
    complete = not gaps and (not missing if probed else True)
    verified = None
    if checksums_ok is not None and probed:
        verified = bool(checksums_ok and complete)
    return {
        "run_id": run_id,
        "complete": complete,
        "gaps": gaps,
        "missing_snapshots": missing if probed else None,
        "verified": verified,
        "probed": probed,
        "checked": checked if probed else None,
        "max_seq": current.get("version"),
        "checksums": verify,
    }


# ------------------------------------------------------------------ F2 差异


_MISSING = object()

# 每类对象比对哪些字段；第一个字段是"能当人话 id 用"的标识位。
_LIST_FIELDS = {
    "gates": ("id", "passed", "verdict", "blocking", "rule_version"),
    "objections": ("id", "type", "status", "blocking", "round", "decision_id"),
    "stances": ("role", "stance", "round"),
    "artifacts": ("kind", "version", "title"),
    "decisions": ("id", "node", "action", "scope", "scope_items", "spec_version"),
    "confirmations": ("id", "action", "scope", "scope_items"),
}

# 新增/消失的对象：用"最能说明这是什么"的那个字段作路径，符合契约 §6 的写法。
_ANCHOR = {
    "gates": "passed", "objections": "status", "stances": "stance",
    "artifacts": "kind", "decisions": "action", "confirmations": "action",
}


def _entry(path, before, after, section, ref=None):
    """产出一条字段差异；`_MISSING` 在输出里一律变成 `None` + added/removed。"""
    if before is _MISSING:
        kind, before = "added", None
    elif after is _MISSING:
        kind, after = "removed", None
    else:
        kind = "changed"
    return {
        "path": path, "before": deepcopy(before), "after": deepcopy(after),
        "kind": kind, "section": section, "ref": ref,
    }


def _ref(item):
    if not isinstance(item, dict):
        return None
    for key in ("id", "role", "kind"):
        value = item.get(key)
        if isinstance(value, str):
            return value
    return None


def _list_fields(before, after, section):
    """按下标配对同一类对象，逐字段比较。

    这五类列表在引擎里都是**只追加**（`artifacts` / `gates` / `objections` /
    `decisions`）或整段替换（`stances` 每轮重建），所以下标对齐是真实的对齐，
    不是硬凑：同一个下标在两边指向的就是同一条历史。
    """
    fields = []
    left = before if isinstance(before, list) else []
    right = after if isinstance(after, list) else []
    names = _LIST_FIELDS[section]
    common = min(len(left), len(right))
    for index in range(common):
        old, new = left[index], right[index]
        if not isinstance(old, dict) or not isinstance(new, dict):
            if old != new:
                fields.append(_entry(f"{section}[{index}]", old, new, section, _ref(old)))
            continue
        anchor = _ANCHOR.get(section, names[0])
        for name in names:
            old_value = old.get(name, _MISSING)
            new_value = new.get(name, _MISSING)
            if old_value == new_value:
                continue
            fields.append(_entry(
                f"{section}[{index}].{name}", old_value, new_value, section,
                new.get(anchor) if new.get(anchor) is not None else old.get(anchor),
            ))
    for index in range(common, len(right)):
        item = right[index]
        if section == "confirmations":
            # 确认记录的真实载体是 decisions[]；confirmations[] 只做镜像，不重复报。
            continue
        fields.append(_entry(f"{section}[{index}].{_ANCHOR[section]}", _MISSING,
                             _dig(item, _ANCHOR[section]), section, _ref(item)))
        fields.append(_entry(f"{section}[{index}].{names[1]}", _MISSING,
                             _dig(item, names[1]), section, _ref(item)))
    for index in range(common, len(left)):
        item = left[index]
        if section == "confirmations":
            continue
        fields.append(_entry(f"{section}[{index}].{_ANCHOR[section]}",
                             _dig(item, _ANCHOR[section]), _MISSING, section, _ref(item)))
        fields.append(_entry(f"{section}[{index}].{names[1]}",
                             _dig(item, names[1]), _MISSING, section, _ref(item)))
    return fields


def _dig(item, name):
    return item.get(name) if isinstance(item, dict) else None


def _scalar_fields(before, after):
    """stage / node / status 是契约点名的三项，round 与提案公开状态顺带一起看。"""
    fields = []
    for name in ("stage", "node", "status", "round", "proposal_release"):
        old = before.get(name, _MISSING)
        new = after.get(name, _MISSING)
        if old != new:
            fields.append(_entry(name, old, new, "scalars"))
    old_waiting = _dig(before.get("waiting"), "id")
    new_waiting = _dig(after.get("waiting"), "id")
    if old_waiting != new_waiting:
        fields.append(_entry("waiting.id", old_waiting, new_waiting, "scalars", new_waiting or old_waiting))
    return fields


def diff(store, run_id, a, b):
    """两个历史版本之间的字段差异与人话影响（契约 §6）。

    覆盖六类：`stage/node/status`、`gates`、`objections`、`stances`、
    `artifacts`、`confirmations`（人工确认的真实载体是 `decisions[]`，
    `confirmations[]` 有镜像记录时一并比）。

    `a == b` → `fields: []`、`impact: []`（不是错误）；
    `a`/`b` 任一事件不存在 → `ReplayUnavailable`。
    """
    _require_run(store, run_id)
    if type(a) is not int or type(b) is not int or a < 1 or b < 1:
        raise ReplayUnavailable("差异比较需要两个 >= 1 的事件序号。", run_id=run_id)
    for seq in (a, b):
        if store.get(run_id, at=seq) is None:
            raise ReplayUnavailable(f"事件 #{seq} 不存在，无法比较。", run_id=run_id, seq=seq)

    before = _clean(store.get(run_id, at=a))
    after = _clean(store.get(run_id, at=b))
    if a == b:
        return {
            "run_id": run_id, "a": a, "b": b, "fields": [], "impact": [],
            "summary": {"a": _summary(before), "b": _summary(after), "changed_sections": {}},
            "complete": {"a": True, "b": True},
            "notes": ["两次取的是同一条事件，没有差异。"],
        }

    fields = _scalar_fields(before, after)
    for section in ("gates", "objections", "stances", "artifacts", "decisions"):
        fields.extend(_list_fields(before.get(section), after.get(section), section))
    fields.extend(_list_fields(before.get("confirmations"), after.get("confirmations"), "confirmations"))

    changed = {section: 0 for section in _SECTIONS}
    for item in fields:
        changed[item["section"]] = changed.get(item["section"], 0) + 1

    gaps = _gaps(store, run_id)
    return {
        "run_id": run_id, "a": a, "b": b,
        "fields": fields,
        "impact": _impacts(before, after),
        "summary": {"a": _summary(before), "b": _summary(after), "changed_sections": changed},
        # 比较本身不因缺口失败，但要如实告诉调用方这两个点的链条完不完整。
        "complete": {
            "a": not [gap for gap in gaps if gap < a],
            "b": not [gap for gap in gaps if gap < b],
        },
        "notes": [],
    }


def _summary(state):
    gates = [item for item in state.get("gates") or [] if isinstance(item, dict)]
    return {
        "version": state.get("version"),
        "stage": state.get("stage"), "node": state.get("node"), "status": state.get("status"),
        "round": state.get("round"),
        "artifacts": len(state.get("artifacts") or []),
        "objections": len(state.get("objections") or []),
        "decisions": len(state.get("decisions") or []),
        "gates": [{"id": item.get("id"), "passed": item.get("passed")} for item in gates],
    }


def _last_gates(state):
    """每个门最后一次的结论（G1 会因每轮求值出现多条，取最后一条）。"""
    last = {}
    for gate in state.get("gates") or []:
        if isinstance(gate, dict) and isinstance(gate.get("id"), str):
            last[gate["id"]] = gate
    return last


def _impacts(before, after):
    """把字段差异翻译成"这意味着什么"。契约要求至少 5 条规则，这里 9 条。"""
    impacts = []
    verdict = {True: "通过", False: "未通过"}

    # 1. 门禁结论翻转 / 新增门禁记录
    old_gates, new_gates = _last_gates(before), _last_gates(after)
    for gate_id in sorted(set(old_gates) | set(new_gates)):
        old, new = old_gates.get(gate_id), new_gates.get(gate_id)
        if old and new and old.get("passed") != new.get("passed"):
            impacts.append({
                "kind": "gate",
                "label": f"{gate_id} 由{verdict.get(old.get('passed'), '未知')}变为"
                         f"{verdict.get(new.get('passed'), '未知')}",
                "refs": [gate_id],
            })
        elif old is None and new is not None:
            impacts.append({
                "kind": "gate",
                "label": f"新增门禁记录 {gate_id}（{verdict.get(new.get('passed'), '结论未知')}）",
                "refs": [gate_id],
            })

    # 2. 运行状态变化（阻塞解除、进入等待、走到终态）
    if before.get("status") != after.get("status"):
        impacts.append({
            "kind": "status",
            "label": f"运行状态由 {before.get('status')} 变为 {after.get('status')}",
            "refs": [str(before.get("status")), str(after.get("status"))],
        })

    # 3. 阶段推进 / 回退（"变为"而不是"推进"，回退时也不说错话）
    if before.get("stage") != after.get("stage"):
        impacts.append({
            "kind": "stage",
            "label": f"阶段由 {before.get('stage')} 变为 {after.get('stage')}"
                     f"（{before.get('node')} → {after.get('node')}）",
            "refs": [str(before.get("stage")), str(after.get("stage"))],
        })

    # 4. 讨论轮次推进
    old_round, new_round = before.get("round"), after.get("round")
    if type(old_round) is int and type(new_round) is int and new_round > old_round:
        impacts.append({
            "kind": "round",
            "label": f"讨论进入第 {new_round} 轮（原第 {old_round} 轮）",
            "refs": [f"R{old_round}", f"R{new_round}"],
        })

    # 5. 异议被关闭
    old_objs = {item.get("id"): item for item in before.get("objections") or [] if isinstance(item, dict)}
    for item in after.get("objections") or []:
        if not isinstance(item, dict):
            continue
        old = old_objs.get(item.get("id"))
        if old and old.get("status") != item.get("status") and item.get("status") == "resolved":
            impacts.append({
                "kind": "objection",
                "label": f"异议 {item.get('id')} 已关闭（{item.get('type')}，"
                         f"{'阻塞' if item.get('blocking') else '不阻塞'}）",
                "refs": [item.get("id"), item.get("decision_id")],
            })

    # 6. 需求基线被签收
    baseline = _new_artifact(after, before, "baseline")
    if baseline:
        confirmation = (baseline.get("content") or {}).get("confirmation") or {}
        impacts.append({
            "kind": "baseline",
            "label": "需求基线被签收",
            "refs": [baseline.get("id"), confirmation.get("id")],
        })

    # 7. 需求规格改版
    old_spec = _latest_artifact(before, "specification")
    new_spec = _latest_artifact(after, "specification")
    if old_spec and new_spec and old_spec.get("version") != new_spec.get("version"):
        impacts.append({
            "kind": "specification",
            "label": f"需求规格由第 {old_spec.get('version')} 版修订为第 {new_spec.get('version')} 版",
            "refs": [new_spec.get("id")],
        })

    # 8. 原型交付被确认
    delivery = _new_artifact(after, before, "delivery_acceptance")
    if delivery:
        confirmation = (delivery.get("content") or {}).get("confirmation") or {}
        impacts.append({
            "kind": "delivery",
            "label": "原型交付已验收",
            "refs": [delivery.get("id"), confirmation.get("id")],
        })

    # 9. 新增人工决定 / 新增产物
    old_decisions = len(before.get("decisions") or [])
    new_decisions = after.get("decisions") or []
    for decision in new_decisions[old_decisions:]:
        if not isinstance(decision, dict):
            continue
        impacts.append({
            "kind": "decision",
            "label": f"新增人工决定 {decision.get('id')}（{decision.get('action')}"
                     f"，scope={decision.get('scope')}）",
            "refs": [decision.get("id"), decision.get("artifact_id")],
        })

    old_kinds = {item.get("kind") for item in before.get("artifacts") or [] if isinstance(item, dict)}
    fresh = [item for item in after.get("artifacts") or []
             if isinstance(item, dict) and item.get("kind") not in old_kinds]
    if fresh:
        impacts.append({
            "kind": "artifact",
            "label": f"新增 {len(fresh)} 个产物（{'、'.join(str(item.get('kind')) for item in fresh)}）",
            "refs": [item.get("id") for item in fresh],
        })
    return impacts


def _latest_artifact(state, kind):
    for artifact in reversed(state.get("artifacts") or []):
        if isinstance(artifact, dict) and artifact.get("kind") == kind:
            return artifact
    return None


def _new_artifact(after, before, kind):
    """`after` 里存在、`before` 里不存在的该类型产物。"""
    old_ids = {item.get("id") for item in before.get("artifacts") or [] if isinstance(item, dict)}
    for artifact in after.get("artifacts") or []:
        if isinstance(artifact, dict) and artifact.get("kind") == kind and artifact.get("id") not in old_ids:
            return artifact
    return None


# ------------------------------------------------------------------ F4 分支


def branch(store, *args, reason=None, engine=None):
    """从 `seq` 处分叉出一个新运行，父运行**一行都不动**（契约 §5 O7）。

    调用形状兼容两种（`app.py` 走前者，契约 §6 与 TEST 可能走后者）：

        branch(store, engine, run_id, seq, reason="…")   # app.py L223-224
        branch(store, run_id, seq, reason, engine=…)     # 早期写法

    步骤：重建 fork 点 → 深拷贝 → 换新 run_id、把 `parent_run_id/fork_seq/
    fork_reason` 写进状态 → 版本归零 → 第 1 条事件就是 `run.forked`。

    新运行**不能续用父的 seq**：序号是每条运行自己的单调计数，续号会让
    `gaps()` 把新运行判成缺一大段。
    """
    engine, run_id, seq, reason = _fork_arguments(args, reason, engine)
    if not isinstance(reason, str) or not reason.strip():
        raise ReplayUnavailable("分叉必须填写理由（fork_reason 不能为空）。", run_id=run_id, seq=seq)
    reason = reason.strip()
    if len(reason) > 2000:
        raise ReplayUnavailable("分叉理由过长（上限 2000 字）。", run_id=run_id, seq=seq)
    if type(seq) is not int or seq < 1:
        raise ReplayUnavailable("分叉点必须是 >= 1 的事件序号。", run_id=run_id, seq=seq)

    parent = _require_run(store, run_id)
    parent_version_before = parent.get("version")
    parent_events_before = len(_all_events(store, run_id))

    base = rebuild(store, run_id, seq)
    if not base["complete"]:
        # 分叉点的链条断了就不许猜：宁可拒绝，也不能凭残缺快照造一个假运行。
        raise ReplayUnavailable(
            f"分叉点 #{seq} 的事件链不完整（缺口 {base['gaps']}），无法据此重建新运行。",
            run_id=run_id, seq=seq,
        )

    state = deepcopy(base["state"])
    for key in list(state):
        if key.startswith("_"):
            state.pop(key)
    new_id = _new_run_id(store)
    state.update({
        "id": new_id,
        "version": 0,
        "parent_run_id": run_id,
        "fork_seq": seq,
        "fork_reason": reason,
        "forked_at": utcnow(),
        "fork_event": f"E-{seq}",
        "error": None,
    })
    # 分叉出来的运行没有在途调用：running 一律收敛成 ready，attempts 里那条
    # 未完成的调用如实标 failed（不是把它当成成功，也不是删掉）。
    if state.get("status") == "running":
        state["status"] = "ready"
    for attempt in state.get("attempts") or []:
        if isinstance(attempt, dict) and attempt.get("status") == "running":
            attempt.update(status="failed", finished_at=utcnow(),
                           error="分叉点重放：原始调用在父运行里未收尾")

    artifact_ids = [item.get("id") for item in state.get("artifacts") or [] if isinstance(item, dict)]
    event = store.append(
        state, "run.forked",
        f"从 {run_id} 的第 {seq} 条事件分叉：{reason}",
        {
            "parent_run_id": run_id,
            "fork_seq": seq,
            "fork_reason": reason,
            "parent_event": f"E-{seq}",
            "parent_version": parent_version_before,
            "carried_artifacts": len(artifact_ids),
            "carried_objections": len(state.get("objections") or []),
        },
        # 契约 §2：因果不靠时间戳。跨运行引用是唯一例外（见 docs/demo.md §6）。
        parent_id=f"E-{seq}",
        related_ids=[run_id],
        object_id=f"FORK-{new_id}",
        object_version=1,
        cause=f"fork:{run_id}@{seq}",
    )

    parent_after = store.get(run_id)
    parent_version_after = parent_after.get("version") if parent_after else None
    if parent_version_after != parent_version_before or len(_all_events(store, run_id)) != parent_events_before:
        # 覆盖父运行是 O7 的红线，真出现了必须当场炸，而不是留个脏库继续跑。
        raise ReplayUnavailable(
            f"分叉过程中父运行 {run_id} 被改动（version {parent_version_before}→{parent_version_after}），已中止。",
            run_id=run_id, seq=seq,
        )

    result = {}
    if engine is not None:
        try:
            result = engine.get_run(new_id)
        except Exception as exc:  # 编排层读不回来也要给出可用的新运行信息
            result = {}
            read_error = f"{type(exc).__name__}: {exc}"
        else:
            read_error = None
    else:
        read_error = None
    if not result:
        result = rebuild(store, new_id, None)["state"]
        result["allowed_actions"] = []

    result["fork"] = {
        "parent_run_id": run_id,
        "parent_version_before": parent_version_before,
        "parent_version_after": parent_version_after,
        "parent_events_before": parent_events_before,
        "parent_events_after": len(_all_events(store, run_id)),
        "fork_seq": seq,
        "fork_reason": reason,
        "fork_event_id": event.get("id"),
        "parent_event": f"E-{seq}",
        "carried_artifacts": len(artifact_ids),
        "engine_read": "ok" if read_error is None else "fallback",
    }
    if read_error:
        result["fork"]["engine_read_error"] = read_error
    result["readonly"] = False
    return result


def _fork_arguments(args, reason, engine):
    """拆 `(engine|run_id, run_id|seq, seq|reason)` 两种位置参数写法。"""
    positional = list(args)
    if positional and _looks_like_engine(positional[0]):
        engine = positional.pop(0)
    if len(positional) < 2:
        raise ReplayUnavailable("分叉需要 run_id 与事件序号。")
    run_id, seq = positional[0], positional[1]
    if len(positional) >= 3 and reason is None:
        reason = positional[2]
    return engine, run_id, seq, reason


def _looks_like_engine(value):
    """只靠形状判断，不 import 引擎（避免循环依赖）。"""
    return hasattr(value, "get_run") and hasattr(value, "store")


def _new_run_id(store):
    """生成一个当前库里不存在的 12 位 id（撞了就重来，绝不覆盖同 id 的运行）。"""
    for _ in range(8):
        candidate = uuid4().hex[:12]
        if store.get(candidate) is None:
            return candidate
    raise ReplayUnavailable("无法分配新的运行标识，请重试。")


# 分支写库时可能撞上一次并发写（VersionConflict）：在 _fork 里重试，这里只做兼容导出。
_FORK_RETRY = 3


# ------------------------------------------------------------------ F3 证据链


def evidence_index(store, run_id):
    """从需求反查整条交付链（契约 §6，UI"从交付反查需求"的唯一出口）。

    链条：`requirements[]` → `source_id`（观点或方案）→ 观点的 `source_ids`
    （提案）→ `implementation.tasks[].requirement_id` → `implementation_test
    .checks[]` → `implementation_review` → `baseline.confirmation`。

    半成品必须能出结果：只跑到 S1 的运行返回 `requirements: []`、`orphans`
    列出已产生的观点；任何一环缺失都进 `broken`，**不抛异常**。

    关于 `commit`：契约 §5 O5 要求 DEV-C 产出 `commits: [{id, base, files,
    summary}]`，当前编排层还没有这个字段，所以这里如实返回 `commit: null` 并
    在 `notes` 里标出 —— 不拿实现交接单的 id 冒充提交号（未知不等于 0）。
    """
    current = _require_run(store, run_id)
    state = _clean(current)
    gaps = _gaps(store, run_id)

    claims = _claims(state)
    claim_map = {item["id"]: item for item in claims if isinstance(item.get("id"), str)}
    proposals = _proposals(state)
    proposal_ids = {item.get("id") for item in proposals if isinstance(item.get("id"), str)}
    candidates = _candidates(state)
    candidate_ids = {item.get("id") for item in candidates if isinstance(item.get("id"), str)}
    plan = _latest_artifact(state, "plan")
    plan_ids = {plan.get("id")} if plan else set()
    plan_content = (plan.get("content") or {}) if plan else {}
    if isinstance(plan_content.get("id"), str):
        plan_ids.add(plan_content["id"])

    baseline = _latest_artifact(state, "baseline")
    specification = _latest_artifact(state, "specification")
    owner = baseline or specification
    confirmation = ((baseline.get("content") or {}).get("confirmation") if baseline else None) or {}
    scope = confirmation.get("scope") if confirmation else None
    scope_items = confirmation.get("scope_items") if isinstance(confirmation.get("scope_items"), list) else []
    signoff = confirmation.get("id") if confirmation else None

    implementation = _latest_artifact(state, "implementation")
    test_artifact = _latest_artifact(state, "implementation_test")
    reviews = [item for item in state.get("artifacts") or []
               if isinstance(item, dict) and item.get("kind") == "implementation_review"]
    tasks = _implementation_tasks(implementation)
    checks = ((test_artifact.get("content") or {}).get("checks") if test_artifact else None) or []
    unresolved_owner = (owner.get("content") or {}).get("unresolved") if owner else None

    rows, broken = [], []
    for item in _requirement_rows(owner):
        req_id = item.get("id")
        source = item.get("source_id")
        row_claims = []
        if isinstance(source, str):
            if source in claim_map:
                row_claims = [source]
            elif source in plan_ids:
                # 需求挂在方案上：方案的可比较方向就是它的观点来源。
                row_claims = [str(entry.get("id")) for entry in plan_content.get("candidates") or []
                              if isinstance(entry, dict) and entry.get("id")]
            elif source.startswith("C-"):
                broken.append({"object_id": req_id, "missing": source,
                               "reason": "需求引用的观点不在观点池里"})
            elif source.startswith(("A-", "PLAN")):
                broken.append({"object_id": req_id, "missing": source,
                               "reason": "需求引用的方案产物不在黑板上"})
            else:
                broken.append({"object_id": req_id, "missing": source,
                               "reason": "需求的来源标识无法归类"})
        else:
            broken.append({"object_id": req_id, "missing": None,
                           "reason": "需求没有登记来源标识（G4 要求可追溯）"})

        row_proposals = []
        for claim_id in row_claims:
            for proposal_id in claim_map.get(claim_id, {}).get("source_ids") or []:
                if proposal_id in proposal_ids:
                    if proposal_id not in row_proposals:
                        row_proposals.append(proposal_id)
                else:
                    broken.append({"object_id": claim_id, "missing": proposal_id,
                                   "reason": "观点引用的提案不存在"})

        commit = _commit_for(implementation, req_id)
        if implementation is not None and commit is None and not (implementation.get("content") or {}).get("commits"):
            broken.append({"object_id": req_id, "missing": "commit",
                           "reason": "实现交接单未产出 commits[]（契约 §5 O5 未落地）"})
        elif implementation is not None and commit is None:
            broken.append({"object_id": req_id, "missing": "commit",
                           "reason": "实现交接单的 commits[] 里没有登记这条需求"})

        task = tasks.get(req_id)
        if implementation is not None and task is None:
            broken.append({"object_id": req_id, "missing": "implementation_task",
                           "reason": "实现交接单没有覆盖这条需求"})

        row_tests = []
        for index, check in enumerate(checks):
            if isinstance(check, dict) and check.get("requirement_id") == req_id:
                row_tests.append(f"{test_artifact.get('id')}#{index + 1}")
        if test_artifact is not None and not row_tests:
            broken.append({"object_id": req_id, "missing": "test_check",
                           "reason": "验收覆盖检查没有这条需求的检查项"})

        row_reviews = []
        if test_artifact is not None and row_tests:
            for review in reviews:
                if (review.get("content") or {}).get("test_id") == test_artifact.get("id"):
                    row_reviews.append(review.get("id"))
        elif baseline is not None:
            for review in reviews:
                if (review.get("content") or {}).get("baseline_id") == baseline.get("id"):
                    row_reviews.append(review.get("id"))

        signed = bool(confirmation) and (scope != "partial" or req_id in scope_items)
        if baseline is not None and not confirmation:
            broken.append({"object_id": req_id, "missing": "signoff",
                           "reason": "已签收基线缺少确认记录"})

        rows.append({
            "id": req_id,
            "title": item.get("title"),
            "acceptance": item.get("acceptance"),
            "source_id": source,
            "claims": row_claims,
            "proposals": row_proposals,
            "candidates": [claim for claim in row_claims if claim in candidate_ids],
            "commit": commit,
            "tests": row_tests,
            "reviews": row_reviews,
            "signoff": signoff,
            "signed": signed,
            "scope": scope,
            "unresolved": [entry for entry in (unresolved_owner or [])
                           if isinstance(entry, str) and str(req_id) in entry],
            "owner_id": owner.get("id") if owner else None,
            "owner_kind": owner.get("kind") if owner else None,
            "owner_version": owner.get("version") if owner else None,
            "tests_detail": [
                {"id": f"{test_artifact.get('id')}#{index + 1}", "check": check.get("check"),
                 "passed": check.get("passed")}
                for index, check in enumerate(checks)
                if isinstance(check, dict) and check.get("requirement_id") == req_id
            ],
        })

    used_claims = {claim for row in rows for claim in row["claims"]}
    used_proposals = {proposal for row in rows for proposal in row["proposals"]}
    orphans = []
    if owner is None:
        orphans.extend({"kind": "claim", "id": item["id"], "reason": "还没有需求规格，观点暂未被引用"}
                       for item in claims if isinstance(item.get("id"), str))
    else:
        orphans.extend({"kind": "claim", "id": claim_id, "reason": "没有需求引用它"}
                       for claim_id in sorted(claim_map) if claim_id not in used_claims)
    if owner is not None:
        orphans.extend({"kind": "proposal", "id": proposal_id, "reason": "没有观点引用它"}
                       for proposal_id in sorted(item for item in proposal_ids or [] if isinstance(item, str))
                       if proposal_id not in used_proposals)

    notes = []
    if implementation is not None and not (implementation.get("content") or {}).get("commits"):
        notes.append("实现交接单没有 commits[]（契约 §5 O5 未落地），commit 字段如实为 null。")
    if baseline is None and specification is not None:
        notes.append("需求规格尚未签收，本索引按草案给出，signed 全为 false。")
    if owner is None:
        notes.append("该运行还没有产出需求规格，requirements 为空、orphans 列出当前观点。")
    if gaps:
        notes.append(f"事件链有缺口 {gaps}，追溯结果可能不完整。")

    return {
        "run_id": run_id,
        "generated_at": utcnow(),
        "format_version": 1,
        "complete": not gaps,
        "gaps": gaps,
        "requirements": rows,
        "orphans": orphans,
        "broken": broken,
        "stage": state.get("stage"),
        "node": state.get("node"),
        "status": state.get("status"),
        "version": state.get("version"),
        "counts": {
            "requirements": len(rows),
            "signed": sum(1 for row in rows if row["signed"]),
            "claims": len(claims),
            "proposals": len(proposals),
            "candidates": len(candidates),
            "orphans": len(orphans),
            "broken": len(broken),
        },
        # 模拟数据必须自报家门（作业三 §9）：这些交付物是脚本化的，不是真实调用。
        "simulated": True,
        "notes": notes,
    }


def _requirement_rows(owner):
    content = (owner.get("content") or {}) if isinstance(owner, dict) else {}
    rows = content.get("requirements")
    return [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []


def _claims(state):
    """观点池：优先 `state["claims"]`，老快照退到 `claim_pool` 产物。"""
    claims = state.get("claims")
    if isinstance(claims, list) and claims:
        return [item for item in claims if isinstance(item, dict)]
    pool = _latest_artifact(state, "claim_pool")
    items = (pool.get("content") or {}).get("items") if pool else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _proposals(state):
    """提案：优先 `state["proposals"]`，退到 `proposals` 产物的 items。"""
    proposals = state.get("proposals")
    if isinstance(proposals, list) and proposals:
        return [item for item in proposals if isinstance(item, dict)]
    artifact = _latest_artifact(state, "proposals")
    items = (artifact.get("content") or {}).get("items") if artifact else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _candidates(state):
    candidates = state.get("candidates")
    if isinstance(candidates, list) and candidates:
        return [item for item in candidates if isinstance(item, dict)]
    artifact = _latest_artifact(state, "candidates")
    items = (artifact.get("content") or {}).get("candidates") if artifact else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _implementation_tasks(implementation):
    """实现交接单的 `tasks[]`，按 requirement_id 建索引（同一条需求只留第一条）。"""
    tasks = (implementation.get("content") or {}).get("tasks") if implementation else None
    index = {}
    if isinstance(tasks, list):
        for item in tasks:
            if isinstance(item, dict) and isinstance(item.get("requirement_id"), str):
                index.setdefault(item["requirement_id"], item)
    return index


def _commit_for(implementation, req_id):
    """按需求取提交号。没有 `commits[]` 就返回 None —— 不伪造提交标识（O5）。"""
    if not implementation:
        return None
    content = implementation.get("content") or {}
    commits = content.get("commits")
    if not isinstance(commits, list):
        return None
    commits = [item for item in commits if isinstance(item, dict) and isinstance(item.get("id"), str)]
    for commit in commits:
        declared = commit.get("requirements") or commit.get("requirement_ids") or []
        if isinstance(declared, list) and req_id in declared:
            return commit["id"]
    if len(commits) == 1:
        return commits[0]["id"]
    return None


__all__ = [
    "ReplayUnavailable", "rebuild", "diff", "branch", "evidence_index", "integrity",
]

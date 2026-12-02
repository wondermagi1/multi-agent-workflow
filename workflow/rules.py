"""门禁 G0–G5 的可解释真计算（RULE-01 / 契约 §3）。

纯函数库：不读数据库、不写文件、不调模型、不 import engine。
唯一的文件读取是 `rule_config()` 读 `config/gates/*.json`（F1 允许的唯一 IO）。

不变量（写死在 `evaluate` 内部，调用方传不进来）
-----------------------------------------------
1. `passed == all(checks[].passed)` 且 `checks` 非空；
2. `blocking == [c["id"] for c in checks if not c["passed"]]`；
3. `passed == True` ⇒ `blocking == []`。

未知值一律不填 0：席位表未登记时不给分母，直接判"无法核对"。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

from . import permissions

RULE_VERSION = "gates-2026.12.02"
GATE_IDS = ("G0", "G1", "G2", "G3", "G4", "G5")

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "gates"

# F1：配置缺失/JSON 损坏时的内联副本。门禁不能因为配置丢了就全挂。
DEFAULT_CONFIG = {
    "version": RULE_VERSION,
    "support_threshold": 0.8,
    "max_rounds": 5,
    "score_min": 1,
    "score_max": 5,
    "min_candidates": 2,
    "min_plan_approach_chars": 40,
    "gates": {
        "G0": {"title": "定题", "checks": ["G0.brief", "G0.constraints", "G0.tasks", "G0.seats", "G0.hitl1"]},
        "G1": {"title": "讨论", "checks": ["G1.proposals", "G1.candidates", "G1.objections",
                                           "G1.stances", "G1.support", "G1.rounds"]},
        "G2": {"title": "方案", "checks": ["G2.fields", "G2.candidates", "G2.comparability",
                                           "G2.risks_validation"]},
        "G3": {"title": "评价", "checks": ["G3.reviews", "G3.plan_version", "G3.verdicts",
                                           "G3.scores", "G3.objections"]},
        "G4": {"title": "规格", "checks": ["G4.items", "G4.traceability", "G4.titles",
                                           "G4.unresolved"]},
        "G5": {"title": "签收", "checks": ["G5.confirmation", "G5.scope_items", "G5.spec_version",
                                           "G5.signer_permission", "G5.objections"]},
    },
}

# 代码侧的真源：门 → (check id, kind, evidence 模板)。docs/gates.md 的 29 行照这份生成。
CHECKS = {
    "G0": (
        ("G0.brief", "fact", "brief={artifact} goals={n} summary={len}字"),
        ("G0.constraints", "count", "constraints={n} assumptions={n}（已登记）"),
        ("G0.tasks", "count", "tasks={n} edges={n} acyclic={bool}"),
        ("G0.seats", "count", "seats={n} required={m}/{m}"),
        ("G0.hitl1", "fact", "decision={id} actor={name}"),
    ),
    "G1": (
        ("G1.proposals", "count", "proposals={n}/{m} release={bool}"),
        ("G1.candidates", "count", "candidates={n} >= {min}"),
        ("G1.objections", "count", "open_blocking={n} objections={n}"),
        ("G1.stances", "count", "stances={k}/{m} absent={n} round={r}"),
        ("G1.support", "ratio", "support={k}/{m}={ratio} 阈值={t}"),
        ("G1.rounds", "count", "round={r} <= max_rounds={m}"),
    ),
    "G2": (
        ("G2.fields", "fact", "plan={id} fields={k}/{m} missing={list}"),
        ("G2.candidates", "count", "plan_candidates={n} known={k} unknown={list}"),
        ("G2.comparability", "fact", "candidates={n} >= {min} approach_len={len} 保留/放弃={yes|no}"),
        ("G2.risks_validation", "count", "risks={n} validation={n}"),
    ),
    "G3": (
        ("G3.reviews", "count", "reviews={n} roles={list}"),
        ("G3.plan_version", "reference", "plan={id}@{v} reviews@{list}"),
        ("G3.verdicts", "fact", "reviews={n} 自洽={k} violations={n}"),
        ("G3.scores", "count", "scores={n} in_range={k} [{min},{max}]"),
        ("G3.objections", "count", "open_blocking={n} objections={n}"),
    ),
    "G4": (
        ("G4.items", "count", "requirements={n} >= 1"),
        ("G4.traceability", "reference", "items={n} ok={k} unknown_source={list}"),
        ("G4.titles", "count", "titles={n} duplicates={list}"),
        ("G4.unresolved", "fact", "unresolved=已登记（{n} 项）"),
    ),
    "G5": (
        ("G5.confirmation", "fact", "confirmation={id} scope={scope} decided_at={ts}"),
        ("G5.scope_items", "reference", "scope={scope} items={n} 越界={list}"),
        ("G5.spec_version", "reference", "spec={id}@{v} confirmation@{v}"),
        ("G5.signer_permission", "permission", "actor={id} seat={seat} signoff_hitl3={bool}"),
        ("G5.objections", "count", "open_blocking={n} objections={n}"),
    ),
}

# 契约 §3 判据里点到、代码里必须出现的理由码。
REASON_CODES = {
    "expired_reply", "absent_seat", "blocking_objection", "version_mismatch", "unknown_source",
    "duplicate_title", "ratio_below_threshold", "plan_not_comparable", "missing_artifact",
    "unregistered_field", "seats_unregistered", "no_confirmation", "scope_invalid",
    "invalid_identity", "insufficient_checks",
    # 本模块细化的补充码（docs/gates.md 理由码表逐一登记）。
    "duplicate_id", "unknown_dependency", "cyclic_dependency", "rounds_exceeded",
    "verdict_inconsistent", "verdict_rejected", "constraint_violated", "missing_acceptance", "score_out_of_range",
    "unknown_objection_type",
}

# verdict="waiting" 判据：失败项都只是"东西还没到"，不是规则被违反。
_WAITING_REASONS = {
    "missing_artifact", "unregistered_field", "seats_unregistered", "absent_seat", "no_confirmation",
}


# --------------------------------------------------------------------------- #
# F1 规则版本与配置装载
# --------------------------------------------------------------------------- #

def _config_candidates():
    if not CONFIG_DIR.is_dir():
        return []
    return sorted(CONFIG_DIR.glob("*.json"), key=lambda path: path.name, reverse=True)


def _load_config():
    """读 config/gates/*.json；失败返回 (None, 原因)，由调用方决定回落。"""
    preferred = CONFIG_DIR / f"rules-{RULE_VERSION}.json"
    pattern = []
    if preferred.is_file():
        pattern = [preferred]
    else:
        pattern = _config_candidates()
    if not pattern:
        return None, "配置目录为空或不存在"
    problems = []
    for path in pattern:
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            problems.append(f"{path.name}: {type(exc).__name__}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("version"), str):
            problems.append(f"{path.name}: 缺少 version")
            continue
        return data, None
    return None, "; ".join(problems) or "没有可用的配置文件"


def _merge(data):
    merged = deepcopy(DEFAULT_CONFIG)
    for key, value in data.items():
        if key == "gates" and isinstance(value, dict):
            for gate_id, gate in value.items():
                if isinstance(gate, dict):
                    merged["gates"].setdefault(gate_id, {}).update(gate)
            continue
        merged[key] = value
    return merged


def _resolve_config():
    """返回 (config, fallback_used, 原因)。fallback 时 config 带 `_fallback: True`。"""
    data, problem = _load_config()
    if data is None:
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["_fallback"] = True
        cfg["_fallback_reason"] = problem
        return cfg, True, problem
    return _merge(data), False, None


def rule_config():
    """深拷贝返回规则表，调用方随便改（不改下次结果）。

    配置文件缺失/JSON 损坏时回落到内联 `DEFAULT_CONFIG`，并带 `_fallback: True`。
    """
    cfg = _resolve_config()[0]
    return deepcopy(cfg)


def reload_config():
    """重新读配置（测试注入用）。返回 (config, fallback_used, 原因)。"""
    cfg, fallback, problem = _resolve_config()
    return deepcopy(cfg), fallback, problem


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #

def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _number(value, default):
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return value
    return default


def _latest_artifact(state, *kinds):
    for artifact in reversed(_list(state.get("artifacts"))):
        if isinstance(artifact, dict) and artifact.get("kind") in kinds:
            return artifact
    return None


def _content(artifact):
    return _dict(_dict(artifact).get("content"))


def _seat_rows(state):
    rows = []
    for row in _list(state.get("seats")):
        if isinstance(row, dict) and _text(row.get("role")):
            rows.append(row)
    return rows


def _required_seats(state):
    return [row for row in _seat_rows(state) if row.get("required") is True]


def _ids(rows):
    return {row["id"] for row in rows if isinstance(row, dict) and _text(row.get("id"))}


def _open_blocking(state):
    return [item for item in _list(state.get("objections"))
            if isinstance(item, dict) and item.get("status") == "open" and item.get("blocking") is True]


def _check(check_id, label, passed, kind, evidence, next_action=None, detail=None,
           reason_code=None, waiting=False):
    item = {
        "id": check_id, "label": label, "passed": bool(passed), "kind": kind, "evidence": evidence,
    }
    if detail is not None:
        item["detail"] = detail
    if not passed and reason_code:
        item["reason_code"] = reason_code
    item["_next"] = next_action or "补齐缺失项后重新执行门禁"
    item["_waiting"] = bool(waiting)
    return item


def _show(values, limit=4):
    values = list(values)
    if not values:
        return "none"
    head = ",".join(str(value) for value in values[:limit])
    return head if len(values) <= limit else f"{head},+{len(values) - limit}"


# --------------------------------------------------------------------------- #
# G0 定题
# --------------------------------------------------------------------------- #

def _gate_g0(state, cfg):
    checks = []
    brief = _latest_artifact(state, "brief", "brief_baseline")
    content = _content(brief)

    # G0.brief：summary 非空 + goals 至少 1 条
    goals = [item for item in _list(content.get("goals")) if _text(item)]
    summary = _text(content.get("summary"))
    if brief is None:
        checks.append(_check("G0.brief", "简报存在且目标明确", False, "fact",
                             "brief=缺失（artifacts 里没有 kind=brief / brief_baseline）",
                             "先执行定题并生成简报", reason_code="missing_artifact", waiting=True))
    elif not summary or not goals:
        checks.append(_check(
            "G0.brief", "简报存在且目标明确", False, "fact",
            f"brief={brief.get('id')} goals={len(goals)} summary={len(summary)}字"
            + ("（summary 为空）" if not summary else "") + ("（goals 少 1 条）" if not goals else ""),
            "补充议题摘要与至少一条可核对目标", reason_code="unregistered_field", waiting=True,
            detail={"goals": len(goals), "summary_len": len(summary)}))
    else:
        checks.append(_check("G0.brief", "简报存在且目标明确", True, "fact",
                             f"brief={brief.get('id')} goals={len(goals)} summary={len(summary)}字",
                             detail={"goals": len(goals), "summary_len": len(summary)}))

    # G0.constraints：constraints / assumptions 登记即通过（允许为空，但必须登记）
    has_constraints = "constraints" in content and isinstance(content.get("constraints"), list)
    has_assumptions = "assumptions" in content and isinstance(content.get("assumptions"), list)
    constraints = _list(content.get("constraints"))
    assumptions = _list(content.get("assumptions"))
    if has_constraints and has_assumptions:
        evidence = (f"constraints={len(constraints)} assumptions={len(assumptions)}（已登记）"
                    if constraints or assumptions
                    else "constraints=0（已登记为空） assumptions=0（已登记为空）")
        checks.append(_check("G0.constraints", "约束与假设已登记", True, "count", evidence,
                             detail={"constraints": len(constraints), "assumptions": len(assumptions)}))
    else:
        missing = [name for name, ok in (("constraints", has_constraints), ("assumptions", has_assumptions))
                   if not ok]
        checks.append(_check("G0.constraints", "约束与假设已登记", False, "count",
                             f"constraints={len(constraints) if has_constraints else '未登记'} "
                             f"assumptions={len(assumptions) if has_assumptions else '未登记'}"
                             f"（缺 {','.join(missing)}）",
                             "把 constraints 与 assumptions 显式登记（可以为空数组）",
                             reason_code="unregistered_field", waiting=True))

    # G0.tasks：非空、id 唯一、依赖已定义、无环（Kahn）
    tasks = [item for item in _list(content.get("tasks")) if isinstance(item, dict)]
    ids, duplicated, unknown_refs, edges = [], [], [], 0
    seen = set()
    for task in tasks:
        task_id = _text(task.get("id"))
        if not task_id:
            unknown_refs.append("<空 id>")
            continue
        if task_id in seen:
            duplicated.append(task_id)
        seen.add(task_id)
        ids.append(task_id)
    dep_map = {}
    for task in tasks:
        task_id = _text(task.get("id"))
        if not task_id:
            continue
        deps = [ref for ref in _list(task.get("depends_on")) if isinstance(ref, str)]
        dep_map[task_id] = set(deps)
        edges += len(deps)
        for ref in deps:
            if ref not in seen:
                unknown_refs.append(f"{task_id}->{ref}")
    cyclic = False
    if dep_map and not duplicated:
        done, progress = set(), True
        while len(done) < len(dep_map) and progress:
            ready = [key for key, deps in dep_map.items() if key not in done and deps <= done]
            progress = bool(ready)
            done.update(ready)
        cyclic = len(done) < len(dep_map)
    ok = bool(tasks) and not duplicated and not unknown_refs and not cyclic
    if not tasks:
        task_reason = "missing_artifact"
    elif duplicated:
        task_reason = "duplicate_id"
    elif unknown_refs:
        task_reason = "unknown_dependency"
    elif cyclic:
        task_reason = "cyclic_dependency"
    else:
        task_reason = None
    checks.append(_check(
        "G0.tasks", "任务图非空、依赖已定义且无环", ok, "count",
        f"tasks={len(tasks)} edges={edges} acyclic={str(not cyclic).lower()}"
        + (f" duplicated={_show(duplicated)}" if duplicated else "")
        + (f" unknown_deps={_show(unknown_refs)}" if unknown_refs else ""),
        "修正任务图的重复 id / 未知依赖 / 环形依赖",
        detail={"tasks": len(tasks), "edges": edges, "acyclic": not cyclic},
        reason_code=task_reason,
        waiting=not tasks))

    # G0.seats：席位表已登记且必需席位 ≥1
    rows = _seat_rows(state)
    required = _required_seats(state)
    if not rows:
        checks.append(_check("G0.seats", "席位已固定", False, "count",
                             "seats=未登记（state.seats 缺失，无法核对必需席位）",
                             "create_run 时写入 state.seats（role/label/required）",
                             reason_code="seats_unregistered", waiting=True))
    else:
        ok = len(required) >= 1
        checks.append(_check(
            "G0.seats", "席位已固定", ok, "count",
            f"seats={len(rows)} required={len(required)}/{len(rows)} "
            f"roles={_show(row.get('role') for row in required)}",
            "至少指定一个必需席位", detail={"seats": len(rows), "required": len(required)},
            reason_code=None if ok else "unregistered_field", waiting=not ok))

    # G0.hitl1：HITL-1 已确认
    decision = _confirmation(state, "HITL-1")
    if decision is None:
        checks.append(_check("G0.hitl1", "HITL-1 定题已确认", False, "fact",
                             f"decisions={len(_list(state.get('decisions')))} 中无 HITL-1 的 approve 记录",
                             "等待主持人在 N02 确认议题简报",
                             reason_code="no_confirmation", waiting=True))
    else:
        checks.append(_check("G0.hitl1", "HITL-1 定题已确认", True, "fact",
                             f"decision={decision.get('id')} actor={decision.get('actor')}",
                             detail={"decision": decision.get("id")}))
    return checks


# 人机待办编号 → 产生它的节点（基线 engine 的 decision 不带 request_id，按节点兜底）。
_REQUEST_NODES = {"HITL-1": "N02", "HITL-2": "N09", "HITL-3": "N15", "DELIVERY": "DEV-A"}


def _confirmation(state, request_id):
    """按 request_id 找确认记录；兼容只记了 node 的旧记录（evidence 会写明走的是哪条）。"""
    decisions = [item for item in _list(state.get("decisions")) if isinstance(item, dict)]
    approved = [item for item in decisions if item.get("action") == "approve"]
    for item in approved:
        if item.get("request_id") == request_id:
            return {**item, "_matched_by": "request_id"}
    node = _REQUEST_NODES.get(request_id)
    for item in approved:
        if node and item.get("node") == node and "request_id" not in item:
            return {**item, "_matched_by": "node"}
    return None


# --------------------------------------------------------------------------- #
# G1 讨论
# --------------------------------------------------------------------------- #

def _round_stances(state):
    current = _number(state.get("round"), None)
    rows = [item for item in _list(state.get("stances")) if isinstance(item, dict)]
    if current is None:
        return rows
    return [item for item in rows if _number(item.get("round"), current) == current]


def _absent_roles(state):
    roles = set()
    for attempt in _list(state.get("attempts")):
        if isinstance(attempt, dict) and attempt.get("status") == "absent" and _text(attempt.get("role")):
            roles.add(attempt["role"])
    for stance in _list(state.get("stances")):
        if isinstance(stance, dict) and stance.get("stance") == "absent" and _text(stance.get("role")):
            roles.add(stance["role"])
    return roles


def _support_breakdown(state):
    """返回 (support, conditional, oppose, absent, 分母, 是否可判定)。分母不缩小。"""
    required = _required_seats(state)
    if not required:
        return None
    stances = {item.get("role"): item.get("stance") for item in _round_stances(state)}
    absent = _absent_roles(state)
    counts = {"support": 0, "conditional": 0, "oppose": 0, "absent": 0, "unknown": 0}
    for row in required:
        role = row.get("role")
        stance = stances.get(role)
        if stance in ("support", "conditional", "oppose"):
            counts[stance] += 1
        elif role in absent:
            counts["absent"] += 1
        else:
            counts["unknown"] += 1
    return counts, len(required)


def _gate_g1(state, cfg):
    checks = []
    required = _required_seats(state)
    required_count = len(required)
    threshold = _number(cfg.get("support_threshold", state.get("support_threshold")), 0.8)
    min_candidates = int(_number(cfg.get("min_candidates"), 2))
    max_rounds = int(_number(cfg.get("max_rounds", state.get("max_rounds")), 5))
    proposals = [item for item in _list(state.get("proposals")) if isinstance(item, dict)]
    release = state.get("proposal_release") is True

    # G1.proposals：required 席位数的提案全部汇合且已公开
    if required_count <= 0:
        checks.append(_check("G1.proposals", "四份独立提案已汇合", False, "count",
                             f"proposals={len(proposals)} required=未登记（state.seats 缺失，无法核对 N/N）",
                             "补 state.seats 后重新执行 G1",
                             reason_code="seats_unregistered", waiting=True))
    else:
        ok = len(proposals) == required_count and release
        checks.append(_check(
            "G1.proposals", "四份独立提案已汇合", ok, "count",
            f"proposals={len(proposals)}/{required_count} release={str(release).lower()}"
            + ("" if release else "（提案未公开，正文不可见）"),
            "四席提案收齐并统一公开",
            detail={"proposals": len(proposals), "required": required_count, "release": release},
            reason_code=None if ok else ("missing_artifact" if len(proposals) < required_count
                                         else "unregistered_field"),
            waiting=len(proposals) < required_count))

    # G1.candidates：候选方向 ≥2
    candidates = [item for item in _list(state.get("candidates")) if isinstance(item, dict)]
    ok = len(candidates) >= min_candidates
    checks.append(_check("G1.candidates", "候选方向可比较", ok, "count",
                         f"candidates={len(candidates)} >= {min_candidates}"
                         + ("" if ok else "（不足，无法比较取舍）"),
                         "整理至少两个可比较的候选方向",
                         detail={"candidates": len(candidates), "min": min_candidates},
                         reason_code=None if ok else "missing_artifact", waiting=not ok))

    # G1.objections：无 open+blocking
    blocking = _open_blocking(state)
    ok = not blocking
    checks.append(_check(
        "G1.objections", "没有尚未解决的阻塞异议", ok, "count",
        f"open_blocking={len(blocking)} objections={len(_list(state.get('objections')))}"
        + (f" ids={_show(f'{item.get('id')}（{item.get('type')}）' for item in blocking)}"
           if blocking else ""),
        "按分歧分流处理阻塞异议（fact→补证 / value→HITL-2）",
        detail={"open_blocking": len(blocking)},
        reason_code=None if ok else "blocking_objection"))

    # G1.stances：点名席位全部表态；缺席单列，不计为赞同
    stances = _round_stances(state)
    absent = _absent_roles(state)
    if required_count <= 0:
        checks.append(_check("G1.stances", "点名席位全部表态", False, "count",
                             "stances=0/0 required=未登记（无法核对表态覆盖）",
                             "补 state.seats 后重新执行 G1",
                             reason_code="seats_unregistered", waiting=True))
    else:
        covered = [row for row in required
                   if next((True for item in stances
                            if item.get("role") == row.get("role")
                            and item.get("stance") in ("support", "conditional", "oppose")), False)
                   or row.get("role") in absent]
        missing = [row.get("role") for row in required if row not in covered]
        ok = len(covered) == required_count
        checks.append(_check(
            "G1.stances", "点名席位全部表态", ok, "count",
            f"stances={len(covered)}/{required_count} absent={len(absent)} "
            f"round={_number(state.get('round'), 1)}"
            + (f"（缺席：{_show(absent)}，不计为赞同）" if absent else "")
            + (f"（未表态：{_show(missing)}）" if missing else ""),
            "让未表态席位补表态，或记录缺席原因",
            detail={"covered": len(covered), "required": required_count, "absent": len(absent)},
            reason_code=None if ok else ("absent_seat" if absent else "unregistered_field"),
            waiting=not ok))

    # G1.support：有效赞同比 ≥ 阈值；conditional / absent 都不算 support
    breakdown = _support_breakdown(state)
    if breakdown is None:
        checks.append(_check("G1.support", f"有效赞同达到 {threshold:.0%}", False, "ratio",
                             "support=未登记/未登记 required=未登记（无分母，不缩小也不补 0）",
                             "补 state.seats 后重新执行 G1",
                             reason_code="seats_unregistered", waiting=True))
    else:
        counts, denominator = breakdown
        support = counts["support"]
        ratio = support / denominator if denominator else None
        ok = ratio is not None and ratio >= threshold
        checks.append(_check(
            "G1.support", f"有效赞同达到 {threshold:.0%}", ok, "ratio",
            f"support={support}/{denominator}={ratio:.2f} "
            f"{'≥' if ok else '<'} {threshold}"
            f"（conditional={counts['conditional']} absent={counts['absent']} "
            f"oppose={counts['oppose']} 未表态={counts['unknown']}）",
            "重新获取立场或补充证据后再次执行 G1",
            detail={"support": support, "denominator": denominator, "threshold": threshold,
                    "conditional": counts["conditional"], "absent": counts["absent"],
                    "oppose": counts["oppose"], "unknown": counts["unknown"]},
            reason_code=None if ok else "ratio_below_threshold"))

    # G1.rounds：轮次 ≤ 上限
    rounds = _number(state.get("round"), None)
    if rounds is None:
        checks.append(_check("G1.rounds", "讨论轮次在限制内", False, "count",
                             f"round=未登记 max_rounds={max_rounds}",
                             "state.round 缺失，请 ORCH 写入",
                             reason_code="unregistered_field", waiting=True))
    else:
        ok = rounds <= max_rounds
        checks.append(_check("G1.rounds", "讨论轮次在限制内", ok, "count",
                             f"round={rounds} <= max_rounds={max_rounds}", "到上限需人工裁决后重开",
                             detail={"round": rounds, "max_rounds": max_rounds},
                             reason_code=None if ok else "rounds_exceeded"))
    return checks


# --------------------------------------------------------------------------- #
# G2 方案
# --------------------------------------------------------------------------- #

def _gate_g2(state, cfg):
    checks = []
    plan = _latest_artifact(state, "plan")
    content = _content(plan)
    fields = ("title", "scope", "approach", "resources")
    missing = [name for name in fields if not _text(content.get(name))]
    if plan is None:
        checks.append(_check("G2.fields", "方案字段齐全", False, "fact",
                             "plan=缺失（artifacts 里没有 kind=plan）",
                             "先产出建设方案", reason_code="missing_artifact", waiting=True))
        checks.append(_check("G2.candidates", "方案引用了候选方向", False, "count",
                             "plan=缺失，无法核对候选方向引用",
                             "先产出建设方案", reason_code="missing_artifact", waiting=True))
        candidate_count = len(_list(state.get("candidates")))
        checks.append(_check(
            "G2.comparability", "候选方向可比较且说明了取舍理由", False, "fact",
            f"candidates={candidate_count} approach=缺失（方案未产出，无法说明取舍理由）",
            "先产出建设方案并在 approach 里说明取舍理由",
            detail={"candidates": candidate_count}, reason_code="missing_artifact", waiting=True))
        checks.append(_check("G2.risks_validation", "风险与验证方式各至少一条", False, "count",
                             "risks=0 validation=0（方案未产出）",
                             "补充关键风险与验收方式",
                             reason_code="missing_artifact", waiting=True))
        return checks
    else:
        ok = not missing
        checks.append(_check("G2.fields", "方案字段齐全", ok, "fact",
                             f"plan={plan.get('id')} fields={len(fields) - len(missing)}/{len(fields)}"
                             + (f" missing={_show(missing)}" if missing else ""),
                             "补齐方案字段", detail={"missing": missing},
                             reason_code=None if ok else "unregistered_field", waiting=not ok))

    # G2.candidates：引用了 ≥1 个候选方向且 id 都能对上
    # 流程模板若跳过 S1（群体讨论），就没有「候选方向」这个概念，
    # 这条判据不适用——不能拿没发生过的阶段去卡人。
    discussed = "S1" in ((_dict(state.get("workflow")).get("stages")) or ("S0", "S1"))
    plan_candidates = [item for item in _list(content.get("candidates")) if isinstance(item, dict)]
    known = _ids(_list(state.get("candidates")))
    referenced = [_text(item.get("id")) for item in plan_candidates if _text(item.get("id"))]
    unknown = [item for item in referenced if item not in known]
    if not discussed:
        checks.append(_check(
            "G2.candidates", "方案引用了候选方向", True, "count",
            f"本流程无群体讨论阶段（stages={_show(_dict(state.get('workflow')).get('stages') or [])}），"
            f"候选方向判据不适用；plan_candidates={len(referenced)}",
            detail={"applicable": False, "referenced": len(referenced)},
            reason_code=None))
    else:
        ok = bool(referenced) and not unknown
        checks.append(_check(
            "G2.candidates", "方案引用了候选方向", ok, "count",
            f"plan_candidates={len(referenced)} known={len(known)} unknown={_show(unknown)}"
            + ("" if referenced else "（方案未引用任何候选方向）"),
            "在方案里引用已登记的候选方向 id",
            detail={"referenced": len(referenced), "unknown": unknown},
            reason_code=None if ok else ("unknown_source" if unknown else "missing_artifact"),
            waiting=not referenced))

    # G2.comparability：候选 ≥2 且 approach 说明了保留/放弃理由
    min_candidates = int(_number(cfg.get("min_candidates"), 2))
    min_chars = int(_number(cfg.get("min_plan_approach_chars"), 40))
    approach = _text(content.get("approach"))
    mentions = any(word in approach for word in ("保留", "放弃"))
    candidate_count = len(_list(state.get("candidates")))
    if not discussed:
        # 没有讨论阶段就没有「比较取舍」，只核对方案本身说清了做法。
        ok = len(approach) >= min_chars
        checks.append(_check(
            "G2.comparability", "方案说明了做法与取舍", ok, "fact",
            f"candidates=0（本流程无讨论阶段，不适用）approach_len={len(approach)}"
            + ("" if ok else f"（approach {len(approach)} 字 < {min_chars}）"),
            "在 approach 中写清打算怎么做",
            detail={"applicable": False, "approach_len": len(approach)},
            reason_code=None if ok else "plan_not_comparable"))
    else:
        ok = candidate_count >= min_candidates and mentions and len(approach) >= min_chars
        reason = []
        if candidate_count < min_candidates:
            reason.append(f"候选 {candidate_count} 个 < {min_candidates}")
        if not mentions:
            reason.append("approach 未说明保留/放弃理由")
        if len(approach) < min_chars:
            reason.append(f"approach {len(approach)} 字 < {min_chars}")
        checks.append(_check(
            "G2.comparability", "候选方向可比较且说明了取舍理由", ok, "fact",
            f"candidates={candidate_count} >= {min_candidates} approach_len={len(approach)} "
            f"保留/放弃={'有' if mentions else '无'}"
            + (f"（{'；'.join(reason)}）" if reason else ""),
            "在方案的 approach 中写明保留或放弃了哪些候选方向及理由",
            detail={"candidates": candidate_count, "approach_len": len(approach), "mentions": mentions},
            reason_code=None if ok else "plan_not_comparable"))

    # G2.risks_validation：风险与验证各 ≥1
    risks = [item for item in _list(content.get("risks")) if _text(item)]
    validation = [item for item in _list(content.get("validation")) if _text(item)]
    ok = bool(risks) and bool(validation)
    checks.append(_check("G2.risks_validation", "风险与验证方式各至少一条", ok, "count",
                         f"risks={len(risks)} validation={len(validation)}",
                         "补充关键风险与验收方式",
                         detail={"risks": len(risks), "validation": len(validation)},
                         reason_code=None if ok else "missing_artifact", waiting=not ok))
    return checks


# --------------------------------------------------------------------------- #
# G3 评价
# --------------------------------------------------------------------------- #

EVALUATOR_ROLES = ("product", "user", "technology")


def _gate_g3(state, cfg):
    checks = []
    score_min = _number(cfg.get("score_min"), 1)
    score_max = _number(cfg.get("score_max"), 5)
    plan = _latest_artifact(state, "plan")
    evaluation = _latest_artifact(state, "evaluation")
    content = _content(evaluation)
    reviews = [item for item in _list(content.get("reviews")) if isinstance(item, dict)]

    # G3.reviews：三席齐且角色集合正确
    if not reviews:
        checks.append(_check("G3.reviews", "三名评价者齐备", False, "count",
                             "reviews=0（evaluation 产物缺失或未含 reviews）",
                             "先完成多方评价", reason_code="missing_artifact", waiting=True))
    else:
        roles = [_text(item.get("role")) for item in reviews]
        ok = len(reviews) == 3 and set(roles) == set(EVALUATOR_ROLES)
        checks.append(_check("G3.reviews", "三名评价者齐备", ok, "count",
                             f"reviews={len(reviews)} roles={_show(roles)}"
                             + ("" if ok else f"（应为 {_show(EVALUATOR_ROLES)}）"),
                             "补齐产品 / 用户 / 技术三席评价",
                             detail={"reviews": len(reviews), "roles": roles},
                             reason_code=None if ok else "missing_artifact", waiting=not ok))

    # G3.plan_version：三席评的是同一方案版本，且等于当前 plan 版本
    versions = []
    for review in reviews:
        inputs = _dict(review.get("inputs"))
        version = inputs.get("plan_version")
        versions.append(version if isinstance(version, int) and not isinstance(version, bool) else None)
    current_version = _number(_dict(plan).get("version"), None)
    if not reviews:
        checks.append(_check("G3.plan_version", "三席评价同一方案版本", False, "reference",
                             "reviews=0 无法比对版本",
                             "先完成多方评价", reason_code="missing_artifact", waiting=True))
    else:
        distinct = {version for version in versions if version is not None}
        unknown = sum(1 for version in versions if version is None)
        ok = len(distinct) == 1 and unknown == 0 and current_version in distinct
        checks.append(_check(
            "G3.plan_version", "三席评价同一方案版本", ok, "reference",
            f"plan={_dict(plan).get('id')}@{current_version} reviews@{_show(sorted(distinct))}"
            + (f" 缺版本={unknown} 席" if unknown else "")
            + ("" if ok else f"（版本不一致：期望 {current_version}）"),
            "让三席在同一个方案版本上重评",
            detail={"plan_version": current_version, "review_versions": versions},
            reason_code=None if ok else "version_mismatch"))

    # G3.verdicts：verdict 与 passed 自洽，每一席都通过，且无硬约束违反
    inconsistent, violations, rejected = [], [], []
    for index, review in enumerate(reviews, 1):
        role = _text(review.get("role")) or f"#{index}"
        verdict, passed = review.get("verdict"), review.get("passed")
        broke = [item for item in _list(review.get("constraint_violations")) if _text(item)]
        if broke:
            violations.append(f"{role}:{len(broke)}")
        if type(verdict) is not bool or type(passed) is not bool:
            inconsistent.append(f"{role}:缺明确结论")
        elif passed != (verdict and not broke):
            inconsistent.append(f"{role}:verdict={verdict} passed={passed}")
        # 一席否决就挡门禁：不能因为"其余两席满意、平均分很高"就放行。
        if verdict is False:
            rejected.append(role)
    ok = bool(reviews) and not inconsistent and not violations and not rejected
    if not reviews:
        verdict_reason = "missing_artifact"
    elif violations:
        verdict_reason = "constraint_violated"
    elif rejected:
        verdict_reason = "verdict_rejected"
    elif inconsistent:
        verdict_reason = "verdict_inconsistent"
    else:
        verdict_reason = None
    checks.append(_check(
        "G3.verdicts", "逐席结论自洽、无人否决且无硬约束违反", ok, "fact",
        f"reviews={len(reviews)} 自洽={len(reviews) - len(inconsistent)} "
        f"否决={len(rejected)} violations={len(violations)}"
        + (f" 否决席={_show(rejected)}" if rejected else "")
        + (f" 不自洽={_show(inconsistent)}" if inconsistent else "")
        + (f" 违反={_show(violations)}" if violations else ""),
        "逐席核对结论与硬约束，禁止用平均分代替；任一席否决即不放行",
        detail={"inconsistent": inconsistent, "violations": violations},
        reason_code=verdict_reason,
        waiting=not reviews))

    # G3.scores：所有分数落在 [min, max]
    scores, out_of_range = [], []
    for review in reviews:
        role = _text(review.get("role")) or "?"
        for row in _list(review.get("scores")):
            if not isinstance(row, dict):
                continue
            score = row.get("score")
            scores.append(score)
            if type(score) not in (int, float) or isinstance(score, bool) \
                    or not score_min <= score <= score_max:
                out_of_range.append(f"{role}:{row.get('dimension')}={score}")
    ok = bool(scores) and not out_of_range
    span = ""
    known = [value for value in scores if type(value) in (int, float) and not isinstance(value, bool)]
    if known:
        span = f" min={min(known)} max={max(known)}"
    checks.append(_check(
        "G3.scores", f"评分落在 {score_min:g}–{score_max:g}", ok, "count",
        f"scores={len(scores)} in_range={len(scores) - len(out_of_range)} "
        f"[{score_min:g},{score_max:g}]{span}"
        + (f" 越界={_show(out_of_range)}" if out_of_range else "")
        + ("" if scores else "（无评分明细）"),
        "补齐每席按维度的评分",
        detail={"scores": len(scores), "out_of_range": out_of_range},
        reason_code=None if ok else ("missing_artifact" if not scores else "score_out_of_range"),
        waiting=not scores))

    # G3.objections
    blocking = _open_blocking(state)
    ok = not blocking
    checks.append(_check(
        "G3.objections", "没有尚未解决的阻塞异议", ok, "count",
        f"open_blocking={len(blocking)} objections={len(_list(state.get('objections')))}"
        + (f" ids={_show(item.get('id') for item in blocking)}" if blocking else ""),
        "先关闭阻塞异议再提交评价", detail={"open_blocking": len(blocking)},
        reason_code=None if ok else "blocking_objection"))
    return checks


# --------------------------------------------------------------------------- #
# G4 规格
# --------------------------------------------------------------------------- #

def _spec_requirements(state):
    """取当前需求规格。

    优先 `specification`：G5 的确认记录（artifact_id / spec_version）指的是规格草案本身。
    签收之后 engine 会再产出 `baseline`，它的 version 是签收那一刻的全局版本号，
    不是规格版本 —— 拿它比对会把"版本一致"误判成不一致。所以 baseline 只作兜底。
    """
    spec = _latest_artifact(state, "specification")
    if spec is None:
        spec = _latest_artifact(state, "baseline")
    rows = [item for item in _list(_content(spec).get("requirements")) if isinstance(item, dict)]
    return spec, _content(spec), rows


def _known_sources(state):
    sources = _ids(_list(state.get("claims")))
    plan = _latest_artifact(state, "plan")
    if plan is not None:
        sources.add(_text(plan.get("id")))
        sources.add(_text(_content(plan).get("id")))
    return {item for item in sources if item}


def _gate_g4(state, cfg):
    checks = []
    spec, content, rows = _spec_requirements(state)

    # G4.items：条目 ≥1
    if spec is None:
        checks.append(_check("G4.items", "需求条目已登记", False, "count",
                             "specification=缺失（artifacts 里没有 kind=specification）",
                             "先产出需求规格", reason_code="missing_artifact", waiting=True))
    else:
        ok = len(rows) >= 1
        checks.append(_check("G4.items", "需求条目已登记", ok, "count",
                             f"requirements={len(rows)} >= 1" if ok
                             else f"requirements={len(rows)} < 1（空规格不算通过）",
                             "至少写一条可验收的需求", detail={"requirements": len(rows)},
                             reason_code=None if ok else "missing_artifact", waiting=not ok))

    # G4.traceability：每条有 acceptance 且 source_id 可追溯
    known = _known_sources(state)
    no_acceptance, unknown = [], []
    for row in rows:
        req_id = _text(row.get("id")) or _text(row.get("title"))[:12] or "?"
        if not _text(row.get("acceptance")):
            no_acceptance.append(req_id)
        source = _text(row.get("source_id"))
        if not source:
            unknown.append(f"{req_id}:<空>")
        elif source not in known:
            unknown.append(f"{req_id}->{source}")
    ok = bool(rows) and not no_acceptance and not unknown
    if not rows:
        trace_reason = "missing_artifact"
    elif unknown:
        trace_reason = "unknown_source"
    elif no_acceptance:
        trace_reason = "missing_acceptance"
    else:
        trace_reason = None
    checks.append(_check(
        "G4.traceability", "每条需求可追溯且可验收", ok, "reference",
        f"items={len(rows)} ok={len(rows) - len(set(no_acceptance)) - len(set(unknown)) if rows else 0}"
        f" 缺验收={_show(no_acceptance)} 未知来源={_show(unknown)}"
        + ("" if rows else "（无条目）"),
        "为每条需求补 acceptance，并让 source_id 指向已登记的观点或方案",
        detail={"no_acceptance": no_acceptance, "unknown_source": unknown},
        reason_code=trace_reason,
        waiting=not rows))

    # G4.titles：标题不重复
    titles = [_text(row.get("title")) for row in rows if _text(row.get("title"))]
    duplicates = sorted({title for title in titles if titles.count(title) > 1})
    ok = bool(titles) and not duplicates
    checks.append(_check("G4.titles", "需求标题无重复", ok, "count",
                         f"titles={len(titles)} duplicates={_show(duplicates)}"
                         + ("" if titles else "（无标题）"),
                         "合并或改写重复标题", detail={"duplicates": duplicates},
                         reason_code=None if ok else ("duplicate_title" if duplicates
                                                      else "missing_artifact"),
                         waiting=not titles))

    # G4.unresolved：未决项已显式登记（可为空，登记即通过）
    registered = "unresolved" in content and isinstance(content.get("unresolved"), list)
    unresolved = _list(content.get("unresolved"))
    checks.append(_check(
        "G4.unresolved", "未决项已显式登记", registered, "fact",
        (f"unresolved=已登记（{len(unresolved)} 项）"
         + (f" items={_show(unresolved)}" if unresolved else "，均为空"))
        if registered else "unresolved=未登记（空数组也算登记，缺失不算）",
        "在规格里显式写出 unresolved（没有未决项就登记为空数组）",
        detail={"unresolved": len(unresolved) if registered else None},
        reason_code=None if registered else "unregistered_field", waiting=not registered))
    return checks


# --------------------------------------------------------------------------- #
# G5 签收
# --------------------------------------------------------------------------- #

def _expired(decision, waiting):
    """未回复/过期回复都不算确认。返回 (是否过期, 说明)。

    False = 明确未过期；True = 明确过期；None = 时间未登记/无法解析（不猜，只记录）。
    """
    decided = _text(decision.get("decided_at")) or _text(decision.get("timestamp"))
    expires = _text(_dict(waiting).get("expires_at"))
    if not expires:
        return None, ""
    if not decided:
        return True, "decided_at 未登记，按未回复处理"
    try:
        left = datetime.fromisoformat(decided)
        right = datetime.fromisoformat(expires)
    except ValueError:
        return True, f"decided_at={decided} expires_at={expires}（时间格式无法解析，按过期处理）"
    if left.tzinfo is None or right.tzinfo is None:
        return True, "时间戳缺时区，按过期处理（不猜时区）"
    expired = left > right
    return expired, f"decided_at={decided} expires_at={expires}"


def _gate_g5(state, cfg, actor):
    checks = []
    spec, _content_map, rows = _spec_requirements(state)
    decision = _confirmation(state, "HITL-3")
    waiting = _dict(state.get("waiting"))
    scope = _text(_dict(decision).get("scope"))

    # G5.confirmation：存在确认记录且 scope 明确；过期回复不算
    if decision is None:
        checks.append(_check("G5.confirmation", "存在确认记录且范围明确", False, "fact",
                             "confirmation=缺失（decisions 里没有 HITL-3 的 approve 记录）",
                             "等待主持人在 N15 签收需求基线",
                             reason_code="no_confirmation", waiting=True))
    else:
        expired, note = _expired(decision, waiting)
        scope_ok = scope in ("all", "partial")
        if expired is True:
            checks.append(_check("G5.confirmation", "存在确认记录且范围明确", False, "fact",
                                 f"confirmation={decision.get('id')} 已过期（{note}）",
                                 "回复已过期，需要重新发起签收",
                                 reason_code="expired_reply"))
        else:
            ok = scope_ok
            checks.append(_check(
                "G5.confirmation", "存在确认记录且范围明确", ok, "fact",
                f"confirmation={decision.get('id')} scope={scope or '未登记'} "
                f"actor={decision.get('actor')}"
                + ("" if ok else "（scope 必须是 all 或 partial）")
                + (f"（{note}）" if note else ""),
                "确认记录需写明 scope=all|partial",
                detail={"scope": scope or None, "matched_by": decision.get("_matched_by")},
                reason_code=None if ok else "scope_invalid", waiting=not ok))

    # G5.scope_items：partial 时范围非空且 ⊆ 当前需求 id
    requirement_ids = {_text(row.get("id")) for row in rows if _text(row.get("id"))}
    scope_items = [item for item in _list(_dict(decision).get("scope_items")) if isinstance(item, str)]
    if decision is None:
        checks.append(_check("G5.scope_items", "签收范围与需求条目一致", False, "reference",
                             "scope=未登记 items=0 无法核对",
                             "先完成签收", reason_code="no_confirmation", waiting=True))
    elif scope == "partial":
        outside = [item for item in scope_items if item not in requirement_ids]
        ok = bool(scope_items) and not outside
        checks.append(_check(
            "G5.scope_items", "签收范围与需求条目一致", ok, "reference",
            f"scope=partial items={len(scope_items)} 需求={len(requirement_ids)}"
            + (f" 越界={_show(outside)}" if outside else "")
            + ("" if scope_items else "（部分签收必须列出 scope_items）"),
            "部分签收要列出具体需求 id 且不得越界",
            detail={"items": scope_items, "outside": outside},
            reason_code=None if ok else "scope_invalid"))
    elif scope == "all":
        checks.append(_check("G5.scope_items", "签收范围与需求条目一致", True, "reference",
                             f"scope=all items={len(requirement_ids)}（全量签收，无需 scope_items）",
                             detail={"items": len(requirement_ids)}))
    else:
        checks.append(_check("G5.scope_items", "签收范围与需求条目一致", False, "reference",
                             f"scope={scope or '未登记'} 无法核对范围",
                             "先登记 scope", reason_code="scope_invalid", waiting=True))

    # G5.spec_version：确认对象版本 == 当前规格版本
    if decision is None:
        checks.append(_check("G5.spec_version", "确认的是当前规格版本", False, "reference",
                             "confirmation=缺失，无法比对版本",
                             "先完成签收", reason_code="no_confirmation", waiting=True))
    else:
        confirmed = _dict(decision).get("spec_version")
        confirmed = confirmed if isinstance(confirmed, int) and not isinstance(confirmed, bool) else None
        artifact_id = _text(_dict(decision).get("artifact_id"))
        current = _number(_dict(spec).get("version"), None)
        if confirmed is None and artifact_id and spec is not None:
            ok = artifact_id == _text(spec.get("id"))
            checks.append(_check(
                "G5.spec_version", "确认的是当前规格版本", ok, "reference",
                f"spec={_dict(spec).get('id')}@{current} confirmation@{confirmed}"
                f"（未登记 spec_version，按 artifact_id={artifact_id} 兜底比对）",
                "确认记录需写明 spec_version",
                detail={"plan": None, "artifact_id": artifact_id},
                reason_code=None if ok else "version_mismatch"))
        else:
            ok = confirmed is not None and confirmed == current
            checks.append(_check(
                "G5.spec_version", "确认的是当前规格版本", ok, "reference",
                f"spec={_dict(spec).get('id')}@{current} "
                f"confirmation@{confirmed if confirmed is not None else '未登记'}"
                + ("" if ok else "（版本不一致）"),
                "在确认记录里写入 spec_version，并确认最新版本",
                detail={"spec_version": current, "confirmed": confirmed},
                reason_code=None if ok else "version_mismatch"))

    # G5.signer_permission：确认人具备 host 能力
    try:
        who = permissions.normalize(actor)
        allowed = permissions.can(actor, "signoff_hitl3", state)
        evidence = f"actor={who['id']} seat={who['seat']} role={who['role']} " \
                   f"signoff_hitl3={str(allowed).lower()}"
        detail = {"actor": who["id"], "seat": who["seat"], "role": who["role"]}
        reason = None if allowed else "invalid_identity"
    except permissions.Forbidden as exc:
        allowed = False
        evidence = f"actor={actor!r}（{exc}）signoff_hitl3=false"
        detail = {"actor": None}
        reason = "invalid_identity"
    checks.append(_check("G5.signer_permission", "确认人具备签收权限", allowed, "permission",
                         evidence, "由主持人执行签收", detail=detail, reason_code=reason))

    # G5.objections
    blocking = _open_blocking(state)
    ok = not blocking
    checks.append(_check(
        "G5.objections", "无阻塞异议", ok, "count",
        f"open_blocking={len(blocking)} objections={len(_list(state.get('objections')))}"
        + (f" ids={_show(item.get('id') for item in blocking)}" if blocking else ""),
        "先关闭阻塞异议再签收", detail={"open_blocking": len(blocking)},
        reason_code=None if ok else "blocking_objection"))
    return checks


_GATE_FUNCS = {
    "G0": _gate_g0, "G1": _gate_g1, "G2": _gate_g2,
    "G3": _gate_g3, "G4": _gate_g4,
}


# --------------------------------------------------------------------------- #
# F2 evaluate
# --------------------------------------------------------------------------- #

def evaluate(gate_id, ctx):
    """门禁求值。纯函数；同一输入永远同一输出。

    ctx 只保证三把钥匙：{"state", "rule_config", "actor"}。
    state 缺失（或不是 dict / 是空 dict）→ verdict="not_applicable"，不抛异常。
    """
    ctx = ctx if isinstance(ctx, dict) else {}
    gate_id = gate_id if isinstance(gate_id, str) else ""
    supplied = ctx.get("rule_config")
    if isinstance(supplied, dict) and supplied:
        cfg = deepcopy(supplied)
        fallback = bool(cfg.get("_fallback"))
    else:
        cfg, fallback = _resolve_config()[:2]

    rule_version = _text(cfg.get("version")) or RULE_VERSION
    state = ctx.get("state")
    actor = ctx.get("actor")
    # 先取版本号：下面两条提前返回（未知门禁 / 缺快照）也要用它，
    # 晚了会变成闭包引用未绑定变量（NameError），而门禁求值绝不能抛异常。
    version = _number(_dict(state).get("version"), None) if isinstance(state, dict) else None

    def assemble(checks):
        blocking = [item["id"] for item in checks if not item["passed"]]
        next_actions = []
        waiting_only = True
        for item in checks:
            if item["passed"]:
                continue
            if not item["_waiting"]:
                waiting_only = False
            hint = _text(item.get("_next"))
            if hint and hint not in next_actions:
                next_actions.append(hint)
        passed = bool(checks) and not blocking
        if passed:
            verdict = "passed"
        elif checks and waiting_only:
            verdict = "waiting"
        else:
            verdict = "blocked"
        clean = []
        for item in checks:
            entry = {key: value for key, value in item.items() if not key.startswith("_")}
            clean.append(entry)
        return passed, verdict, clean, blocking, next_actions

    def result(passed, verdict, checks, blocking, next_actions):
        return {
            "id": gate_id,
            "gate_id": gate_id,
            "rule_version": rule_version,
            "passed": passed,
            "verdict": verdict,
            "checks": checks,
            "blocking": blocking,
            "next_actions": next_actions,
            "computed_at": _now(),
            "input_version": version,
            "config_fallback": fallback,
        }

    # 1) 未知门禁
    if gate_id not in GATE_IDS:
        return result(False, "not_applicable", [], [], [f"未知门禁 {gate_id or '<空>'}"])

    # 2) 缺运行快照 → 不可判定，不抛
    if not isinstance(state, dict) or not state:
        return result(False, "not_applicable", [], [], ["缺少运行快照"])

    # 3) 真计算
    try:
        if gate_id == "G5":
            raw = _gate_g5(state, cfg, actor)
        else:
            raw = _GATE_FUNCS[gate_id](state, cfg)
    except Exception as exc:  # 门禁不能因为脏数据把流程打崩
        item = _check(f"{gate_id}.internal", "门禁计算未出错", False, "fact",
                      f"计算异常 {type(exc).__name__}：{exc}", "检查 state 结构",
                      reason_code="insufficient_checks")
        raw = [item]
    if not raw:
        raw = [_check(f"{gate_id}.checks", "门禁至少有一项检查", False, "fact",
                      "checks=0（未产出任何检查项）", "补齐门禁判据",
                      reason_code="insufficient_checks")]
    passed, verdict, checks, blocking, next_actions = assemble(raw)
    return result(passed, verdict, checks, blocking, next_actions)


# --------------------------------------------------------------------------- #
# F4 分歧分流矩阵
# --------------------------------------------------------------------------- #

ROUTE_TABLE = {
    "fact": {"path": "evidence", "closer": ["author", "recorder"], "requires_reason": False,
             "reason_code": "fact_pending_evidence"},
    "tradeoff": {"path": "compare", "closer": ["host"], "requires_reason": True,
                 "reason_code": "tradeoff_compare"},
    "value": {"path": "human", "closer": ["host"], "requires_reason": True,
              "reason_code": "value_needs_human"},
}

_PATH_CAPABILITY = {
    "evidence": "resolve_fact",
    "compare": "resolve_tradeoff",
    "human": "resolve_value",
}


def route(objection):
    """异议 → 处理路径。blocking 且未解决的，一律挡门禁（同类型规则）。"""
    objection = _dict(objection)
    kind = _text(objection.get("type"))
    spec = ROUTE_TABLE.get(kind)
    if spec is None:
        spec = {"path": "human", "closer": ["host"], "requires_reason": True,
                "reason_code": "unknown_objection_type"}
    return {
        "path": spec["path"],
        "closer": list(spec["closer"]),
        "requires_reason": spec["requires_reason"],
        "reason_code": spec["reason_code"],
        "objection_type": kind or None,
        "blocks_gate": objection.get("blocking") is True and objection.get("status") == "open",
    }


def can_close(objection, actor, state):
    """能否关闭该异议。能力判定走 permissions.can，不自己判角色字符串。"""
    objection = _dict(objection)
    plan = route(objection)
    capability = _PATH_CAPABILITY.get(plan["path"])
    if capability is None:
        return False
    if not permissions.can(actor, capability, state):
        return False
    if not plan["requires_reason"]:
        # fact：提出者本人或记录人（host 由权限矩阵兜住）。
        try:
            who = permissions.normalize(actor)
        except permissions.Forbidden:
            return False
        if who["role"] == "host" or who["seat"] == "recorder":
            return True
        return who["seat"] == _text(objection.get("role"))
    return True


def describe_gates():
    """门禁 → 检查项清单（供文档核对，零参数）。"""
    return [{"id": gate_id, "checks": [item[0] for item in CHECKS[gate_id]]} for gate_id in GATE_IDS]


def check_ids():
    """29 条 check id 的扁平清单，与 config/gates 的 gates[*].checks 逐一对齐。"""
    return [item[0] for gate_id in GATE_IDS for item in CHECKS[gate_id]]

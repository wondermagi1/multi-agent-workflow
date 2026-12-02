"""状态构造：给 `rules.evaluate` 喂"缺字段 / 有异议 / 多版本"的 state。

门禁用例（TEST-01/02）大多不需要跑完整流程 —— 跑一遍要 79 条事件、20 次模型调用，
而判据是纯函数。这里用构造器精确控制每一个输入字段，**只构造判据真正读的那几个键**
（其余留空，让"缺失 ≠ 0"的语义真的生效）。
"""

from __future__ import annotations

from copy import deepcopy

from workflow import rules

REQUIRED_ROLES = ("product", "technology", "evidence", "challenger")
EVALUATOR_ROLES = ("product", "user", "technology")
DIMENSIONS = ("价值", "可行性", "资源", "风险", "可验证性")


def seats(required_roles=REQUIRED_ROLES):
    """契约 §3 G1 的席位表：role / label / required 三键，与 engine 写的一致。"""
    return [{"id": role, "role": role, "label": role, "required": True} for role in required_roles]


def stances(rows, round_=1):
    """`[("product","support"), …]` → state.stances。"""
    return [{"role": role, "stance": stance, "round": round_, "rationale": "依据"} for role, stance in rows]


def tasks(ids=("W01", "W02"), dependencies=None):
    """任务图：`dependencies` 形如 `{"W02": ["W01"]}`。"""
    dependencies = dependencies or {}
    return [
        {"id": task_id, "title": task_id, "role": "product", "difficulty": "low",
         "depends_on": list(dependencies.get(task_id, []))}
        for task_id in ids
    ]


def brief(*, summary="议题摘要", goals=("目标一",), constraints=(), assumptions=()):
    return {"summary": summary, "goals": list(goals), "constraints": list(constraints),
            "assumptions": list(assumptions), "tasks": tasks()}


def artifact(kind, content, *, artifact_id="A-1", version=5):
    return {"id": artifact_id, "kind": kind, "title": kind, "content": content,
            "node": "N01", "version": version, "created_at": "2026-12-02T00:00:00.000+00:00"}


def spec_artifact(requirements=None, *, unresolved=(), version=9, artifact_id="A-9"):
    """需求规格工件。`requirements` 为 `[(id, title, acceptance, source_id)]`。"""
    rows = requirements if requirements is not None else [
        ("REQ-1", "需求一", "可核查判据", "C-1"),
        ("REQ-2", "需求二", "可核查判据", "C-1"),
    ]
    return artifact("specification", {
        "requirements": [{"id": rid, "title": title, "acceptance": acceptance, "source_id": source}
                         for rid, title, acceptance, source in rows],
        "plan_id": "PLAN-1",
        "unresolved": list(unresolved),
    }, artifact_id=artifact_id, version=version)


def plan_artifact(*, plan_id="PLAN-1", version=7, candidates=("C-1", "C-2"), approach=None,
                  risks=("风险一",), validation=("验证一",), artifact_id="A-7"):
    return artifact("plan", {
        "id": plan_id, "title": "方案", "scope": "范围",
        # G2.comparability 要求 approach ≥ min_plan_approach_chars（40 字）且写明保留/放弃，
        # 所以默认值必须真的够长 —— 否则"基线能过"这件事本身就不成立。
        "approach": approach if approach is not None else (
            "保留 C-1 作为首阶段主线，放弃 C-2 的并行推进：当前资源只够支撑一条主链，"
            "并行会让依赖汇合点无法验收，因此按依赖顺序串行推进。"
        ),
        "resources": "按当前预算调度",
        "candidates": [{"id": item} for item in candidates],
        "risks": list(risks), "validation": list(validation),
    }, artifact_id=artifact_id, version=version)


def review(role, *, plan_version=7, passed=True, verdict=None, score=4, violations=(),
           scores=None, artifact_id="A-8"):
    """一名评价者的评价记录（`G3` 逐席读的就是这些字段）。"""
    return {
        "role": role, "focus": role, "inputs": {"plan_version": plan_version, "plan_id": "PLAN-1"},
        "verdict": passed if verdict is None else verdict,
        "passed": passed, "reason": "理由",
        "scores": scores if scores is not None else [{"dimension": d, "score": score} for d in DIMENSIONS],
        "constraint_violations": list(violations),
    }


def evaluation_artifact(reviews=None, *, artifact_id="A-8", version=9):
    return artifact("evaluation", {"reviews": reviews if reviews is not None else
                                   [review(role) for role in EVALUATOR_ROLES]},
                    artifact_id=artifact_id, version=version)


def decision(*, decision_id="D-1", node="N15", action="approve", scope="all", scope_items=(),
             spec_version=None, artifact_id=None, actor="u-host", decided_at=None, request_id=None):
    row = {"id": decision_id, "node": node, "action": action, "note": "决定理由",
           "timestamp": decided_at or "2026-12-02T00:00:00.000+00:00",
           "version": 9, "actor": actor, "scope": scope, "scope_items": list(scope_items)}
    if spec_version is not None:
        row["spec_version"] = spec_version
    if artifact_id is not None:
        row["artifact_id"] = artifact_id
    if request_id is not None:
        row["request_id"] = request_id
    return row


def objection(*, objection_id="O-1", kind="fact", blocking=True, status="open",
              role="technology", claim_id="C-1", summary="缺少实测数据"):
    return {"id": objection_id, "type": kind, "claim_id": claim_id, "role": role,
            "blocking": blocking, "summary": summary, "status": status, "round": 1}


def gate_state(**overrides):
    """一份"六门都能通过"的完整 state 基线；用 `overrides` 精确破坏其中一项。

    这是门禁负例的起点：先证明基线确实 `passed`，再改一个字段证明它确实变红。
    """
    brief_row = brief()
    state = {
        "id": "run-fixture", "version": 9, "stage": "S5", "node": "N15", "status": "ready",
        "round": 1, "max_rounds": 5, "support_threshold": 0.8,
        "seats": seats(),
        "proposals": [{"id": f"P-{index}", "role": role} for index, role in enumerate(REQUIRED_ROLES, 1)],
        "proposal_release": True,
        "claims": [{"id": "C-1", "text": "观点", "source_ids": ["P-1"]}],
        "candidates": [{"id": "C-1"}, {"id": "C-2"}],
        "stances": stances([(role, "support") for role in REQUIRED_ROLES]),
        "objections": [],
        "decisions": [decision(request_id="HITL-1", node="N02", spec_version=None),
                      decision(decision_id="D-2", spec_version=9)],
        "artifacts": [
            artifact("brief", brief_row),
            artifact("brief_baseline", {**brief_row, "source_id": "A-1"}, artifact_id="A-2"),
            plan_artifact(),
            evaluation_artifact(),
            spec_artifact(),
        ],
        "attempts": [],
        "confirmations": [],
        "waiting": None,
    }
    for key, value in overrides.items():
        state[key] = value
    return state


def config(**overrides):
    """规则表副本；用例改完不影响下一次（`rule_config()` 本身就是深拷贝）。"""
    cfg = deepcopy(rules.rule_config())
    cfg.update({"_fallback": False})
    cfg.update(overrides)
    return cfg


def evaluate(gate_id, state, *, actor=None, rule_config=None):
    """`rules.evaluate` 的薄包装：默认带上真实规则表与 host 身份。"""
    return rules.evaluate(gate_id, {
        "state": state,
        "rule_config": rule_config if rule_config is not None else config(),
        "actor": actor if actor is not None else {"id": "u-host", "seat": "host", "role": "host"},
    })


def blocking_of(result):
    return result["blocking"]


def check(result, check_id):
    """按 id 取一条检查项；取不到直接失败（不是 `None` 静默）。"""
    for item in result["checks"]:
        if item["id"] == check_id:
            return item
    raise AssertionError(f"{result.get('id')} 里没有检查项 {check_id}；现有 {[c['id'] for c in result['checks']]}")

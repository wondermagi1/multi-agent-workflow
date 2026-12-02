# 门禁 G0–G5 判据表（RULE-01 / 契约 §3）

> 唯一真源是 `docs/CONTRACT.md` §3。本文档是 RULE 模块的**实现说明**：字段、判据、理由码、与 ORCH 的边界。
> 代码：`workflow/rules.py`。规则数据：`config/gates/rules-2026.12.02.json`。

---

## 1. 版本与生效范围

| 项 | 值 |
| --- | --- |
| `RULE_VERSION` | `gates-2026.12.02` |
| 配置文件 | `config/gates/rules-2026.12.02.json`（文件名优先匹配 `rules-<RULE_VERSION>.json`，否则取目录里字典序最大的 `*.json`） |
| 内联兜底 | `rules.DEFAULT_CONFIG`（配置缺失 / JSON 损坏 / 缺 `version` 时启用） |
| 入口 | `rules.evaluate(gate_id, ctx) -> GateResult` |
| 门数 / 检查项 | 6 门 / 29 项（`rules.check_ids()` 可打印） |

**配置回落**：读不到或解析失败时用 `DEFAULT_CONFIG`，返回的 GateResult 带 `"config_fallback": true`，`rule_config()` 结果带 `"_fallback": true` 与 `"_fallback_reason"`。
**不抛异常**：门禁不能因为一份 JSON 丢了就把整条流程打挂。

**回放旧版本不重算**：`GateResult["rule_version"]` 取注入的 `ctx["rule_config"]["version"]`，历史 `state["gates"][]` 原样保留。TRACE/UI 展示历史门禁时读存档，**不得**用当前 `rules` 重算。道理很直白：一条 12 月 2 日签收的决定，不能因为 12 月 5 日改了阈值就变成"当时没通过"。

---

## 2. 六门 29 项总表

`kind ∈ {fact, ratio, count, reference, permission}`，只用于 UI 分组。

| check id | 门 | kind | 判据一句话 | evidence 模板 |
| --- | --- | --- | --- | --- |
| `G0.brief` | G0 定题 | fact | 简报存在且 `summary` 非空、`goals` ≥1 | `brief=A-1 goals=2 summary=16字` |
| `G0.constraints` | G0 定题 | count | `constraints`/`assumptions` **登记即通过**（允许空数组） | `constraints=0（已登记为空） assumptions=0（已登记为空）` |
| `G0.tasks` | G0 定题 | count | 任务图非空、id 唯一、`depends_on ⊆ id`、Kahn 无环 | `tasks=4 edges=4 acyclic=true` |
| `G0.seats` | G0 定题 | count | `state["seats"]` 存在且 `required` ≥1 | `seats=4 required=4/4 roles=product,technology,...` |
| `G0.hitl1` | G0 定题 | fact | 存在 HITL-1 的 `approve` 确认记录 | `decision=D-1 actor=u-host` |
| `G1.proposals` | G1 讨论 | count | 提案数 == required 席位数 且 `proposal_release is True` | `proposals=4/4 release=true` |
| `G1.candidates` | G1 讨论 | count | 候选方向 ≥ `min_candidates` | `candidates=3 >= 2` |
| `G1.objections` | G1 讨论 | count | 无 `status=open and blocking=True` 的异议 | `open_blocking=1 objections=3 ids=O-1（value）` |
| `G1.stances` | G1 讨论 | count | 每个 required 席位都有立场或缺失记录；**缺席单列** | `stances=4/4 absent=1 round=2（缺席：challenger，不计为赞同）` |
| `G1.support` | G1 讨论 | ratio | `support / required 席位总数 >= support_threshold` | `support=3/4=0.75 < 0.8（conditional=1 absent=0 oppose=0 未表态=0）` |
| `G1.rounds` | G1 讨论 | count | `round <= max_rounds` | `round=2 <= max_rounds=5` |
| `G2.fields` | G2 方案 | fact | `title/scope/approach/resources` 齐全 | `plan=A-7 fields=4/4` |
| `G2.candidates` | G2 方案 | count | 方案引用了 ≥1 个候选方向且 id 都能对上 | `plan_candidates=2 known=3 unknown=none` |
| `G2.comparability` | G2 方案 | fact | 候选 ≥2，`approach` ≥40 字且含「保留」或「放弃」 | `candidates=2 >= 2 approach_len=58 保留/放弃=有` |
| `G2.risks_validation` | G2 方案 | count | `risks`、`validation` 各 ≥1 | `risks=2 validation=2` |
| `G3.reviews` | G3 评价 | count | `len(reviews)==3` 且角色集合 = `{product,user,technology}` | `reviews=3 roles=product,user,technology` |
| `G3.plan_version` | G3 评价 | reference | 三席 `inputs.plan_version` 唯一且 == 当前 plan 版本 | `plan=A-7@30 reviews@30,31（版本不一致：期望 30）` |
| `G3.verdicts` | G3 评价 | fact | `passed == verdict and not constraint_violations`，逐席校验 | `reviews=3 自洽=3 violations=0` |
| `G3.scores` | G3 评价 | count | 所有分数 ∈ `[score_min, score_max]` | `scores=15 in_range=15 [1,5] min=3 max=5` |
| `G3.objections` | G3 评价 | count | 无 open+blocking 异议 | `open_blocking=0 objections=1` |
| `G4.items` | G4 规格 | count | 需求条目 ≥1 | `requirements=2 >= 1` |
| `G4.traceability` | G4 规格 | reference | 每条有 `acceptance` 且 `source_id ∈ claims ∪ {plan.id}` | `items=2 ok=2 缺验收=none 未知来源=none` |
| `G4.titles` | G4 规格 | count | 标题无重复 | `titles=2 duplicates=none` |
| `G4.unresolved` | G4 规格 | fact | `unresolved` 键**存在**（可为 `[]`，登记即通过） | `unresolved=已登记（0 项），均为空` |
| `G5.confirmation` | G5 签收 | fact | 存在确认记录且 `scope ∈ {all, partial}`；过期回复不算 | `confirmation=D-3 scope=all actor=u-host` |
| `G5.scope_items` | G5 签收 | reference | `partial` 时 `scope_items` 非空且 ⊆ 当前需求 id | `scope=partial items=2 需求=2 越界=REQ-99` |
| `G5.spec_version` | G5 签收 | reference | 确认对象版本 == 当前 specification 工件 `version` | `spec=A-9@40 confirmation@39（版本不一致）` |
| `G5.signer_permission` | G5 签收 | permission | 确认人具备 `signoff_hitl3`（走 `permissions.can`） | `actor=u-product seat=product role=participant signoff_hitl3=false` |
| `G5.objections` | G5 签收 | count | 无 open+blocking 异议 | `open_blocking=1 objections=3 ids=O-2` |

核对代码侧清单：

```bash
python -c "import workflow.rules as r; print('\n'.join(r.check_ids()))"
python -c "import workflow.rules as r; print(len(r.check_ids()))"   # 29
```

---

## 3. 单门详述 + 真实 GateResult 片段

### G0 定题（5 项）

要点：**约束允许为空，但必须登记**。`constraints` 字段缺失判 false（`unregistered_field`），字段存在且为 `[]` 判 true 并写明「已登记为空」。这两件事在证据里长得不一样，是刻意的——审计时要能分清"没有约束"和"没人想过约束"。

任务图用自己实现的 Kahn 拓扑，**不 import engine**（会循环依赖）。四类失败分别给不同理由码：空图 `missing_artifact`、重复 id `duplicate_id`、未知依赖 `unknown_dependency`、环 `cyclic_dependency`。

```json
{
  "id": "G0", "gate_id": "G0", "rule_version": "gates-2026.12.02",
  "passed": false, "verdict": "waiting",
  "checks": [
    {"id": "G0.brief", "label": "简报存在且目标明确", "passed": true, "kind": "fact",
     "evidence": "brief=A-1 goals=2 summary=16字"},
    {"id": "G0.constraints", "label": "约束与假设已登记", "passed": true, "kind": "count",
     "evidence": "constraints=0（已登记为空） assumptions=1（已登记）"},
    {"id": "G0.tasks", "label": "任务图非空、依赖已定义且无环", "passed": true, "kind": "count",
     "evidence": "tasks=4 edges=4 acyclic=true"},
    {"id": "G0.seats", "label": "席位已固定", "passed": true, "kind": "count",
     "evidence": "seats=4 required=4/4 roles=product,technology,evidence,challenger"},
    {"id": "G0.hitl1", "label": "HITL-1 定题已确认", "passed": false, "kind": "fact",
     "evidence": "decisions=0 中无 HITL-1 的 approve 记录",
     "reason_code": "no_confirmation"}
  ],
  "blocking": ["G0.hitl1"],
  "next_actions": ["等待主持人在 N02 确认议题简报"],
  "computed_at": "2026-12-02T14:20:11.482+00:00",
  "input_version": 5, "config_fallback": false
}
```

### G1 讨论（6 项）—— 分母不缩小

这一门是整个作业的核心，也是最容易做假的一门。三条硬规矩：

1. **分母 = required 席位总数**，不是"表态人数"。缺席席位**不从分母移除**。
2. `conditional`（有条件赞同）与 `absent`（缺席）**都不算 support**。
3. 缺席在 `G1.stances` 的 evidence 里单列 `absent=1`，在 `G1.support` 的 detail 里给 `absent` 计数。

推算走过的两种失败形态（都来自 `tmp/rule_selftest.py` 的真实输出）：

```
# 同意率不足：三支持一有条件
[FAIL] G1.support | support=3/4=0.75 < 0.8（conditional=1 absent=0 oppose=0 未表态=0）[ratio_below_threshold]

# 缺席：三支持一缺席 —— 分母仍是 4，不是 3
[PASS] G1.stances | stances=4/4 absent=1 round=1（缺席：challenger，不计为赞同）
[FAIL] G1.support | support=3/4=0.75 < 0.8（conditional=0 absent=1 oppose=0 未表态=0）[ratio_below_threshold]
```

注意第二段里 `G1.stances` 是 **PASS**：缺席也算"表态过（缺席）"，流程能往下走；但赞同率照样不过。这两件事分开判，才不会出现"少来一个人就自动达标"。

`state["seats"]` 缺失时**不给分母**——`support=未登记/未登记`，verdict 落 `waiting`（`seats_unregistered`）。绝不把未知当 0，也绝不把未知当达标。

### G2 方案（4 项）

`G2.comparability` 是防"假比较"的：光有 ≥2 个候选不够，`approach` 必须真的写出取舍（长度 ≥40 字且含「保留」或「放弃」）。短路情况下 evidence 直接写 `未说明理由`，理由码 `plan_not_comparable`。

### G3 评价（5 项）

**禁止用平均分代替逐席 verdict**（契约 §3 与 RULE.md §5.6）。所以：

- `G3.verdicts` 逐席校验 `passed == (verdict and not constraint_violations)`，一席不自洽就列进 evidence；
- `G3.scores` 只查范围，不聚合；
- `G3.plan_version` 查三席是不是评的同一版本——这是基线 `_clean_evaluation` 完全漏掉的一条。

版本不一致的真实输出：

```
[FAIL] G3.plan_version | plan=A-7@30 reviews@30,31（版本不一致：期望 30）[version_mismatch]
```

### G4 规格（4 项）

`source_id` 必须落在 `claims[].id ∪ {plan.id, plan.content.id}` 里。失配时 evidence 逐条列出 `REQ-3->C-99` 这种形状，理由码 `unknown_source`。

`unresolved` 与 G0 的 `constraints` 同一个口子：**键在就通过**，值可以是 `[]`。

### G5 签收（5 项）

四条容易漏的：

1. **过期回复不算确认**：`decided_at > expires_at` → `expired_reply`。`expires_at` 未登记的情形**不作废**（pending 信息缺失不等于过期），但 `decided_at` 缺失按未回复处理（判过期）。
2. **版本对不上**：`confirmation["spec_version"] != specification["version"]` → `version_mismatch`。兼容旧记录：没写 `spec_version` 但有 `artifact_id` 时按 id 兜底比对，evidence 会写明"按 artifact_id 兜底"。
3. **确认人权限**：调 `permissions.can(actor, "signoff_hitl3", state)`，不自己判 seat 字符串。非法身份 → `invalid_identity`。
4. **partial 越界**：`scope_items` 里有不在当前需求 id 集合里的 → `scope_invalid`，evidence 列出越界 id。

---

## 4. 理由码表（`reason_code`）

检查项失败时附带 `reason_code`，供 UI 分组与 TRACE 归档。契约点名的 8 个 + 本模块细化的补充码：

| reason_code | 用于 | 含义 |
| --- | --- | --- |
| `expired_reply` | G5.confirmation | 回复已过期，不算确认 |
| `absent_seat` | G1.stances | 席位缺席（不计赞同，分母不缩小） |
| `blocking_objection` | G1/G3/G5.objections | 有未关闭的阻塞异议 |
| `version_mismatch` | G3.plan_version / G5.spec_version | 比对双方版本不一致 |
| `unknown_source` | G2.candidates / G4.traceability | 引用了未知来源标识 |
| `duplicate_title` | G4.titles | 需求标题重复 |
| `ratio_below_threshold` | G1.support | 有效赞同比低于阈值 |
| `plan_not_comparable` | G2.comparability | 方案未说明保留/放弃理由 |
| `missing_artifact` | 全门 | 所需产物尚未生成 |
| `unregistered_field` | G0/G2/G4 | 必填字段未登记 |
| `seats_unregistered` | G0.seats / G1.* | 席位表未登记，无法核对 |
| `no_confirmation` | G0.hitl1 / G5.* | 没有对应的确认记录 |
| `scope_invalid` | G5.confirmation / G5.scope_items | scope 非法或 scope_items 越界 |
| `invalid_identity` | G5.signer_permission | 身份不在席位/角色枚举内或无权签收 |
| `insufficient_checks` | 任意 | 门禁没产出检查项（不应发生） |
| `duplicate_id` | G0.tasks | 任务 id 重复 |
| `unknown_dependency` | G0.tasks | 依赖引用了不存在的任务 |
| `cyclic_dependency` | G0.tasks | 任务图有环 |
| `rounds_exceeded` | G1.rounds | 讨论轮次超上限 |
| `verdict_inconsistent` | G3.verdicts | 逐席 verdict 与 passed 不自洽 |
| `constraint_violated` | G3.verdicts | 有硬约束违反 |
| `missing_acceptance` | G4.traceability | 需求缺验收条件 |
| `score_out_of_range` | G3.scores | 分数越界 |
| `unknown_objection_type` | `route()` | 异议类型不在 fact/tradeoff/value 内 |

---

## 5. 自洽不变量（写死在 `evaluate` 内部）

1. `passed == all(checks[].passed)` 且 `checks` 非空；
2. `blocking == [c["id"] for c in checks if not c["passed"]]`；
3. `passed == True` ⇒ `blocking == []`；
4. `verdict == "passed"` ⇔ `passed is True`；
5. `verdict == "waiting"` ⇔ 全部失败项都只是"东西还没到"（`missing_artifact / unregistered_field / seats_unregistered / absent_seat / no_confirmation`），没有一条是规则被违反；
6. 每条 check 都有非空 `evidence` 字符串。

调用方**不能**传 `passed` 进来——`evaluate` 自己算。

`ctx` 缺失时的行为（全部实测不抛）：

| ctx | 返回 |
| --- | --- |
| `{}` / `None` / `{"state": {}}` / `{"state": None}` | `verdict="not_applicable"`, `checks=[]`, `blocking=[]`, `next_actions=["缺少运行快照"]` |
| `gate_id` 不在 `GATE_IDS` | `verdict="not_applicable"`, `next_actions=["未知门禁 GX"]` |
| 规则计算内部异常 | 单条 `{gate}.internal` 失败项，`verdict="blocked"`，**不往上抛** |

---

## 6. 与 ORCH 的边界

### ctx 字段

```python
rules.evaluate(gate_id, {"state": state, "rule_config": rules.rule_config(), "actor": actor})
```

- `rule_config` 缺省/为 `None` 时模块自己读配置文件（仍会回落）。
- `actor` 只在 `G5.signer_permission` 用到；`None` 表示默认主持人。

### `state` 里用到的键（缺任何一个都判失败，不抛）

`version, status, node, round, max_rounds, support_threshold, seats[], proposals[], proposal_release, claims[], candidates[], stances[], objections[], decisions[], artifacts[], attempts[], waiting`

`artifacts[]` 按 `kind` 找：`brief` / `brief_baseline`、`plan`、`evaluation`、`specification`。

### `state["seats"]` 形状（ORCH 必须逐字如此）

```json
[{"role": "product", "label": "产品与用户", "required": true}, ...]
```

### 确认记录形状（G5 依赖）

```json
{"id": "D-3", "action": "approve", "note": "...", "timestamp": "...", "decided_at": "...",
 "actor": "u-host", "request_id": "HITL-3", "node": "N15",
 "scope": "all|partial", "scope_items": ["REQ-1"], "spec_version": 7, "artifact_id": "A-12"}
```

兼容性：老记录没有 `request_id` 时，按 `node` 兜底匹配（`HITL-1→N02`、`HITL-2→N09`、`HITL-3→N15`、`DELIVERY→DEV-A`），evidence 的 `detail.matched_by` 会标明走的是哪条路。

### ORCH 侧必须做的两件事（已写进 INTEGRATION-NOTES）

1. 调 `evaluate` 的**时点**要对：G0 在人工确认**之后**、G2/G4 在产物**落库之后**、G5 在签收记录**写入之后**。门禁求值早一步，就会看到"东西还没到"。
2. 结果整体 append 到 `state["gates"]`，`node`/`round` 由 ORCH 补（我的返回里不带这两个展示字段）。

---

## 7. 规则版本变更记录

### `gates-2026.12.02`（当前）

自基线 `codex/workflow-prototype @92b45fa` 起，六门全部改为真计算：

| 门 | 基线状态 | 现在 |
| --- | --- | --- |
| G0 | 图章 2 项 `("议题和目标明确", True)` | 5 项真算（简报/约束/任务图/席位/HITL-1） |
| G1 | 半真 6 项，缺席被当反对且无 absent 区分 | 6 项真算，分母固定为 required 席位，缺席单列 |
| G2 | 图章 2 项 `("范围、路径和资源齐全", True)` | 4 项真算（字段/候选引用/可比较性/风险验证） |
| G3 | 半真 3 项，只看聚合 `passed` | 5 项真算，**新增三席同一方案版本校验** |
| G4 | 图章 1 项 `("每条需求可追溯且可验收", True)` | 4 项真算（条目/追溯/标题唯一/未决项） |
| G5 | 图章 2 项 `("当前版本与范围已确认", True)` | 5 项真算，**新增版本比对、权限校验、过期回复** |

旧版本号保留说明：`GateResult["rule_version"]` 逐条记录求值时的版本，历史 `state["gates"][]` 不重算。`gates-2026.12.02` 之前通过的图章门禁会保留它当时的 `rule_version`，UI 应如实显示为旧口径。

---

## 8. 分歧分流矩阵（RULE-03）

`rules.route(objection)` → `{"path", "closer", "requires_reason", "reason_code", "blocks_gate"}`

| type | path | closer | requires_reason | reason_code |
| --- | --- | --- | --- | --- |
| `fact` 事实 | `evidence` | 提出者本人（`objection["role"]` 对应席位）或 recorder | False | `fact_pending_evidence` |
| `tradeoff` 权衡 | `compare` | `host` | True | `tradeoff_compare` |
| `value` 价值 | `human`（HITL-2） | `host` | True | `value_needs_human` |
| 未知类型 | `human` | `host` | True | `unknown_objection_type` |
| `blocking=True` 且 `status=open` | 一律挡门禁 | 同类型 | 同类型 | `blocks_gate: true` |

`rules.can_close(objection, actor, state)` 内部调 `permissions.can(actor, "resolve_fact"|"resolve_tradeoff"|"resolve_value", state)`，**不自己判 seat 字符串**。`fact` 类额外要求：actor 是 host、recorder，或者就是提出该异议的那个席位。

---

## 9. 禁止事项（自检口径）

```bash
# 1. 不许有 ("标签", True) 字面量门禁 —— 必须无输出
grep -nE '\(\s*"[^"]+"\s*,\s*True\s*\)' workflow/rules.py workflow/permissions.py

# 2. 不许 import engine（循环依赖）
grep -n "import engine\|from .engine\|from workflow.engine" workflow/rules.py

# 3. 不许 IO（除 rule_config 读配置）
grep -nE "sqlite3|open\(|Path\(.*\)\.write" workflow/rules.py
```

`rules.py` 唯一的文件读取是 `rule_config()`/`_load_config()` 读 `config/gates/*.json`。不碰 sqlite、不调模型、不用 `time.time()` 参与判定（只有 `computed_at` 打点用 `datetime.now`）。

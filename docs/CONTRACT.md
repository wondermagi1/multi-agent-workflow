# 第11组 作业三 · 实现契约（唯一真源）

> 本文件是六个工作包并行开发的**冻结接口**。任何跨模块的改动先改这里，再改代码。
> 基座：`codex/workflow-prototype @92b45fa`（已导入本仓库，`git log` 可见 baseline 提交）。
> 交付目标：作业三文档里的全部可交付物，本地可运行、可演示、可验证。

---

## 0. 一句话产品定义

一个**本地单机**的多智能体软件工程工作台：输入一段需求 → 六阶段（S0–S5）+ 实现交付（DEV）→ 四席独立提案、聚类、质询、分歧分流、收敛门禁 → 建设方案、三席评价、需求规格、人工签收 → 编码/测试/评审模拟 → 全过程事件可回查、可只读回放、可分支重跑。

**验收口径不是"界面好看"，而是"门禁能解释、事件与界面一致、重复与断线处理正确"。**

---

## 1. 文件所有权（防止并行冲突，违反即回退）

| 路径 | 唯一负责人 | 说明 |
| --- | --- | --- |
| `workflow/rules.py` | **RULE** | 门禁 G0–G5 判据、HITL 表单契约、分歧分流矩阵、规则版本。纯函数，无 IO。 |
| `config/gates/*.json` | **RULE** | 规则表版本化数据（可被 rules.py 读取或内联，二选一，**必须自洽**）。 |
| `workflow/permissions.py` | **RULE** | 身份/席位/能力矩阵。`allowed_commands(state, actor)`。 |
| `workflow/events.py` | **DATA** | 事件构造、字段校验、序号、幂等、快照/检查点、缺口检测。 |
| `workflow/store.py` | **DATA** | SQLite 持久化、增量游标、快照表、命令去重。 |
| `workflow/blackboard.py` | **DATA** | 黑板对象字典（议题/简报/提案/观点/立场/异议/决策/需求/签收）与版本关系。 |
| `workflow/engine.py` | **ORCH** | 状态机、派发、并行汇合、命令校验、暂停恢复重试、预算。 |
| `workflow/provider.py` | **ORCH** | 模型适配（demo / deepseek），席位缺席与超时语义。 |
| `workflow/replay.py` | **TRACE** | 历史重建、版本差异、分支重跑、证据索引。 |
| `app.py` | **LEAD（我）** | HTTP 路由、静态资源、安全头。只做加法。 |
| `frontend/` | **UI** | 三个文件整体重写可以，但**必须只调用契约里的接口**。 |
| `tests/support/` | **TEST** | 脚本化 provider、夹具、断言辅助。 |
| `tests/gates/` | **TEST** | TEST-01/02。 |
| `tests/workflow/` | **TEST** | TEST-03/04。 |
| `tests/contracts/` | **TEST** | 契约回归（字段/版本/权限）。 |
| `docs/**` | 各自模块写自己的 | 见 §7。 |

**规则**：只改自己名下的文件。需要别人的文件配合时，**在 `docs/INTEGRATION-NOTES.md` 里追加一条 `[REQ-TO-<模块>]`**，不要直接改。

---

## 2. 事件契约（DATA-02，全模块共用）

每个事件（`workflow/events.py` 产出，`store` 落库）：

```json
{
  "seq": 17,
  "id": "E-17",
  "run_id": "a1b2c3d4e5f6",
  "type": "gate.checked",
  "title": "G1 未通过，可继续讨论",
  "timestamp": "2026-12-02T13:45:00.123+00:00",
  "received_at": "2026-12-02T13:45:00.125+00:00",
  "stage": "S1",
  "node": "N11",
  "parent_id": "E-14",
  "related_ids": ["O-1", "A-5"],
  "object_version": 16,
  "input_snapshot_id": "S-16",
  "checksum": "sha256:9f2c…",
  "cause": "rule:G1#blocking_objections",
  "details": { }
}
```

- `type` 取值必须来自下面的**封闭词表**，新增要改本节：
  `run.created, run.paused, run.resumed, run.cancelled, run.completed, run.forked,
   node.started, node.completed, node.failed, node.blocked, gate.checked,
   agent.started, agent.completed, agent.failed, agent.absent, agent.timeout,
   proposals.released, objection.raised, objection.resolved, discussion.reopened,
   human.requested, human.approved, human.returned, step.interrupted,
   budget.exceeded, evidence.linked, delivery.committed, delivery.tested, delivery.reviewed`
- **因果不靠时间戳**：`parent_id` + `related_ids` 表达。跨并行节点的合流必须指 `parent_id` = 那次汇合事件的父。
- **序号单调**：`seq = state["version"] + 1`，不允许跳号；缺口由 `store.gaps(run_id)` 检测。
- **幂等**：同 `command_id` 重复提交不新增事件，返回原受理结果。
- **脱敏**：`content_visible: false` 期间，事件 `details` 里**不得**出现提案正文（现有 `agent.completed` 已做到，保持）。

向后兼容：老事件字段 `seq/type/title/timestamp/stage/node/details` 必须继续存在，前端不炸。

---

## 3. 门禁契约（RULE-01）

```python
# workflow/rules.py
RULE_VERSION = "gates-2026.12.02"

def evaluate(gate_id: str, ctx: dict) -> dict:
    """返回 GateResult，纯函数，不读写状态。"""
```

```python
GateResult = {
  "id": "G1",
  "rule_version": "gates-2026.12.02",
  "passed": False,
  "verdict": "blocked",          # passed | blocked | waiting | not_applicable
  "checks": [
    {"id": "G1.proposals", "label": "四份独立提案已汇合", "passed": True,
     "kind": "fact", "evidence": "proposals=4, release_seq=18"},
    {"id": "G1.support", "label": "有效赞同达到 80%", "passed": False,
     "kind": "ratio", "evidence": "support=3/4=0.75 < 0.8"},
  ],
  "blocking": ["G1.support"],
  "next_actions": ["重新获取立场", "补充证据"],
  "computed_at": "...",
  "input_version": 16,
}
```

**硬要求**：
1. **六道门禁的每一项都必须是真计算**，禁止 `("xxx", True)` 字面量。现有基线里 G0/G2/G4/G5 全是图章，必须替换。
2. 每个 check 必须带 `evidence`（人话，含实际数字/标识），这是"门禁能解释"的唯一证据。
3. `ctx` 由 ORCH 提供，包含：`state`、`rule_config`、`actor`（可能为 None）。
4. 规则版本变更 → 历史 GateResult 保留旧版本号，不重算。

### G0–G5 判据（最低要求，可增不可减）

| 门 | 必须真算的检查项 |
| --- | --- |
| G0 定题 | brief 有 summary/goals(≥1)/constraints(登记即通过，允许空但需 evidence 说明)/assumptions；任务图非空、无环、依赖都已定义；席位已固定；HITL-1 已确认 |
| G1 讨论 | 提案 4/4 已汇合且已公开；候选方向 ≥2；无 open+blocking 异议；**点名席位全部表态（缺席不计为赞同，分母不缩小）**；有效赞同比 ≥ 阈值（conditional 与 absent 都不算 support）；轮次 ≤ 上限 |
| G2 方案 | 方案字段齐全；引用了 ≥1 个候选方向；候选方向可比较（≥2）且方案说明了保留/放弃理由；风险与验证各 ≥1 |
| G3 评价 | 三名评价者**同一方案版本**；各自 `verdict` 与 `passed` 自洽；无硬约束违反；分数全在 1–5；无 open+blocking 异议 |
| G4 规格 | 每条需求有 acceptance 与可追溯 source_id（指向 claim 或 plan）；需求条目 ≥1 且无重复标题；未决项已显式登记 |
| G5 签收 | 存在确认记录且 `scope` 明确（all/partial+范围）；确认对象版本 == 当前规格版本；无 blocking；确认人具备 host 能力；未回复/过期回复不算确认 |

### 分歧分流（RULE-03）

| 类型 | 处理路径 | 谁能关闭 |
| --- | --- | --- |
| fact 事实 | 补证 → 自动可复核 | 提出者本人或记录人 |
| tradeoff 权衡 | 按规则比较 → 记录依据 | host |
| value 价值 | **必须人工裁决** HITL-2 | host，且必须写理由 |
| blocking=True 且未解决 | 一律挡门禁 | 同类型规则 |

---

## 4. 权限契约（RULE-02 / 交互权限规则）

```python
# workflow/permissions.py
Actor = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}
# seat ∈ product|technology|evidence|challenger|recorder|host|observer
# role ∈ participant|host|operator|observer

CAPABILITIES = {
  "submit_proposal":  {"seat": ["product","technology","evidence","challenger"], "self_only": True},
  "critique":         {"seat": ["product","technology","evidence","challenger"], "self_only": True},
  "resolve_fact":     {"role": ["participant","host"]},
  "resolve_tradeoff": {"role": ["host"]},
  "resolve_value":    {"role": ["host"]},
  "approve_hitl1":    {"role": ["host"]},
  "approve_hitl2":    {"role": ["host"]},
  "signoff_hitl3":    {"role": ["host"]},
  "return":           {"role": ["host"]},
  "pause":            {"role": ["host","operator"]},
  "resume":           {"role": ["host","operator"]},
  "retry":            {"role": ["host","operator"]},
  "advance":          {"role": ["host","operator"]},
  "read":             {"role": ["participant","host","operator","observer"]},
}

def allowed_commands(state, actor) -> list[str]
def can(actor, capability, state, target=None) -> bool
```

- **默认单人本地模式**：`DEFAULT_ACTOR = 主持人(host)`，HTTP 未带身份时用它，但**接口必须接受 `X-Actor` / `actor` 字段**，且越权要 403。
- 越权错误码：`forbidden`（403），与 `stale_version`(409)、`duplicate_command`(409) 区分开。
- 回放/历史模式：任何写操作一律拒绝（`replay_readonly`）。

---

## 5. 编排契约（ORCH）

### 状态与节点（保持基线含义，只增不改）
S0–S5 + DEV；N01–N15 + DEV-C/T/R/A。**新增的是能力，不是改语义。**

### 必须补齐的能力

| # | 能力 | 契约 |
| --- | --- | --- |
| O1 | 席位缺席 | provider 可返回 `{"absent": true, "reason": ...}`；该席位 attempt 记 `status="absent"`，事件 `agent.absent`；缺的是**必需席位**才算失败，必需席位集合在 `seats[].required` |
| O2 | 超时 | 区分 `timeout` / `connection` / `invalid_output` / `rate_limited`，事件 `agent.timeout` 或 `agent.failed` 带 `error_class` |
| O3 | 预算 | `state["budget"] = {"max_calls": N, "max_tokens": N, "used": {...}}`；超限不派发，节点转 `blocked`，事件 `budget.exceeded`，`allowed_actions` 只留 `return/pause/cancel` |
| O4 | 重试不重复计费 | 重试只重跑 `status in {failed, absent, timeout}` 的 attempt；已成功席位的产物复用并 `reused_from` 标记；usage 累加但 `usage.billed_calls` 只算真的新调用 |
| O5 | 提交标识 | DEV-C 产出 `commits: [{id, base, files, summary}]`；DEV-T/DEV-R 必须引用同一 `commit_id`，否则 G3'/交付门禁报"版本不一致" |
| O6 | 部分签收 | HITL-3 支持 `scope: "all" | "partial"` + `scope_items: [req_id]`；部分签收 → `status="partial"`，`allowed_actions` 含 `signoff_rest` |
| O7 | 分支重跑 | `branch(run_id, seq, reason)` → 新 run，`parent_run_id`、`fork_seq`、`fork_reason`；事件 `run.forked`；**不覆盖**父运行任何记录 |
| O8 | 暂停语义 | 暂停不杀在途调用；`status="paused"`，`in_flight` 保留真实状态；恢复回到 `_paused_status` |

### 关键不变量（TEST 会很凶地检查这些）
1. `proposal_release == False` 时，`state["proposals"] == []` 且事件里无正文。
2. 任何 `gate.passed == True` 必须 `blocking == []`。
3. `run.version` 单调 +1，事件 `seq` 与之相等。
4. 终态（completed/cancelled）后 `allowed_actions == []`。
5. 回放态 `allowed_actions == []` 且任何写命令 409/403。

---

## 6. 回放与证据契约（TRACE）

```python
# workflow/replay.py
def rebuild(store, run_id, seq) -> dict      # 只读重建，不调模型
def diff(store, run_id, a, b) -> dict        # {fields: [{path, before, after}], impact: [...]}
def branch(store, engine, run_id, seq, reason) -> dict
def evidence_index(store, run_id) -> dict    # 需求 → 观点 → 提案 → 提交 → 测试 → 评审 → 签收
```

- 回放**不产生新事件**、不重新请求模型、不重做人工决定。
- 缺口检测：`store.gaps(run_id)` 返回缺失 seq；有缺口时 `rebuild` 返回 `{"complete": false, "gaps": [...]}`。
- `diff` 必须覆盖：stage/node/status、gates、objections、stances、artifacts、confirmations。
- `evidence_index` 是交付追溯的唯一出口，UI"从交付反查需求"就用它。
- **`/history?seq=N` 走 `engine.get_run(at=N)`，不经过 `replay.rebuild`。** 两者语义已经一致（都是按事件序号取当时快照、`allowed_actions` 恒为空），历史读取保留现有实现；`rebuild` 只服务"缺口检测 + 完整重建证明"这条路径。这条是 LEAD 的裁决，不要改 `app.py`。

---

## 7. 交付物清单（`docs/`）

| 文件 | 负责人 | 内容 |
| --- | --- | --- |
| `docs/CONTRACT.md` | LEAD | 本文件 |
| `docs/design.md` | LEAD 维护 + 各模块补 | 现有设计文档，追加新模块 |
| `docs/state-event-dictionary.md` | DATA | 状态字典 + 事件字典（字段/类型/示例/版本） |
| `docs/gates.md` | RULE | G0–G5 判据表 + 理由码 + 规则版本变更记录 |
| `docs/permissions.md` | RULE | 身份/席位/能力矩阵 + 越权码 |
| `docs/testing.md` | TEST | 19 条场景 × 用例 × 现状矩阵 + 缺口归属 |
| `docs/demo.md` | TRACE | 四条演示轨迹（正常/门禁阻塞/人工裁决/断点恢复）操作步骤 |
| `docs/verification.md` | TRACE+TEST | 模拟数据与验证清单（作业三 §9） |
| `docs/screenshots/` | UI | 4 张前端效果图（对应图 8–11） |
| `docs/INTEGRATION-NOTES.md` | 所有人追加 | 跨模块请求与决定 |

---

## 8. 质量门（每个模块提交前）

```bash
python -m unittest discover -s tests        # 全绿，且新增用例覆盖自己的契约条款
python app.py --port 8788                    # 能起来，页面能新建运行并走完一遍
```

- **新增错误处理/重试/过滤，必须构造真实失败输入跑通**（本仓库 AGENTS.md 硬规矩 3）。
- 不允许 `except: pass`；不允许把未知值填成 0（`unknown ≠ 0`）。
- 中文注释/文档保持术语一致：提案 / 观点 / 立场 / 异议 / 门禁 / 签收 / 回放 / 分支重跑。

---

## 9. 演示与验收（四条轨迹）

1. **正常走通**：N01→N15→DEV-A，全程可回查，签收后才发布基线。
2. **门禁阻塞**：G1 因阻塞异议/同意率不足不通过，界面列出具体理由，不进 S2。
3. **人工裁决**：value 类异议 → HITL-2 → 裁决 → 重新取立场 → 收敛。
4. **断点恢复**：进程中断 → 重启 → running 收敛为 failed → retry 成功；重复命令不重复计费。

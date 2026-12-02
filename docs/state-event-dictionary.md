# 状态字典 + 事件字典（DATA-04 交付物，作业三 §9）

> 负责人：**DATA**。唯一真源仍是 `docs/CONTRACT.md` §2；本文把契约落地成"可对照代码"的字典。
> 代码实现：`workflow/events.py`（构造/校验/词表）、`workflow/store.py`（落库/检查点/缺口）、
> `workflow/blackboard.py`（对象字典）。**本文与代码不一致时以契约为准，并同步改两边。**
>
> 版本：`events-2026.12.02`（与 `docs/CONTRACT.md` §2 的 29 个 type 逐字一致）。

---

## 0. 一句话读法

一次运行 = 一条 `runs` 记录（当前快照）+ 一串 `events`（seq 从 1 到 N）+ 若干 `checkpoints`（全量）
+ `delta`（增量）。`version == seq` 始终成立；缺了就报 `gaps()`，**不许回填**。

---

## 1. 状态字典（`state` 全部键）

`state` 是"某个版本的全量快照"，由 `store.get(run_id)` 取得。下表列出作业三用到的全部键。
"谁写"按模块：**ORCH** = `workflow/engine.py`，**RULE** = 门禁/权限纯函数，**DATA** = 只在 `append` 里写
`version` / `updated_at`，**TRACE** = 只读。

| 键 | 类型 | 初值 | 谁写 | 谁读 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `id` | `str` | `uuid4().hex[:12]` | ORCH | 全部 | 运行主键；事件 `run_id` 取它 |
| `title` | `str` | 需求原文前 40 字 | ORCH | UI | 运行标题 |
| `idea` | `str` | 需求原文 | ORCH | ORCH | 原始议题，不可变 |
| `version` | `int` | `0` | DATA | 全部 | 每次 `append` +1，**恒等于最后一条事件的 `seq`** |
| `created_at` | `str` | `utcnow()` | ORCH | UI | 毫秒精度 + `+00:00` |
| `updated_at` | `str` | `None` | DATA | UI | 每次 `append` 刷新 |
| `stage` | `str` | `"S0"` | ORCH | 全部 | `S0`–`S5` + `DEV` |
| `node` | `str` | `"N01"` | ORCH | 全部 | `N01`–`N15` + `DEV-C/T/R/A` |
| `status` | `str` | `"ready"` | ORCH | 全部 | `ready` / `running` / `waiting_human` / `blocked` / `paused` / `failed` / `completed` / `cancelled` |
| `waiting` | `dict \| None` | `None` | ORCH | UI | 当前人工请求（`id` / `title` / `description` / `artifact_id` / `objection_id`） |
| `error` | `str \| None` | `None` | ORCH | UI | 失败原因（人话）；正常态为 `None` |
| `round` | `int` | `1` | ORCH | RULE | 讨论轮次，上限 `max_rounds` |
| `max_rounds` | `int` | `5` | ORCH | RULE | 轮次上限常量 |
| `support_threshold` | `float` | `0.8` | ORCH | RULE | G1 有效赞同比阈值 |
| `artifacts` | `list[dict]` | `[]` | ORCH | TRACE/UI | 黑板对象（见 §3）；**只追加**，不改旧条目 |
| `proposals` | `list[dict]` | `[]` | ORCH | RULE/UI | 四席提案；`proposal_release` 为 `False` 时**必须为空** |
| `claims` | `list[dict]` | `[]` | ORCH | RULE | 结构化观点池 `C-1..` |
| `stances` | `list[dict]` | `[]` | ORCH | RULE | 本轮各席位立场 `support/conditional/oppose` |
| `objections` | `list[dict]` | `[]` | ORCH | RULE | 异议 `O-1..`，含 `type`(fact/value/tradeoff)、`blocking`、`status` |
| `gates` | `list[dict]` | `[]` | ORCH/RULE | UI | 各门禁 `GateResult` 快照，旧版本保留不重算 |
| `attempts` | `list[dict]` | `[]` | ORCH | TRACE/UI | 每次席位调用 `T-1..`：`status` / `model` / `usage` / `error` |
| `decisions` | `list[dict]` | `[]` | ORCH | TRACE | 人工决议 `D-1..` |
| `candidates` | `list[dict]` | `[]` | ORCH | RULE | 候选方向（G2 要 ≥2 可比） |
| `proposal_release` | `bool` | `False` | ORCH | RULE/TEST | 提案是否已统一公开；`False` 时事件里不许有正文 |
| `seats` | `list[dict]` | 见契约 §5 | ORCH | RULE | 席位与 `required` 标记 |
| `budget` | `dict` | `{"max_calls","max_tokens","used"}` | ORCH | RULE | 契约 §5 O3；`used` 未发生时为 `None` 不是 0 |
| `open_items` | `list[dict]` | `[]` | ORCH | RULE | 显式登记的未决项（G4 要求"未知也要登记"） |
| `parent_run_id` | `str \| None` | `None` | ORCH | TRACE | 分支重跑时指向父运行 |
| `fork_seq` | `int \| None` | `None` | ORCH | TRACE | 从父运行的哪个 `seq` 分叉 |
| `fork_reason` | `str \| None` | `None` | ORCH | TRACE/UI | 分叉理由（人话） |
| `replay` | `bool` | `False` | ORCH | UI | 历史回放态；`True` 时 `allowed_actions == []` |

**派生键（`get_run()` 现算，不落库）**：`phases`、`events`、`allowed_actions`、`usage`、`node_label`、`work_plan`。
它们每次都从上面这些键推导出来，别指望在 `runs.snapshot` 里找到固定值。

**只在本进程内、不落库的临时键**：`_paused_status`、`_before_status`、`_revision_note`、
`_spec_feedback`、`_brief_feedback`。以 `_` 开头的键都不进事件、不进文档契约。

---

## 2. 事件字段表（契约 §2 的 16 个 + 1 个顶层脱敏标记）

| 字段 | 类型 | 可空 | 进 checksum | 取值规则 | 示例 |
| --- | --- | --- | --- | --- | --- |
| `seq` | `int` | 否 | ✅ | `state["version"] + 1`，从 1 起单调 +1，**不跳号** | `17` |
| `id` | `str` | 否 | ✅ | 恒为 `E-{seq}`，`validate()` 会查 | `"E-17"` |
| `run_id` | `str` | 否 | ✅ | `state["id"]` | `"a1b2c3d4e5f6"` |
| `type` | `str` | 否 | ✅ | 必须来自 §4 的封闭词表（29 个）；词表外 `build()` 直接抛 `EventValidationError` | `"gate.checked"` |
| `title` | `str` | 否 | ✅ | 中文短句，给人看；不含正文 | `"G1 未通过，可继续讨论"` |
| `timestamp` | `str` | 否 | ✅ | 事件生成时刻，`utcnow()`（毫秒 + `+00:00`） | `"2026-12-02T13:45:00.123+00:00"` |
| `received_at` | `str` | 否 | ❌ **故意排除** | 落库时刻；缺省等于 `timestamp`。排除是因为 IO 抖动会让每次读都校验失败 | `"2026-12-02T13:45:00.125+00:00"` |
| `stage` | `str` | 否 | ✅ | 当时 `state["stage"]` | `"S1"` |
| `node` | `str` | 否 | ✅ | 当时 `state["node"]` | `"N11"` |
| `parent_id` | `str \| None` | ✅ `null` | ✅ | `E-<seq>` 形式，只能指**更早**的事件；并行合流指向那次汇合事件的父 | `"E-14"` |
| `related_ids` | `list[str]` | 否（默认 `[]`） | ✅ | 涉及的产物/观点/异议/尝试 id，去重有序 | `["O-1", "A-5"]` |
| `object_id` | `str \| None` | ✅ `null` | ✅ | 本事件主要作用的对象主键；门禁用 `GATE-<gid>` | `"GATE-G1"` |
| `object_version` | `int \| None` | ✅ `null` | ✅ | 对象的版本号；**未知写 `null`，绝不写 0** | `16` |
| `input_snapshot_id` | `str \| None` | ✅ `null` | ✅ | 派发时固定下来的输入快照标识 `S-<version>` | `"S-16"` |
| `checksum` | `str` | 否 | — （自身） | `sha256:` + 64 hex；对"去掉 `checksum` 与 `received_at` 的整份事件"做 `json.dumps(sort_keys=True, ensure_ascii=False, separators=(",",":"))` 后取 sha256 | `"sha256:9f2c…"` |
| `cause` | `str \| None` | ✅ `null` | ✅ | 因果理由码：`rule:G1#blocking_objections`、`recovery`、`human:approve` | `"rule:G1#blocking_objections"` |
| `details` | `dict` | 否（默认 `{}`） | ✅ | 结构化细节；`content_visible=false` 时**只允许** `attempt_id/role/model/usage/status/tier/kind/task_ids` | `{}` |
| `content_visible` | `bool` | ✅ 可缺省 | ✅ | 脱敏标记，同时留在 `details` 与顶层；顶层那份供 TEST/UI 直接断言 | `false` |

**键序**：`build()` 输出的键序与契约 §2 示例一致（`checksum` 在 `input_snapshot_id` 之后、`cause` 之前）；
`content_visible` 存在时排在最后。

**`validate(event, prev_seq=None)` 会报的问题**：缺必需字段、`id != E-{seq}`、`seq != prev_seq+1`、
`type` 不在词表、`parent_id` 指向未来或自身、`related_ids` 不是 list、时间不是带时区 ISO、
`object_version` 是 0 或负数、`checksum` 缺失/长度不对/与内容不匹配、`content_visible=False`
却带 `proposal/proposals/summary/rationale/text` 键。返回问题列表，**不抛异常**。

---

## 3. 黑板对象字典（`state["artifacts"]`）

`Board(state)` 把这份列表整理成有主键、有关系的对象字典。主键规则与基线 `engine._artifact()` 一致：
`A-{len(artifacts) + 1}`，所以两边产出不打架。

| `kind` | 中文名 | 主要引用 | 由谁产出 |
| --- | --- | --- | --- |
| `brief` | 议题简报 | — | N01 |
| `brief_baseline` | 已冻结的议题简报 | `source_id → brief` | N03 |
| `proposals` | 四席独立提案 | `brief_id → brief_baseline` | N04 |
| `claim_pool` | 结构化观点池 | `items[].source_ids → P-n` | N05 |
| `review_round` | 一轮表态与分歧 | — | N06 |
| `challenge` | 独立质疑与反例 | `review`（内嵌） | N07 |
| `candidates` | 候选方向与取舍 | `candidates[].sources` | N10 |
| `plan` | 建设方案 | `candidates[]` | N12 |
| `evaluation` | 独立评价 | `plan_id → plan` | N13 |
| `specification` | 需求规格草案 | `plan_id → plan`、`requirements[].source_id → C-n / PLAN-1` | N14 |
| `baseline` | 已签收的需求基线 | `source_id → specification`、`confirmation` | N15 |
| `implementation` | 实现交接单 | `baseline_id → baseline` | DEV-C |
| `implementation_test` | 验收覆盖检查 | `implementation_id → implementation` | DEV-T |
| `implementation_review` | 交付评审 | `test_id → implementation_test`、`baseline_id` | DEV-R |
| `delivery_acceptance` | 交付确认 | `review_id → implementation_review` | DEV-A |
| `conditional_result` | 讨论上限与待决清单 | `gate`（内嵌） | N11（未通过且到轮次上限） |

**`Board` 的接口**（全部为纯函数，不改 state、不落库）：

| 方法 | 返回 | 用途 |
| --- | --- | --- |
| `get(object_id)` | `dict \| None` | 按主键取对象 |
| `latest(kind)` | `dict \| None` | 该类型最新一个 |
| `all(kind)` / `history(kind)` | `list[dict]` | 同类型全部 / 按 version 升序的修订历史 |
| `add(kind, content, node=, source_ids=, version=)` | `dict` | **构造**新对象（不写回）；`version` 缺省取 `state["version"]+1` |
| `references(object_id)` | `list[str]` | 直接引用了谁（顶层字段 + content 里的引用 + 清单条目里的 `source_ids`） |
| `chain(object_id)` | `list[dict]` | 沿 `source_id` 一路向上，悬空引用标 `missing: true` 收尾 |
| `reference_gaps()` | `list[dict]` | `[{"object_id","missing","kind","field"}]`；完整跑通必须为 `[]` |
| `requirements()` | `list[dict]` | 从 `baseline`（优先）或 `specification` 取需求，附 `source_known` |
| `delivery_trace()` | `dict` | 交付 → 评审 → 测试 → 实现 → 基线 → 规格 → 方案 的一条链 |
| `revisions(kind=None)` | `list[dict]` | 修订历史，按 `version` 与事件 seq 对齐 |
| `scope_of(actor)` | `dict` | `{"can_read","can_write","hidden"}`；权威判定仍在 `permissions.py` |

---

## 4. 事件字典（29 个 type，与契约 §2 逐字一致）

> 词的顺序与契约原文完全相同；`workflow/events.py` 的 `EVENT_TYPES` 与本文逐字对应，
> `python -c "from workflow.events import EVENT_TYPES; print(len(EVENT_TYPES))"` → `29`。
> "触发节点"写主要节点，`全部节点` 表示任何节点都可能发出。

| # | `type` | 含义 | 触发节点 | 必带 `details` 键 | `parent_id` 规则 | `related_ids` 规则 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `run.created` | 新建运行 | N01 | `to_node`、`status` | 无（首事件） | 空；分支运行由 run.forked 关联 |
| 2 | `run.paused` | 暂停派发 | — | `note` | 不指 | 空 |
| 3 | `run.resumed` | 恢复运行 | — | `status` | 指向对应的 run.paused | 空 |
| 4 | `run.cancelled` | 取消运行 | — | `note` | 不指 | 空 |
| 5 | `run.completed` | 运行完成 | DEV-A | `decision`、`request_id` | 指向最后一条 node.completed | 签收决议 id |
| 6 | `run.forked` | 分支重跑 | — | `parent_run_id`、`fork_seq`、`fork_reason` | 指向被分叉的 run.created | 父运行 id |
| 7 | `node.started` | 节点开始 | 全部节点 | （空） | 不指 | 空 |
| 8 | `node.completed` | 节点完成 | 全部节点 | `before`、`after` | 指向该节点 node.started | 涉及产物 id |
| 9 | `node.failed` | 节点失败 | 全部节点 | `reason` | 指向该节点 node.started | 失败 attempt id |
| 10 | `node.blocked` | 节点阻塞 | N08、N11、N13 | `objection_ids` | 指向 gate.checked | 阻塞异议 id |
| 11 | `gate.checked` | 门禁判定 | N11、N12、N13、N14、N15、N02 | `gate` | 指向上一个节点事件 | 门禁相关产物/异议 id；`object_id=GATE-<gid>` |
| 12 | `agent.started` | 派发席位 | N01、N04、N06、N12、N13、N14 | `attempt_id`、`role`、`tier`、`kind`、`task_ids` | 不指 | task_ids |
| 13 | `agent.completed` | 席位返回 | N01、N04、N06、N12、N13、N14 | `attempt_id`、`role`、`model`、`usage`、`content_visible` | 指向对应的 agent.started | attempt_id |
| 14 | `agent.failed` | 席位失败 | N01、N04、N06、N12、N13、N14 | `attempt_id`、`role`、`reason`、`usage`、`error_class` | 指向对应的 agent.started | attempt_id |
| 15 | `agent.absent` | 席位缺席 | N01、N04、N06、N12、N13、N14 | `attempt_id`、`role`、`reason`、`required` | 指向对应的 agent.started | attempt_id |
| 16 | `agent.timeout` | 席位超时 | N01、N04、N06、N12、N13、N14 | `attempt_id`、`role`、`error_class`、`usage` | 指向对应的 agent.started | attempt_id |
| 17 | `proposals.released` | 提案统一公开 | N04 | `seats` | 指向最后一条 agent.completed | 提案产物 id |
| 18 | `objection.raised` | 登记异议 | N06 | `objection_id`、`type`、`claim_id`、`blocking` | 指向对应 agent.completed | 观点与提案 id |
| 19 | `objection.resolved` | 异议已处理 | N08、N09 | `objection_id`、`decision_id` | 指向对应 human.approved / 处理事件 | 异议 id + 决议 id |
| 20 | `discussion.reopened` | 重开讨论 | N06 | `round`、`reason` | 指向 objection.resolved | 触发重开的异议 id |
| 21 | `human.requested` | 请求人工 | N02、N09、N15、DEV-A | `request_id`、`artifact_id` | 指向上一个节点事件 | 待确认产物 id |
| 22 | `human.approved` | 人工确认 | N02、N09、N15、DEV-A | `decision`、`request_id` | 指向对应 human.requested | 决议 id + 产物 id |
| 23 | `human.returned` | 人工退回 | N02、N09、N13、N15、DEV-A | `decision` | 指向对应 human.requested | 决议 id |
| 24 | `step.interrupted` | 断电中断 | 全部节点 | `reason` | 不指 | 中断 attempt id |
| 25 | `budget.exceeded` | 预算超限 | 全部节点 | `budget` | 不指 | 空 |
| 26 | `evidence.linked` | 证据关联 | DEV-C、DEV-T、DEV-R | `requirement_id`、`artifact_id` | 指向对应交付事件 | 需求 id + 产物 id |
| 27 | `delivery.committed` | 提交实现 | DEV-C | `commit_id`、`base`、`files` | 指向 G5 事件 | 基线 id |
| 28 | `delivery.tested` | 模拟测试 | DEV-T | `commit_id`、`checks` | 指向 delivery.committed | commit_id |
| 29 | `delivery.reviewed` | 模拟评审 | DEV-R | `commit_id`、`scope` | 指向 delivery.tested | commit_id + 测试 id |

**注意**：词表是**封闭**的。`workflow/engine.py` 若发出词表外的 type（例如 `node.rejected`），
`events.build()` 会抛 `EventValidationError`，事件写不进去。新增类型必须先改契约 §2 再改
`EVENT_TYPES` 与本文（已就此在 `docs/INTEGRATION-NOTES.md` 记 `[REQ-TO-LEAD]`）。

---

## 5. 版本与序号

```text
version == seq            每个 run 的 runs.version 恒等于它最后一条事件的 seq
seq = version + 1         唯一来源；validate() 用 prev_seq 再核一遍
检查点间隔 CHECKPOINT_EVERY = 20      seq=1 与 seq%20==0 写全量，其余写 delta
```

### 落库表

| 表 | 状态 | 说明 |
| --- | --- | --- |
| `runs` | **保持不变** | `id / version / updated_at / snapshot`；`snapshot` 始终是当前版全量 |
| `events` | **列不变，语义微调** | `run_id / seq / event / snapshot`；新写入的 `snapshot` 一律 `""`（空串） |
| `commands` | **保持不变** | `run_id / command_id / action`；去重的老入口，继续写 |
| `checkpoints` | 新增 | `run_id / seq / checksum / object_version / snapshot`；全量快照 |
| `delta` | 新增 | `run_id / seq / patch`；对上一版的最小差异 |
| `command_receipts` | 新增 | `run_id / command_id / action / seq / event_id / accepted_at`；完整回执 |

### `delta` 的形状（写死，TRACE 重放要按它来）

```json
{
  "base": 20,
  "set":   {"status": "blocked", "round": 2},
  "append": {"artifacts": [{"id": "A-9", "kind": "plan", "...": "..."}]},
  "remove": ["_paused_status"]
}
```

* `base`：上一版的 seq（重放起点，自检用）。
* `set`：整体变化（或首次出现的）键 → 新完整值。
* `append`：**纯追加**的列表只存新增切片（`artifacts`、`attempts`、`gates` 这类越滚越长的键），
  重放时直接 `extend`。上一版不是列表时不走这条，退化成 `set`。
* `remove`：上一版有、这一版删掉的键。

### 老库兼容读取顺序（`get(run_id, at=k)`）

1. `events` 里 `seq=k` 那行**不在** → 返回 `None`（版本缺失，不抛异常）。
2. `checkpoints` 里正好有 `seq=k` → 直接返回它的 `snapshot`。
3. 否则取"最近的 `checkpoints.seq < k`" + 把 `k-base` 条 `delta` 逐条重放；条数对不上就放弃。
4. 兜底读老 `events.snapshot`（非空才用）。

`get(run_id)`（`at=None`）**永远读 `runs.snapshot`**，不受检查点影响。

---

## 6. 三个 JSON 示例

### 6.1 `agent.completed`（脱敏，`content_visible: false`）

```json
{
  "seq": 12,
  "id": "E-12",
  "run_id": "a1b2c3d4e5f6",
  "type": "agent.completed",
  "title": "产品与用户已返回",
  "timestamp": "2026-12-02T13:44:58.201+00:00",
  "received_at": "2026-12-02T13:44:58.201+00:00",
  "stage": "S1",
  "node": "N04",
  "parent_id": "E-11",
  "related_ids": ["T-1"],
  "object_id": null,
  "object_version": null,
  "input_snapshot_id": null,
  "checksum": "sha256:3be1…",
  "cause": null,
  "details": {
    "attempt_id": "T-1",
    "role": "product",
    "model": "demo-balanced",
    "usage": {"input_tokens": null, "output_tokens": null, "total_tokens": null,
              "estimated_cost_usd": null, "source": "unknown", "billed": null},
    "content_visible": false
  },
  "content_visible": false
}
```

**要点**：`details` 里**没有** `summary` / `rationale` / `proposal` / `text`——这是 TEST 硬查项；
`usage` 里的未知量都是 `null`，不是 0。

### 6.2 `gate.checked`（带 `related_ids` 与 `cause`）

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
  "object_id": "GATE-G1",
  "object_version": 16,
  "input_snapshot_id": "S-16",
  "checksum": "sha256:9f2c…",
  "cause": "rule:G1#blocking_objections",
  "details": {
    "gate": {"id": "G1", "rule_version": "gates-2026.12.02", "passed": false, "verdict": "blocked",
             "checks": [{"id": "G1.support", "label": "有效赞同达到 80%", "passed": false,
                         "kind": "ratio", "evidence": "support=3/4=0.75 < 0.8"}],
             "blocking": ["G1.support"], "input_version": 16},
    "before": {"stage": "S1", "node": "N11", "status": "ready"},
    "after": {"stage": "S1", "node": "N11", "status": "blocked"}
  }
}
```

**要点**：`object_id=GATE-G1` 让 UI 能把"这道门"上的历次判定串起来；`cause` 说明**为什么**被挡。

### 6.3 `run.forked`（带 `parent_run_id`）

```json
{
  "seq": 1,
  "id": "E-1",
  "run_id": "9f8e7d6c5b4a",
  "type": "run.forked",
  "title": "从运行 a1b2c3d4e5f6 的第 17 步分叉",
  "timestamp": "2026-12-02T14:02:11.004+00:00",
  "received_at": "2026-12-02T14:02:11.004+00:00",
  "stage": "S0",
  "node": "N01",
  "parent_id": null,
  "related_ids": ["a1b2c3d4e5f6"],
  "object_id": null,
  "object_version": null,
  "input_snapshot_id": "S-17",
  "checksum": "sha256:71a0…",
  "cause": "fork:人工裁决后重跑 S1",
  "details": {
    "parent_run_id": "a1b2c3d4e5f6",
    "fork_seq": 17,
    "fork_reason": "价值分歧已由主持人在 N09 裁决，改从 N06 重新取立场"
  }
}
```

**要点**：分叉出来的新 run 是独立运行（自己的 `seq` 从 1 起），**不覆盖**父运行任何记录；
`parent_run_id` / `fork_seq` 同时写进 `details` 与 `state`（契约 §5 O7）。

---

## 7. 迁移说明（老库直接可用）

| 场景 | 行为 |
| --- | --- |
| 用新代码打开基线 `db` 文件 | `RunStore(path)` 只做 `CREATE TABLE IF NOT EXISTS`，老表一列不改；`list_runs()` / `get()` / `events()` / `receipt()` 全都能读 |
| 老 `events.snapshot` 有值 | 继续用，作为 `get(at=k)` 的最后一层兜底 |
| 新写入的 `events.snapshot` | 一律写 `""`（空串）。**空串 = "靠 checkpoints + delta 取"**，不是数据丢失 |
| 老库第一次被新代码写入 | 自动把"上一版"补写成基准检查点，delta 链才有起点；补不出就降级写全量检查点并 `LOGGER.warning` |
| 老事件没有 `checksum` | `verify()` 记为 `legacy` 跳过，不算不合格（老库必须能打开）；有 checksum 但对不上的才进 `bad` |
| `receipt()` 返回值 | 从 `str` 变成 `Receipt`（`dict` 子类）。`receipt == "advance"` 与 `receipt is not None` **都还成立**；ORCH 改成读 `r["action"]` 后可去掉这层兼容 —— 标记 `deprecated-after-ORCH` |
| 老 `commands` 表只有 `action` | `receipt()` 返回的 `seq` / `event_id` / `accepted_at` 是 `None`（未知），不是 0 |

**升级后建议动作**：`store.verify(run_id)` 看 `legacy` 计数；`store.gaps(run_id)` 确认没有历史缺口；
需要的话 `store.checkpoint(run_id)` 手动补一份当前版检查点。

---

## 8. 自检命令

```bash
PY="C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

# 词表数量（应为 29）
"$PY" -c "from workflow.events import EVENT_TYPES; print(len(EVENT_TYPES))"

# 构造 + 校验（应为 0 E-1 sha256:）
"$PY" -c "from workflow.events import build,validate; e=build(1,'r','run.created','t',stage='S0',node='N01'); print(len(validate(e)), e['id'], e['checksum'][:7])"

# 缺口（老库/不存在都返回 []）
"$PY" -c "from workflow.store import RunStore; s=RunStore('data/_chk.sqlite3'); print(s.gaps('nope'))"

# 完整自检（缺口/检查点/幂等/脱敏，32 项）
"$PY" tmp/data_selfcheck.py

# 全量测试
"$PY" scripts/run_tests.py
```

---

## 变更记录

| 日期 | 版本 | 变更 | 负责人 |
| --- | --- | --- | --- |
| 2026-12-02 | `events-2026.12.02` | 首次落地：16 字段事件、29 个封闭 type、`checksum`、检查点/增量分离、`gaps()`、`Receipt` 兼容层、黑板对象字典 | DATA |

# ORCH · 编排与派发 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §4 权限 / §5 编排 / §8 质量门）。
> 建议分支 `feat/orchestrator`。工作量参考：净新增 ≈ 780 行（engine.py 460 改 + 320 加；provider.py 60 改）。
> 你是**最危险的一路**：`engine.py` 是全系统唯一写状态的地方，改坏了六个模块一起红。

## 1. 你的身份与单一目标

你是 ORCH 模块的唯一负责人。一句话目标：**把"四席恒齐、门禁靠图章、重试全量重跑"的基线状态机，改造成"席位可缺席、门禁走 RULE 真算、重试只补失败、预算可拦截、暂停不杀在途"的状态机**。

交付 `workflow/engine.py`（状态机 + 派发 + 汇合 + 命令 + 预算）与 `workflow/provider.py`（模型适配 + 缺席/超时语义）。你不写门禁判据（调 RULE）、不写事件字段（调 DATA）、不写回放（交给 TRACE）、不碰 HTTP（LEAD 的 `app.py` 已经在等你的新签名）。

## 2. 你只能改这些文件

| 路径 | 说明 |
| --- | --- |
| `workflow/engine.py` | 状态机、派发、并行汇合、命令校验、暂停恢复重试、预算。 |
| `workflow/provider.py` | 模型适配（demo / deepseek），席位缺席与超时语义。 |

**不许动**：`workflow/rules.py`、`workflow/permissions.py`、`workflow/events.py`、`workflow/store.py`、`workflow/blackboard.py`、`workflow/replay.py`、`app.py`、`frontend/**`、`tests/**`、`config/**`、`docs/CONTRACT.md`。
**要动别人的文件**：`docs/INTEGRATION-NOTES.md` 追加 `[REQ-TO-RULE]` / `[REQ-TO-DATA]` / `[REQ-TO-TRACE]` / `[REQ-TO-LEAD]` / `[REQ-TO-TEST]`。
本模块**不写自己名下的 docs**（`docs/design.md` 由 LEAD 维护），你的设计说明写进 `docs/INTEGRATION-NOTES.md` 的 `## [ORCH] 设计说明` 段落，控制在 40 行内。

## 3. 开工前必读

`workflow/engine.py` 全文 765 行，按顺序看这 10 处（其余是产物清洗，读一遍即可）：

| 行 | 内容 | 你要做什么 |
| --- | --- | --- |
| `L92-98` | `WorkflowEngine.__init__` / `_recover_incomplete_steps` | 恢复要发 `step.interrupted` + `cause="recovery"`，`_paused_status` 保留 |
| `L169-186` | `_allowed(state)` | **整段委托给 `permissions.allowed_commands(state, actor)`**，不要留旧逻辑 |
| `L192-224` | `command(...)` | 加 `actor=None, scope=None, scope_items=None` 三个关键字；入口先 `permissions.require` |
| `L225-253` | `_apply(...)` | 加 `resume` 真恢复、`cancel` 终态、`scope` 部分签收 |
| `L283-333` | `_invoke(state, jobs)` | **核心返工点**：缺席、超时、错误分类、`reused_from` |
| `L347-366` | `_brief` | G0 换真算；写 `state["seats"]`、`state["budget"]`、`state["open_items"]` |
| `L400-418` | `_propose` | 恒发 4 席 → 必须有缺席路径；`proposal_release` 只在齐备时置 True |
| `L437-476` | `_critique` | 恒发 4 席 → 缺席席位不得进入 `stances`，且分母不缩小 |
| `L517-539` | `_check_consensus` | G1 换真算；缺席不计 support |
| `L740-765` | `_implementation/_testing/_review` | **`bool(item["acceptance"])` 恒真**、`_review` 恒通过，两个图章必修 |

关键常量在 `L12-37`（`PHASES/SEATS/EVALUATORS/NODE_LABELS/MAX_ROUNDS/SUPPORT_THRESHOLD/TERMINAL`）。**只增不改**。

再看：`workflow/provider.py` `L42-45 Provider` 协议、`L47-54 ProviderError`、`L130-215 DeepSeekProvider.generate`、`L298-308 DemoProvider.generate`。
再看：`docs/CONTRACT.md` §5 的 O1–O8 能力表与 5 条不变量（TEST 会硬查）。

## 4. 必做的功能清单

### F1 席位缺席（O1）

- `provider.generate()` 允许返回 `{"absent": true, "reason": "...", "model": "...", "usage": {...}}`。
- `_invoke` 里：`result.get("absent") is True` → attempt `status="absent"`、`error=reason`、发 `agent.absent` 事件（不是 `agent.failed`）。
- **必需席位判定**：`state["seats"]` 里 `required: true` 的 role 缺席才 `StepFailure`；`required: false` 缺席 → 继续，但 `state["absent_seats"]` 追加。
- `SEATS` 常量是四席元组，`state["seats"]` 由 `_brief` 写入：`[{"role":"product","label":"产品与用户","required":true}, ...]`（4 条，`required` 全 True，但字段必须存在，TEST 会改它来测可选席位）。
- 自测：`ScriptedProvider` 让 `evidence` 返回 `{"absent": True}`，四个必需席 → 节点 `failed` 且事件里有 `agent.absent`；把 `state["seats"]` 里 evidence 的 `required` 改 False → 节点能过。

### F2 超时与错误分类（O2）

```python
ERROR_CLASSES = ("timeout", "connection", "invalid_output", "rate_limited", "provider_error")
```

- `provider.py` 给 `ProviderError` 加 `error_class` 字段（默认 `"provider_error"`）。`_http_failure` 映射：`408/504→timeout`、`429→rate_limited`、`5xx→connection`、其它→`provider_error`；`URLError/TimeoutError→timeout`；JSON 解析失败→`invalid_output`。
- `_invoke` 里超时/连接失败发 `agent.timeout`（`error_class` 在 timeout/connection 时），其余发 `agent.failed`（带 `error_class`）。**事件 details 里只允许稳定分类名，不许带异常原文**（现状 `L314` 那句中文说明保留，但加 `error_class` 字段）。
- `DeepSeekProvider.generate` 的 `timeout=` 保持 45 秒默认，新增 `DEEPSEEK_TIMEOUT` 环境变量覆盖，合法范围 5–300，越界忽略并 `LOGGER.warning`。
- 自测：用 `unittest.mock.patch("workflow.provider._open_request", side_effect=TimeoutError)` 跑一个节点，断言 `agent.timeout` 事件的 `error_class == "timeout"`。

### F3 预算（O3）

```python
state["budget"] = {"max_calls": 40, "max_tokens": 200_000,
                   "used": {"calls": 0, "tokens": 0}, "exceeded": False}
```

- `_invoke` 派发前检查：`used.calls + len(jobs) > max_calls` 或 `used.tokens >= max_tokens` → **不派发**，`state["status"]="blocked"`，发 `budget.exceeded`（details：`{"limit":"calls","used":40,"max_calls":40}`），`allowed_actions` 只留 `return/pause/cancel`。
- 每次成功/失败尝试后累加 `used.calls`（真的发起过就算）与 `used.tokens`（`usage.total_tokens or 0`）。
- 预算数值来自环境变量 `WORKBENCH_MAX_CALLS` / `WORKBENCH_MAX_TOKENS`，非法值回落默认。`create_run` 时写进 state。
- 自测：把 `max_calls` 设成 1 后推进一个四席节点 → `blocked` + `budget.exceeded` + `allowed_actions == ["return","pause","cancel"]`。

### F4 重试不重复计费（O4）

- 现状 `L227-237`：`advance/retry` 一律 `_run_node` 全跑。改成：
  ```python
  def _retry(self, state):   # 只重跑 status in {"failed","absent","timeout"} 的 attempt
  ```
- 成功席位的产物复用：读回该 attempt 的 `output`（新增 attempt 字段 `output`，存 `result["data"]` 的深拷贝；**注意这是敏感数据，只存内存态，落库前由 DATA 的脱敏规则处理**）→ 标记 `reused_from = <旧 attempt id>`，不新起调用。
- `usage` 语义：`state["usage"]["calls"]` 累计所有 attempt；`billed_calls` 只算 `billed is True` 的**新**调用（复用不计）。`_total_usage`（`L156-167`）要加 `reused_calls` 字段。
- 事件：复用不重发 `agent.started`，只在产出的 attempt 里写 `reused_from`；节点级发 `node.started` 一次即可。
- 自测：第二席失败 → `retry` → 断言第一次成功的席位 attempt 数没增加、`billed_calls` 只 +失败那几次。

### F5 提交标识与交付一致性（O5）

- `DEV-C`（`_implementation`）产出 `state["commits"] = [{"id":"CMT-1","base":"BASE-0","files":["workflow/x.py"],"summary":"..."}]`，写进 `implementation` 工件。
  
  **注意**：本产品是模拟实现，`commits` 是模拟产物（`simulated: true` 已在工件里）。文件名可以来自需求标题，但**不要真的写文件**。
- `DEV-T` 的 `implementation_test` 工件必须带 `commit_id`；`DEV-R` 的 `implementation_review` 必须带**同一个** `commit_id`。
- 不一致 → 发 `delivery.reviewed`? 不：发 `node.blocked`（details `{"reason":"commit_mismatch","test_commit":"CMT-1","review_commit":"CMT-2"}`），`status="blocked"`，`allowed_actions=["retry","return","cancel"]`。
- 自测：手工把 review 的 `commit_id` 改掉再调用交付检查，必须 blocked。

### F6 部分签收（O6）

- `command(..., scope="all"|"partial", scope_items=[req_id])`。
- `partial` → `baseline["confirmation"]["scope"]="partial"`、`state["status"]="partial"`、`allowed_actions` 含 `signoff_rest`；`all` → 现状语义（`_move` 到 DEV-C）。
- `scope_items` 必须 ⊆ 当前需求条目 id 集合，否则 `WorkflowError(400, "invalid_scope")`；`partial` 且 `scope_items` 为空 → 400。
- `signoff_rest` 动作：把剩余需求补签，`status` 转 `completed` 语义的前置（或转 DEV-C，二选一，**写进 `[ORCH] 设计说明`**）。
- 自测：`{"action":"approve","scope":"partial","scope_items":["REQ-1"]}` → `status=="partial"`；再 `signoff_rest` → 进 DEV。

### F7 暂停/恢复语义（O8）与终态

- `pause`：`state["_paused_status"] = state["status"]`，不打断在途线程（`ThreadPoolExecutor` 已经在跑，别 `shutdown(cancel_futures)`），`in_flight` 保持真实值。
- `resume`：`state["status"] = state["_paused_status"]`，发 `run.resumed`，删掉 `_paused_status`。
- `cancel`：`status="cancelled"`，发 `run.cancelled`，`allowed_actions == []`。**在途线程的结果必须丢弃**（用一个 `self._cancelled = set()` 记录 run_id，`_invoke` 收结果时检查并跳过 append）。
- 不变量 4：`status in {"completed","cancelled"}` → `_allowed` 返回 `[]`（委托 permissions 后会天然满足，但要自测）。
- 自测：`pause` 后 `allowed_actions == ["resume","cancel"]`；`cancel` 后为 `[]`。

### F8 门禁与权限委托（必做，别忘）

- 6 处 `self._gate(...)` 换成：
  ```python
  result = rules.evaluate(gid, {"state": state, "rule_config": rules.rule_config(), "actor": actor})
  result.update(node=state["node"], round=state["round"])   # 仅展示字段
  state["gates"].append(result)
  ```
  调用点：`L362`(G0)、`L520`(G1)、`L553`(G2)、`L588`(G3)、`L644`(G4)、`L674`(G5)。
- `_gate` 静态方法保留成薄壳转发（防别人还在调），但**不许再生成 `[("x",True)]`**。
- `_allowed(state)` → `permissions.allowed_commands(state, actor)`；`command()` 里 `permissions.require(actor, cap, state, target)`，捕 `Forbidden` → `WorkflowError(..., 403, "forbidden")`。
- `_decision`（L650-654）的 `"actor": "本地主持人"` 换成 `actor["id"]`。**注意**：`app.py L23` 的 `DEFAULT_ACTOR` 现在是字符串 `"host"`，不是 CONTRACT §4 的 `u-host` —— 你先 `permissions.normalize(actor)` 再取 `["id"]`，两种都能正确落成同一个 id。
- `state["replay"] is True` → 任何写命令抛 `WorkflowError(403, "replay_readonly")`。
- **RULE 可能还没到位**：加 `try: from . import rules, permissions; except ImportError:` 降级到内置最小实现，并在 `state["degraded"] = ["rules"]` 标注。降级实现里 G1 至少保留真算（现在就是真的），G0/G2/G4/G5 返回 `verdict="not_applicable"` 而不是图章 True——**宁可显式"未接入"，也不要假通过**。

### F9 交付节点去图章

- `_testing`（`L747-754`）：`bool(item["acceptance"])` 恒真 → 改成逐需求真检查：`acceptance` 非空、且 `len(acceptance) >= 8` 字、且**该需求在实现任务里有对应条目**；`checks[]` 里 `passed` 可以是 False，`all_passed = all(...)`。`False` 时 `state["status"]="blocked"`，发 `delivery.tested` 事件带 `passed: false`。
- `_review`（`L756-765`）：恒通过 → 真检查三件：`test_id` 指向存在的工件、`commit_id` 与 test 相同、实现任务覆盖全部 `baseline.requirements`。任一不满足 → `blocked` + `delivery.reviewed` 带 `passed: false` 与理由。
- 事件：`delivery.committed`（DEV-C）、`delivery.tested`（DEV-T）、`delivery.reviewed`（DEV-R）必须用这三个 type（CONTRACT §2 词表里已有，但基线没用）。
- 自测：把某条需求的 `acceptance` 置成 `""` → `_testing` 必须 blocked。

### F10 分叉入口（配合 TRACE 的 O7）

```python
def fork(self, source_run_id, seq, reason, actor=None) -> dict   # 委托 self.store → replay.branch
```
- 你不实现 `replay.branch`（TRACE 的）；你只提供 `engine.command` 能接受的 `parent_run_id/fork_seq/fork_reason` 状态字段，以及 `create_run` 允许 `parent_run_id=None` 参数。
- `create_run(title, idea, parent_run_id=None, fork_seq=None, fork_reason=None)`；有父子关系时发 `run.forked`（不是 `run.created`）。

## 5. 禁止事项

1. **禁止 `("xxx", True)` 字面量门禁**，也禁止 `all(True for _ in ...)` 这类等价图章。`grep -nE '\(\s*"[^"]+"\s*,\s*True\s*\)' workflow/engine.py` 必须 0 命中。
2. **禁止让 `proposal_release=False` 时 `state["proposals"]` 非空**（不变量 1）。四席未齐时 `proposals` 必须是 `[]`，草案放在 `state["_proposal_drafts"]`（下划线前缀，`get_run` 会过滤掉）。
3. **禁止 `gate.passed == True` 且 `blocking != []`**（不变量 2）——因为 `passed` 由 RULE 算，你只许原样用，**不许覆写 `passed`**。
4. **禁止未知值填 0**：`usage` 拿不到就 `None`，`billed` 未知就 `None`，`score` 未知就 `None`。`_total_usage` 里 `or 0` 只能用于"已知为 0"的场景。
5. **禁止 `except: pass`**；禁止 `except Exception` 后不记录。`_recover_incomplete_steps` 的兜底必须落 `LOGGER`。
6. **禁止在 engine 里直接写 SQL / 直接 `json.dumps` 存库**（那是 DATA 的）。
7. **禁止跳过缺席判定直接把 `None` 当失败**（现状 `L331 if any(v is None)` 就是这个问题）。
8. **禁止把重试做成全量重跑**（O4 会罚）。
9. **禁止改 `PHASES`/`SEATS`/`NODE_LABELS`/`EVALUATORS`/`EVALUATION_DIMENSIONS` 的语义**，只能新增。
10. 禁止改 `WorkflowError` 的三参签名与既有 code 名（`not_found/invalid_command/stale_version/duplicate_command/transition_denied/note_required/blocking_objection`），它们已经在 `app.py` 与前端里被消费。

## 6. 你必须写的文档

本模块没有独立 docs 文件（CONTRACT §7 里 `docs/design.md` 归 LEAD）。你写：

**`docs/INTEGRATION-NOTES.md` 追加两段**：

1. `## [ORCH] 设计说明`（≤40 行）：状态机变更表（旧 `_allowed` 输出 → 新输出）、`seats/budget/open_items/commits/absent_seats` 五个新 state 键的写者与读者、`signoff_rest` 的去向选择与理由、降级模式（RULE 未就位时）的行为边界。
2. `## [ORCH] 事件 type 使用表`：`node.started/node.completed/node.failed/node.blocked/agent.started/agent.completed/agent.failed/agent.absent/agent.timeout/gate.checked/proposals.released/objection.*/human.*/run.*/budget.exceeded/delivery.*/step.interrupted` 每个 type 由哪个函数、在第几行区间发出，一行一个。

## 7. 自验收清单

```bash
PY=python   # 兜底：C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
BASE=http://127.0.0.1:8788
```

- [ ] `$PY -m unittest discover -s tests` 全绿（基线 9 条必须全过）
- [ ] `grep -nE '\(\s*"[^"]+"\s*,\s*True\s*\)' workflow/engine.py` → 无输出
- [ ] `grep -n 'if any(v is None' workflow/engine.py` → 无输出（旧的全量失败判定已删）
- [ ] `grep -n '"actor": "本地主持人"' workflow/engine.py` → 无输出
- [ ] 正常走通：`$PY app.py --port 8788`，页面新建运行 → advance/approve 到 `completed`，事件里能搜到 `delivery.committed / delivery.tested / delivery.reviewed`
- [ ] 缺席：`ScriptedProvider` 让 evidence 返回 `{"absent": True}` → `status=="failed"` 且 `events` 含 `agent.absent`；events 里**没有** `agent.completed` 的 evidence 条目
- [ ] 超时：`ProviderError(error_class="timeout")` → `agent.timeout` 事件 `error_class=="timeout"`
- [ ] 重试不重跑：四席中一席失败 → `retry` → 成功席位的 attempt 数量不变，`$PY -c "... print(run['usage']['billed_calls'])"` 只增失败次数
- [ ] 预算：`state["budget"]["max_calls"]=1` → 节点 `blocked`，`events` 含 `budget.exceeded`，`allowed_actions == ['return','pause','cancel']`
- [ ] 部分签收：`curl -s -X POST $BASE/api/runs/<id>/actions -H "Content-Type: application/json" -d '{"action":"approve","expected_version":N,"scope":"partial","scope_items":["REQ-1"]}'` → `status=="partial"` 且 `allowed_actions` 含 `signoff_rest`
- [ ] 暂停恢复：`pause` → `allowed_actions==['resume','cancel']`；`resume` → 回到 `_paused_status`
- [ ] 终态：`completed` 后 `allowed_actions == []`，任何 action 返回 409 `transition_denied`
- [ ] 越权：`-H "X-Actor: u-product"` 提交 `approve` → 403 `forbidden`
- [ ] 交付图章：把某需求 `acceptance` 改空 → `_testing` 后 `status=="blocked"`，`delivery.tested` 的 `passed is False`
- [ ] 幂等：同 `command_id` 连提两次 → 事件数不增，HTTP 200

## 8. 交接说明

### 你产出、别人消费

| 消费方 | 精确契约 |
| --- | --- |
| **LEAD（app.py）** | `engine.command(run_id, action=, expected_version=, note=, objection_id=, command_id=, actor=, scope=, scope_items=)`。`app.py L174-183` 已经在传这几个名字，**签名必须对得上**（它用 `_supported` 做了过滤，但你不要依赖它）。`engine.create_run(title=, idea=)`。`engine.get_run(run_id, at=None)` 返回的 dict 必须含 `allowed_actions/events/phases/usage/node_label/replay`。 |
| **TRACE** | `engine.store`（`RunStore` 实例，`replay.*` 的第一个参数）；`engine.fork(source_run_id, seq, reason)`；状态里的 `parent_run_id/fork_seq/fork_reason/replay` |
| **TRACE** | `engine.get_run(id, at=seq)` 会被 `/history` 用；`state["replay"]` 必须为 True 且 `allowed_actions==[]` |
| **RULE** | 你调 `rules.evaluate / rules.route / rules.can_close`，并把 `state["seats"]`、`state["budget"]`、`state["open_items"]`、`state["candidates"]`、`state["decisions"]`（含 `request_id/scope/scope_items/spec_version/decided_at`）填对 |
| **DATA** | 你调 `store.append(...)`，新增 6 个关键字：`parent_id, related_ids, object_id, object_version, input_snapshot_id, cause`；`store.receipt()` 变成 `Receipt`（dict 子类，`== "advance"` 仍成立） |
| **UI** | 通过 HTTP 拿到：`allowed_actions[]`（含新动作 `signoff_rest`）、`status`（含新值 `partial`）、`attempts[]`（`status` 含 `absent`，新增 `reused_from`）、`usage.billed_calls/reused_calls`、`gates[].checks[].evidence` |
| **TEST** | 你实现的每条 O1–O8 都要能在 `ScriptedProvider` 下复现；provider 需支持"脚本化返回序列"（见下） |

### 你消费别人的

| 提供方 | 你读什么 | 字段名精确要求 |
| --- | --- | --- |
| **RULE** | `rules.evaluate(gate_id, ctx) -> GateResult` | `ctx = {"state": state, "rule_config": rules.rule_config(), "actor": actor}`；结果读 `passed/verdict/checks[].{id,label,passed,kind,evidence}/blocking/next_actions/rule_version` |
| **RULE** | `permissions.allowed_commands(state, actor) -> list[str]`、`permissions.require(actor, capability, state, target)`、`permissions.Forbidden`、`permissions.DEFAULT_ACTOR`、常量 `FORBIDDEN/STALE_VERSION/DUPLICATE_COMMAND/REPLAY_READONLY/TRANSITION_DENIED` | `require` 抛出的异常有 `.code`、`.status` |
| **DATA** | `store.append(state, event_type, title, details=None, command_id=None, action=None, *, parent_id, related_ids, object_id, object_version, input_snapshot_id, cause)` | 返回 dict，读 `["seq"]`、`["id"]` |
| **DATA** | `store.receipt(run_id, command_id) -> Receipt`（`Receipt == "advance"` 为 True）、`store.gaps(run_id) -> list[int]` | —— |
| **DATA** | `store.get(run_id, at=)`、`store.events(run_id, after, through)`、`store.list_runs()` | 签名不变 |

**立刻写进 `docs/INTEGRATION-NOTES.md`**：

```markdown
## [REQ-TO-RULE] 我要调的东西
`rules.evaluate / rule_config / route / can_close`；
`permissions.allowed_commands(state, actor) / require(actor, cap, state, target) / describe_actors() / DEFAULT_ACTOR / Forbidden`。
请在 `allowed_commands` 里包含新动作 `signoff_rest`（capability 名 `signoff_hitl3`，仅 host），
并让 `status=="partial"` 时返回 `["signoff_rest","return"]`。

## [REQ-TO-DATA] append 与 receipt
见 DATA.md §8。我在并发汇合处会传 parent_id/related_ids；在 _gate 处传 object_id/object_version/cause。

## [REQ-TO-LEAD] 三个 HTTP 副作用
1. `POST /actions` 请把 `signoff_rest` 加入 action 长度限制（现在 40 够用，确认即可）。
2. `GET /api/info` 请加 `"budget": {"max_calls":..., "max_tokens":...}`，UI 要显示额度。
3. `AppError` 409 分支请区分 `transition_denied` 与 `stale_version`（现在都 409，前端已有的处理可复用）。

## [REQ-TO-TEST] 我需要 ScriptedProvider
请在 `tests/support/` 提供 `ScriptedProvider(script: dict[(role,kind) -> list])`，支持：
- 返回 `{"absent": True, "reason": "..."}` 
- 抛 `ProviderError(error_class="timeout")`
- 按调用次序 pop，用尽后返回最后一个
我要用它验证 O1/O2/O4；请在 `tests/support/__init__.py` 导出。
```

## 附：本模块可用的自测脚本骨架（放 `%TEMP%`，不要提交进 `tests/`）

```python
import tempfile, pathlib
from workflow.engine import WorkflowEngine
from workflow.store import RunStore

class Fake:
    mode = "fake"; model_tiers = {}
    def __init__(self, script): self.script = script; self.calls = []
    def generate(self, role, instruction, payload, tier):
        self.calls.append((role, payload["kind"]))
        seq = self.script.get((role, payload["kind"])) or self.script.get(("*", payload["kind"])) or []
        item = seq.pop(0) if seq else {"absent": True, "reason": "脚本用尽"}
        if isinstance(item, Exception): raise item
        return {"data": item, "model": "fake", "usage": {"total_tokens": 10, "billed": True}}

d = tempfile.mkdtemp()
e = WorkflowEngine(RunStore(pathlib.Path(d) / "t.sqlite3"), Fake({}))
r = e.create_run("t", "设计一个课程签到工具")
print(r["status"], r["allowed_actions"], r["seats"], r["budget"])
```

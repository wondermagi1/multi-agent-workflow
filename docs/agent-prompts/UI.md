# UI · 工作台前端 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §4 权限 / §6 回放 / §7 截图 / §9 四条轨迹）。
> 建议分支 `feat/workbench`。工作量参考：`app.js` 568 → ≈ 900 行；`style.css` 275 → ≈ 420 行；`index.html` 59 → ≈ 85 行。
> 你是唯一能"整体重写"自己文件的人，但**一个越界接口都不许调**。

## 1. 你的身份与单一目标

你是 UI 模块的唯一负责人。一句话目标：**让"门禁能解释、事件与界面一致、历史可只读回看"这三件事在界面上看得见**。

交付 `frontend/app.js`、`frontend/index.html`、`frontend/style.css` 三个文件 + `docs/screenshots/`。你不写后端、不改路由、不新增接口。**你只能调用 §3 列出的 12 个 HTTP 接口**，多一个都不行。

## 2. 你只能改这些文件

| 路径 | 说明 |
| --- | --- |
| `frontend/app.js` | 可以整体重写。 |
| `frontend/index.html` | 可以整体重写。 |
| `frontend/style.css` | 可以整体重写。 |
| `docs/screenshots/` | 4 张效果图（图 8–11）+ `MANIFEST.md`。 |

**不许动**：`app.py`、`workflow/**`、`tests/**`、`config/**`、`docs/CONTRACT.md`、`docs/design.md`、其他模块的 docs。
**要新接口 / 要新字段**：`docs/INTEGRATION-NOTES.md` 追加 `[REQ-TO-LEAD]`（接口，给路径+方法+返回 JSON）或 `[REQ-TO-ORCH]`（字段）。**不许自己改 app.py 硬塞路由**。

## 3. 唯一允许调用的接口（12 个，逐个背下来）

| # | 方法 | 路径 | 返回你需要的字段 |
| --- | --- | --- | --- |
| 1 | GET | `/api/info` | `provider`、`model_tiers`（`{tier: model}` 或 `[{tier,model}]` 两种都要兼容） |
| 2 | GET | `/api/actors` | `{"actors":[{"id","name","seat","role","capabilities":[]}], "default":"host"}`（`app.py` 现在给的是 `"host"`，CONTRACT §4 写 `u-host`，两种都要能吃）；**可能 501 或空数组**，必须降级不炸 |
| 3 | GET | `/api/runs` | `{"runs":[{id,title,idea,version,stage,node,status,created_at,updated_at}]}` |
| 4 | POST | `/api/runs` | body `{title, idea}` → 201 运行对象（同 #5） |
| 5 | GET | `/api/runs/{id}` | 完整状态：见下"状态字段清单" |
| 6 | POST | `/api/runs/{id}/actions` | body 见下 |
| 7 | GET | `/api/runs/{id}/events?after=N` | `{version, events[], gaps[]}` |
| 8 | GET | `/api/runs/{id}/gaps` | `{run_id, gaps:[]}` |
| 9 | GET | `/api/runs/{id}/history?seq=N` | 历史快照（`replay:true`、`allowed_actions:[]`） |
| 10 | GET | `/api/runs/{id}/workflow?seq=N` | `{format_version, run_id, run_version, title, tasks[], phases[]}`；`seq` 省略=当前；S0 未完成时 409 `plan_not_ready` |
| 11 | GET | `/api/runs/{id}/evidence` | TRACE 的 `evidence_index` 结果；**可能 501**，降级显示"尚未接入" |
| 12 | GET | `/api/runs/{id}/diff?a=&b=` ／ POST `/api/runs/{id}/branch` | diff：`{fields:[{path,before,after}], impact:[]}`；branch：body `{seq, reason}` → 新运行对象。**都可能 501** |

`POST /actions` 的 body（字段名逐字）：

```json
{ "action": "approve", "expected_version": 12, "note": "已确认范围",
  "objection_id": "O-2", "command_id": "c-8f3a…", "actor": "host",
  "scope": "partial", "scope_items": ["REQ-1","REQ-3"] }
```

`action` 取值只许用后端返回的 `allowed_actions[]` 里的字符串（**不要自己拼**）。已出现：`advance, approve, return, resolve_objection, pause, resume, retry, cancel`；**新增必须有** `signoff_rest`（部分签收后补签剩余范围）。未知动作要能优雅显示（`actionLabel() || action`）。

### 必须渲染的状态字段清单（`GET /api/runs/{id}`）

`id title idea version stage node node_label status waiting error round max_rounds support_threshold artifacts[] proposals[] claims[] stances[] objections[] gates[] attempts[] decisions[] candidates[] phases[] events[] allowed_actions[] usage{} replay work_plan[] seats[] budget{} absent_seats[] commits[] parent_run_id fork_seq fork_reason`

- `gates[].checks[]` 是 `{id, label, passed, kind, evidence}` —— **`evidence` 是必须显示的主内容**，不是 tooltip。
- `attempts[].status` 可能是 `absent`；新字段 `reused_from`。`usage` 含 `calls / billed_calls / reused_calls / total_tokens / estimated_cost_usd / partial`。
- 以上字段**全部可能缺失**（ORCH 还没落地时）。每个渲染函数入口 `array()` / `value ?? '—'` 兜底，**不许出现 `undefined`**。

## 4. 开工前必读

1. `frontend/app.js` 全文（568 行），记住现有 4 个视图与它们的函数：
   `runOverview`(L262) / `runDiscussion`(L298) / `runTrace`(L327) / `runDelivery`(L345)；
   以及 `render()`(L359)、`load()`(L373)、`applyAction()`(L477)、`replayTo()`(L520)、`api()`(L109)。
2. `frontend/index.html` 全文 59 行，现有 id：`#main #navigation #run-list #breadcrumb #top-create #sidebar-create #new-run #new-run-form #action-dialog #action-form #action-title #action-context #action-objection #action-objection-label #action-note #action-note-hint #action-submit #toast #provider-label`。可保留或改名，但 **`app.py` 静态白名单只放行 `/ /index.html /style.css /app.js /mark.svg`**，不许新增静态文件。
3. `frontend/style.css` 275 行，主题变量与断点位置（`@media`）沿用；别引入外部字体/图标（CSP `default-src 'self'` 会拦）。
4. `app.py` `L282-292 _send`：`Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'`。→ **禁止内联 `<script>`、`eval`、外链 CDN、`new Function`**；事件全部用 `addEventListener` 委托。
5. `docs/CONTRACT.md` §9 四条轨迹 —— 你的界面必须能演示这四条。

## 5. 必做的功能清单

### F1 五视图骨架（现状 4 视图 + 新增 1）

顶部导航固定 5 项，`location.hash` 同步（保留现有 `readView/switchView` 机制）：

| hash | 视图 | 解决哪条需求 |
| --- | --- | --- |
| `#workflow` | 工作流总览 | 阶段/节点/任务依赖/额度 |
| `#discussion` | 群体讨论 | 四席提案、观点来源、质询、分歧分流 |
| `#trace` | 运行记录 | 事件时间线、因果链、缺口、回放 |
| `#delivery` | 需求与交付 | 需求→提交→测试→评审→签收追溯 |
| `#history` | **新增**：分支与差异 | 分叉树、diff、只读横幅 |

- `#history`：左侧列 `parent_run_id` 关联的运行（父子都在 `GET /api/runs` 里），中间是 `diff?a=&b=` 的字段级差异表，右侧是 `branch` 表单（`seq` + `reason`，reason 必填）。自测：5 个 hash 都能渲染、console 0 报错。

### F2 门禁可解释（F 编号对应 CONTRACT §3 硬要求 2）

`gateList(gates)` 重写，每门一张 `<details open>`：

```
G1 · N11            [未通过]   rule gates-2026.12.02   @v16
├ G1.proposals  四份独立提案已汇合        ✓   proposals=4, release_seq=18
├ G1.support    有效赞同达到 80%          ✗   support=3/4=0.75 < 0.8
└ 阻塞：[G1.support]   建议：重新获取立场 / 补充证据
```

- **必须显示**：`check.evidence` 原文（等宽字体，可换行）、`blocking[]`、`next_actions[]`、`rule_version`、`input_version`。
- `kind` 用 badge 区分 `fact/ratio/count/reference/permission`；`verdict` 四色：`passed` 绿、`blocked` 红、`waiting` 黄、`not_applicable` 灰。
- 兼容老形状：没有 `checks[].evidence` 时退回只显示 `label + passed`（不许崩）。
- 自测：`#discussion` 里 G1 未通过时，页面上肉眼能看到 `support=3/4=0.75` 这串数字。

### F3 席位缺席与错误分类

- `discussionMap(run)` 的四席卡片，状态来自 `attempts` 最新一条 + `proposals`：`已公开 / 缺席 / 超时 / 失败 / 待派发`；缺席卡片要显示 `reason`（`attempt.error`）与"必需/可选"（`seats[].required`）。
- `#workflow` 的"执行尝试"列表：`status=absent` 显示 `缺席` 而不是 `失败`；有 `reused_from` 的显示 `复用 <id>`。
- `agent.timeout/agent.failed` 事件的 `error_class` 在事件详情里显示（`timeout/connection/invalid_output/rate_limited` → 中文标签）。
- 自测：构造一个 absent 的 run（TEST 的 ScriptedProvider），四席图里能看出"1 席缺席、分母仍是 4"。

### F4 分歧分流矩阵可视化

`#discussion` 的"异议与分流"面板，每条异议一行四列：`异议 id | 类型(fact/tradeoff/value) | 处理路径(补证/比较/人工裁决) | 谁能关闭`。

- 路径映射固定（与 RULE `route()` 一致）：`fact→补证后可自动复核`、`tradeoff→按规则比较并记录依据`、`value→必须人工裁决(HITL-2)`。
- `blocking && status==='open'` → 红色"阻塞"badge + 顶部横幅"当前有 N 项阻塞，G1 不会通过"。
- 只有 `allowed_actions` 含 `resolve_objection` 时才出"处理这条异议"按钮（现状 `resolvable()` 的 `fact/tradeoff` 白名单保留）。`value` 类型且无该动作（要走 HITL-2）→ 按钮替换成文字"需在 N09 由主持人裁决"。
- 自测：demo 引擎第一轮必有一个 value 类阻塞异议 → 横幅出现、按钮显示为文字而非按钮。

### F5 事件因果链与缺口（`#trace`）

- 列表项：`seq` 徽标 + `title` + `node` + `timestamp`；有 `parent_id` 显示 `← E-14`，点击跳父事件。
- 详情面板显示全字段：`seq id type title timestamp received_at stage node parent_id related_ids object_version input_snapshot_id cause checksum`（`checksum` 显示前 12 位）。
- **缺口**：`gaps[]` 非空时在缺号位置插一条红色占位行"事件 #7 缺失"，横幅写"记录不完整，回放可能不可用"。
- **增量拉取**：`GET /events?after=lastSeq` + "刷新事件"按钮 + 3 秒静默轮询（只在 `status==='running'` 时开，`visibilitychange` 隐藏时关）。
- `related_ids[]` 渲染成可点 chip，定位到对应工件/异议（`#delivery` 或 `#discussion`）。自测：手工 `DELETE` 一条事件后刷新，能看到红色缺失行。

### F6 只读回放与红线

- 进入回放：`GET /history?seq=N` → `state.replay={run,seq}`；顶部 `historic-banner` 显示 `只读回放 · 事件 #N · 快照 vM`。
- **回放态下必须消失**：所有操作按钮、新建/推进、"处理异议"。`actionButtons()` 已有 `state.replay` 早退，保留并检查所有新按钮。
- 回放态若硬点（键盘/脚本），`POST /actions` 返回 403 `replay_readonly`；前端要把这条码翻译成"历史记录只读"，而不是通用错误。
- `diff?a=&b=`：回放态提供"与当前对比"，展示 `fields[]` 的 `path/before/after` 三列表格，`impact[]` 单独列出。
- 自测：回放态页面无任何提交按钮；手动 fetch 直接 POST → 右上角出现"历史记录只读"。

### F7 部分签收（HITL-3）

- `N15` 的 `waiting_human` 时，签收对话框：单选 `全部范围` / `部分范围`；选"部分"时列出需求勾选（`artifacts` 里最新 `specification` 的 `requirements[]` 的 `id/title`）；`note` 必填（后端 `note_required`）；提交 `{action:"approve", expected_version, note, scope, scope_items, command_id}`。
- 签收后 `status==="partial"` 时显示"已部分签收 N/M 条，剩余 K 条待签"，并渲染 `signoff_rest` 按钮（在 `allowed_actions` 里才显示）。
- 自测：选部分 + 勾 1 条 → 状态变 `partial`，横幅数字正确；点补签 → 进 DEV。

### F8 需求→交付追溯（`#delivery`）

- 主视图是一棵树（不是平面列表）：
  ```
  REQ-1 交付确认范围      ← C-1 观点 ← P-1 提案（产品与用户）
    └ CMT-1 提交 → DEV-T 覆盖检查 ✓ → DEV-R 评审 ✓ → HITL-3 签收 D-3
  ```
- 数据来源优先 `GET /evidence`（TRACE 的 `evidence_index`）；**501 时降级**用 `artifacts` 里 `baseline/specification/implementation/implementation_test/implementation_review` 的 `source_id`/`baseline_id`/`commit_id` 自建树，并在顶部小字说实话"追溯由前端临时拼装，TRACE 接入后改用证据索引"。
- 每条需求显示 `acceptance` 与签收状态（已签/未签/部分）；`commits[]` 的 `commit_id` 不一致（O5）时该行标红"版本不一致"。
- 自测：完整跑通后，能从 REQ-1 点到 CMT-1 再点到 DEV-R。

### F9 额度与模型

- `usagePanel(run)`：`calls / billed_calls / reused_calls / total_tokens / estimated_cost_usd`；`partial === true` 时显示"部分用量未知"，**未知一律 `—`，不许显示 0**。
- `state.budget`：显示 `已用 calls / max_calls` 进度条，`exceeded` 时红色。
- `#workflow` 任务卡片显示 `tier` → 模型名（`/api/info` 的 `model_tiers`，两种形状都兼容）；`state.info` 未到时显示"连接中"，不显示"模拟模式"。

### F10 可访问性与移动端

- 全部按钮 `<button type="button">`；仅弹窗内提交按钮用 `type="submit"`。
- 焦点：(1) 视图切换后 `#main.focus()`；(2) 弹窗 `showModal()` 后焦点进第一个输入；(3) `aria-current` 只在一个导航项上。
- 三个断点：`≥1100px` 三栏、`768–1099px` 两栏、`<768px` 单栏；手机 390px 宽下**无横向滚动**（`document.documentElement.scrollWidth <= 390`）。
- `#trace` 事件列表 `j/k` 上下选、`Enter` 打开详情（可选，但不许与表单输入冲突）。

### F11 截图（`docs/screenshots/`）

必须产出 4 张，命名固定：

| 文件 | 对应 | 内容要求 |
| --- | --- | --- |
| `fig-08-overview.png` | 图 8 | `#workflow` 总览：阶段轨迹 + 任务依赖 + 额度 |
| `fig-09-discussion.png` | 图 9 | `#discussion`：四席提案 + G1 门禁 evidence + 分流矩阵 |
| `fig-10-trace.png` | 图 10 | `#trace`：事件时间线 + 因果链 + 事件详情字段 |
| `fig-11-delivery.png` | 图 11 | `#delivery`：REQ→CMT→测试→评审→签收 追溯树 |

- 桌面 1440×900，另加 `fig-09-discussion-mobile.png`（390×844）。
- **拿不到浏览器时不要伪造**：写 `docs/screenshots/MANIFEST.md`，逐张列 `URL + hash + 前置状态（推进到哪一步）+ 视口尺寸`，标 `[REQ-TO-LEAD] 需按本 MANIFEST 人工拍摄`。**禁止用占位图/纯色块冒充截图**。

## 6. 禁止事项

1. **禁止调用 §3 之外的任何接口**，尤其禁止 `fetch('data/*.json')`、禁止直连内部路径。
2. **禁止内联脚本 / `eval` / `new Function` / 外链 CDN / 外链字体**（CSP 会拦，零第三方依赖是硬约束）。
3. **禁止把 `undefined`/`null` 直接拼进 HTML**：一律 `escape(value ?? '—')`（现有实现已正确，保持）。
4. **禁止在回放态显示任何写操作按钮**，也禁止在 `allowed_actions` 之外自己造按钮。
5. **禁止把门禁 `passed` 用颜色以外的方式"美化"**：未通过必须能看到 `blocking[]` 里的原始 check id 文本。
6. **禁止未知值显示成 0**：`usage.total_tokens == null` 显示 `—`；`estimated_cost_usd == null` 显示 `—`。
7. **禁止轮询打爆**：除 `#trace` 的 3 秒静默刷新外，任何自动请求间隔不得 < 2000ms；页面隐藏时必须停。
8. **禁止改 `app.py` 的静态白名单，也禁止新增 `frontend/` 下的文件**（除三个主体文件 + 已存在的 `mark.svg`）。
9. **禁止写后端逻辑进前端**：门禁判定、权限判断、版本比对一律信后端；前端只做"显示 + 提交"。
10. **禁止用 `alert/confirm`**，用现有 `dialog` + `#toast`。

## 7. 自验收清单

```bash
PY=python   # 兜底：C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
BASE=http://127.0.0.1:8788
$PY app.py --port 8788
```

- [ ] 打开 `$BASE` → 页面无 console 报错（DevTools 0 error）
- [ ] 新建运行 → `#workflow` 显示阶段轨迹，`#discussion/#trace/#delivery/#history` 五个 hash 都能直达
- [ ] `curl -s $BASE/api/actors | head -c 120` 有返回；若 501，actors 选择器降级为"默认主持人"且不报错
- [ ] G1 未通过时，页面上能读到 `support=3/4=0.75`（页面文本能命中）
- [ ] 点"回放至此" → 顶部出现"只读回放"横幅，**页面上找不到任何提交按钮**（`document.querySelectorAll('[data-action]').length === 0`）
- [ ] 回放态下 `curl -X POST $BASE/api/runs/<id>/actions -d '{"action":"advance","expected_version":1}'` → 403 `replay_readonly`，页面提示"历史记录只读"
- [ ] `#history`：有 `diff` 时显示三列差异表；501 时显示"差异接口尚未接入"
- [ ] `#delivery`：完整跑通后能从 REQ-1 追到 DEV-R 与签收决定；`/evidence` 501 时出现"前端临时拼装"小字
- [ ] 手机视口 390×844：`document.documentElement.scrollWidth <= 390`，无横向滚动条
- [ ] `grep -nE "eval\(|new Function|https?://" frontend/app.js frontend/index.html` → 无外链资源（仅 `127.0.0.1`/`localhost` 说明文本）
- [ ] `grep -n "fetch(" frontend/app.js` → 每个 fetch 的第一参数都在 §3 的 12 条里（逐条核对）
- [ ] `docs/screenshots/` 有 4+1 张图（或 MANIFEST.md 齐全并带 `[REQ-TO-LEAD]`）
- [ ] 键盘：Tab 能走完侧栏 → 导航 → 主区；视图切换后焦点在 `#main`

## 8. 交接说明

### 你消费别人的（字段名必须精确）

| 提供方 | 字段 | 你要显示的语义 |
| --- | --- | --- |
| **LEAD** | `GET /api/info` → `{provider, model_tiers}` | `model_tiers` 两种形状都兼容：`{"economy":"demo-economy"}` 与 `[{"tier":"economy","model":"x"}]` |
| **LEAD** | `GET /api/actors` → `{actors[], default}` | 可能 501/空；选择后以 `actor` 字段或 `X-Actor` 头提交 |
| **LEAD** | 错误体 `{"error":{"code","message"}}` | 按 `code` 分支：`forbidden/replay_readonly/stale_version/duplicate_command/transition_denied/note_required/blocking_objection/invalid_scope/not_implemented` |
| **RULE** | `gates[].checks[].{id,label,passed,kind,evidence}`、`gate.blocking[]`、`next_actions[]`、`rule_version`、`input_version` | 门禁卡片（F2）；`allowed_actions` 里的 `signoff_rest` 驱动 F7 的补签按钮 |
| **ORCH** | `attempts[].status ∈ {running,completed,failed,absent,timeout}`、`attempts[].error`、`attempts[].reused_from` | 四席图与尝试列表（F3） |
| **ORCH** | `status ∈ {ready,running,waiting_human,blocked,paused,partial,completed,failed,cancelled}` | `statusLabels` 必须补齐 `partial`（"部分签收"）；未知状态原样显示 |
| **ORCH** | `seats[]`（`role/label/required`）、`absent_seats[]`、`budget{}`、`commits[]` | F3 / F9 / F8 |
| **ORCH** | `waiting{id,title,description,artifact_id,objection_id,expires_at}` | 待办框；`expires_at` 过期要标"已过期，需重新发起" |
| **DATA** | 事件字段 `parent_id/related_ids/cause/checksum/object_version/input_snapshot_id/received_at` | F5 因果链（缺失时降级只显示老字段） |
| **TRACE** | `GET /evidence` → `evidence_index`；`GET /diff` → `{fields,impact}`；`POST /branch` → 新运行 | F6 / F8；**全部可能 501**，必须有降级文案 |

### 你产出、别人消费

| 消费方 | 契约 |
| --- | --- |
| **TEST** | DOM 契约：`data-view`（5 个值）、`data-action`（动作名）、`data-event`（seq）、`data-run`（run id）、`data-filter`（`all/flow/agent/gate/human/implementation`）、`data-replay`（seq）、`data-objection`（异议 id）。**改属性名会炸 TEST 的端到端断言，必须先写 `[REQ-TO-TEST]`** |
| **LEAD** | 静态白名单不变：`/ /index.html /style.css /app.js /mark.svg`。你不得新增文件 |
| **docs/demo.md（TRACE）** | 四条轨迹会写"点哪个按钮"，文案必须对得上：`推进下一步 / 确认当前事项 / 退回修订 / 提交异议处置 / 暂停运行 / 继续运行 / 重新尝试 / 结束运行 / 补签剩余范围` |

**立刻写进 `docs/INTEGRATION-NOTES.md`**：

```markdown
## [UI] DOM 契约（TEST 与 demo.md 依赖，改必通知）
data-view: workflow|discussion|trace|delivery|history
data-action: <allowed_actions 里的原字符串，含 signoff_rest>
data-event=<seq>  data-replay=<seq>  data-run=<run_id>  data-objection=<O-n>
data-filter: all|flow|agent|gate|human|implementation
按钮文案：推进下一步 / 确认当前事项 / 退回修订 / 提交异议处置 / 暂停运行 / 继续运行 / 重新尝试 / 结束运行 / 补签剩余范围

## [REQ-TO-LEAD] 三个接口细节
1. `POST /actions` 请接受 `scope`（"all"|"partial"）与 `scope_items`（数组），已见 app.py L174-183 有传，确认放开校验。
2. `GET /api/info` 请加 `budget`（可选，前端已兜底）。
3. 501 时请保持 `{"error":{"code":"not_implemented","message":"…（TRACE 模块）"}}` 形状，前端据此显示"尚未接入"。

## [REQ-TO-TRACE] evidence_index 形状
请保证返回 `{"requirements":[{"id":"REQ-1","title":...,"acceptance":...,"signed":true,
 "claims":["C-1"],"proposals":["P-1"],"commit":"CMT-1","tests":["T-1"],"reviews":["R-1"],"signoff":"D-3"}]}`，
`GET /api/runs/{id}/evidence` 直接返回它。前端按这个形状画树。

## [REQ-TO-TEST] 端到端选择器
请用上面的 data-* 契约，不要用 CSS class 选择器（class 会随样式调整）。
```

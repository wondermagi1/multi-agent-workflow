# LEAD-BRIEF · 总集成者的一页纸

> 给 LEAD（唯一能改 `app.py`、`docs/CONTRACT.md`、`docs/design.md`、`scripts/`、基线三个测试文件的人）。
> 六份施工提示词在 `docs/agent-prompts/{RULE,DATA,ORCH,UI,TRACE,TEST}.md`，本文件只说**怎么串**。

## 1. 六路与依赖方向（一张图）

```
                 ┌──────────── RULE ────────────┐
                 │ rules.evaluate / permissions │
                 └──────────────┬───────────────┘
                                │ 调用（ORCH→RULE，单向）
  DATA ◄────── store.append ────┤
  (events/store/blackboard)     │
      ▲                         ▼
      │                    ORCH (engine/provider)  ──► 写状态、发事件、派发
      │                         │
      │                         │ engine.get_run(at=) / engine.fork()
      └──── store.events/gaps ──┴───► TRACE (replay)  ──► app.py 的 _require
                                              │
  TEST ──► 给上面五个提供 ScriptedProvider 与夹具（不依赖任何产品代码）
  UI   ──► 只调 app.py 的 12 个 HTTP 接口（不 import 任何 Python）
```

**硬方向（违反就返工）**：`ORCH → RULE`、`ORCH → DATA`、`TRACE → (DATA, ORCH)`、`app.py → 全部只读调用`。
反向依赖一律禁止：`store` 不许 import `engine`（循环）；`replay` 不许 import `provider`；`rules`/`permissions` 不许碰 sqlite。

## 2. 推荐顺序（6 个批次，别并行全开）

| 批次 | 谁先动 | 为什么 | 阻塞解除条件 |
| --- | --- | --- | --- |
| **0**（你，现在就做） | LEAD | 在 `create_run` 里补 `seats/budget/open_items` 三个空壳；把 `app.py` 的 `_require` 口径定下来（见 §4 第 1 条）；建 `docs/INTEGRATION-NOTES.md`（空文件 + 六个标题） | `python -m unittest discover -s tests` 仍 9 绿 |
| **1** | **RULE + DATA 同时** | 两者互不依赖，且是所有下游的地基。RULE 只要不 import store 就能先写完；DATA 只要不改 `append` 的前 4 个参数就能先落 | RULE：`evaluate` 六门返回非空 checks；DATA：`gaps()`/检查点可用、老库能读 |
| **2** | **TEST**（夹具部分） | `tests/support/` 不依赖产品代码，可先用 `DemoProvider` 跑通 `run_until`。**ORCH 需要它来验重试** | `from tests.support.scripted import ScriptedProvider` 可导入，`run_until` 在基线上能推到 completed |
| **3** | **ORCH** | 最重的一路，同时吃 RULE + DATA + TEST 夹具。关键路径 | 六门走 RULE、`_allowed` 委托 permissions、O1/O2/O4/O6 各有自测脚本通过 |
| **4** | **TRACE** | 只依赖 DATA 的读接口 + ORCH 的 `get_run`。O7 需要 ORCH 的 `create_run(parent_run_id=...)` | `/evidence`、`/diff`、`/branch` 从 501 变 200 |
| **5** | **UI** | 最后动，因为它要把新状态（`partial`、`absent`、`evidence`、缺口）都显示出来。**提前动会反复返工** | 五视图可渲染 + 回放态无按钮 + 交付树能追到底 |
| **6** | **TEST**（用例部分）+ 你 | 用例对着已落地的实现写，红绿才可信；你跑 `scripts/verify_demo.py` 四条轨迹收口 | 19 条矩阵无"未归属的红" |

**可以重叠的**：批次 1 的两路；批次 4 与 5 的后半段（UI 先用 501 降级文案做骨架，TRACE 落地后只换数据源）。

## 3. 最可能冲突的七处（按危险度排序）

| # | 冲突点 | 谁们 | 症状 | 你的裁决 |
| --- | --- | --- | --- | --- |
| 1 | **`store.receipt()` 返回值从 str 变 dict** | DATA ↔ ORCH | `engine.py` L206-210 的 `receipt == action` / `is not None` 语义悄悄变 | 已让 DATA 返回 `Receipt(dict)` 且 `__eq__` 兼容 str；验收时确认 engine 不改也绿 |
| 2 | **`app.py` 调 `branch(store, run_id, seq, reason=)`，CONTRACT §6 写 `branch(store, engine, run_id, seq, reason)`** | LEAD ↔ TRACE | `_require` 少传 engine，TRACE 拿不到 engine；或 TRACE 按 CONTRACT 写就 TypeError | **推荐**：签 `branch(store, run_id, seq, reason, engine=None)`，`_require` 不变，并在 CONTRACT §6 补一行"engine 可选"。**不要**两边都改 |
| 3 | **`engine` 上出现与 replay 同名的方法** | ORCH ↔ TRACE | `_require` 先试 `getattr(engine, name)`，replay 永远不被调用，`/evidence` 静默返回错东西 | 硬规则：`engine` 不许有 `rebuild/diff/branch/evidence_index` 四个名字；有就改名 `_replay_*` |
| 4 | **`_gate` 从 `[(label,bool)]` 变 GateResult** | ORCH ↔ RULE ↔ UI ↔ 基线测试 | `tests/test_engine.py` L35 的 `gate["passed"]` 还在，但 `checks[].label` 结构变了；前端 `gateList` 读 `check.label/check.passed` | GateResult **必须**保留 `checks[].label` 与 `checks[].passed`（RULE.md 已写），`passed` 仍是顶层 bool。这样老 UI 与老测试都不炸 |
| 5 | **`state["proposals"]` 在未公开时必须为 `[]`** | ORCH ↔ DATA ↔ 基线测试 | 若 ORCH 为"重试复用"把草案塞进 `proposals`，`tests/test_engine.py` L45 立刻红 | 草案只能放 `state["_proposal_drafts"]`（下划线前缀，`get_run` 会过滤）。写进 CONTRACT §5 不变量 1 的注解 |
| 6 | **`append` 签名被"改进"** | DATA ↔ ORCH | engine 有 6 处位置参数调用；DATA 若把 `details` 挪成关键字就全炸 | DATA.md §F6 已锁死"前 4 个位置参数不许动"。验收：`grep -n "store.append(" workflow/engine.py` 逐处核对 |
| 7 | **UI 的 `data-*` 属性名** | UI ↔ TEST | TEST 若用 CSS class 写端到端就会随样式崩 | 强制 `data-view/data-action/data-event/data-run/data-replay/data-objection/data-filter`；UI.md 与 TEST.md 写死同一份清单 |

**还有一处是你自己的**：`/history` 现在走 `engine.get_run(at=)` 而不是 `replay.rebuild`。二选一，**选前者**（改动小、语义已对），在 CONTRACT §6 补一句"`/history` 由 `engine.get_run(at=)` 提供，`replay.rebuild` 是它的等价纯函数版"。别让 TRACE 为了统一出口去改 app.py。

## 4. 你要亲手做的六件事

1. **定 `_require` 口径**（今天）：确认 `func(store, run_id, *args, **kwargs)`；给 `branch` 开 `engine=None`；`/history` 保持走 `engine.get_run(at=)`。在 `docs/CONTRACT.md` §6 加三行注。
2. **补 `create_run` 的三个空壳键**：`seats`（4 条 `{role,label,required}`）、`budget`（`{max_calls,max_tokens,used:{calls,tokens},exceeded:false}`）、`open_items: []`。**这是批次 0，不做的话 RULE 的 G0/G1 全部 `not_applicable`**。
3. **建 `docs/INTEGRATION-NOTES.md`**：六个 `## [模块] 设计说明` 空段 + 六个 `## [REQ-TO-X]` 占位，避免六个人各建一份。
4. **`/api/info` 加 `budget`**（可选键，UI 已兜底）；`/api/actors` 保持现在形状。
5. **收口**：`python scripts/verify_demo.py` 四条轨迹 + `python -m unittest discover -s tests` + `python scripts/run_tests.py` 三分组。
6. **CONTRACT 只做加法**：口径变更（上面第 1、3、5 条与 §4.2）写进对应小节末尾，标 `<!-- 2026-12-xx LEAD 裁定 -->`，别改原文。

## 5. 集成检查清单（按顺序跑，全绿才算集成完成）

```bash
PY="C:/Users/Administrator/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python/python.exe"
cd se-obs-hw3
```

**A. 静态（不用起服务）**

- [ ] `$PY -m unittest discover -s tests` → 9 条基线全绿（**任何时刻都必须绿，红了先回滚再查**）
- [ ] `$PY -c "import workflow.rules, workflow.permissions, workflow.events, workflow.blackboard, workflow.replay; print('ok')"` → ok
- [ ] `grep -rnE '\(\s*"[^"]+"\s*,\s*True\s*\)' workflow/` → **0 命中**（图章清零）
- [ ] `grep -rn "except:" workflow/ app.py` → 0 命中
- [ ] `grep -rn "import.*engine" workflow/store.py workflow/events.py workflow/rules.py workflow/permissions.py workflow/replay.py` → 0 命中（无反向依赖）
- [ ] `grep -n "def rebuild\|def diff\|def branch\|def evidence_index" workflow/engine.py` → 0 命中（不与 replay 撞名）
- [ ] `grep -rn '"actor": "本地主持人"' workflow/` → 0 命中（身份模型落地）

**B. 契约字段（起服务后逐条 curl）**

```bash
$PY app.py --port 8788
B=http://127.0.0.1:8788
ID=$(curl -s -X POST $B/api/runs -H "Content-Type: application/json" \
  -d '{"title":"集成","idea":"设计一个课程签到工具"}' | $PY -c "import sys,json;print(json.load(sys.stdin)['id'])")
```

- [ ] `curl -s $B/api/runs/$ID | $PY -c "import sys,json;d=json.load(sys.stdin);print(sorted(k for k in ('seats','budget','allowed_actions','events','phases','usage','gates','attempts') if k not in d))"` → `[]`
- [ ] `curl -s $B/api/runs/$ID/gaps` → `{"run_id":"...","gaps":[]}`（不是 501）
- [ ] 推进到 N11 后，断言每个 `gates[].checks[]` 都有非空 `evidence`
- [ ] `curl -s "$B/api/runs/$ID/events?after=0"` → 每条事件含 `parent_id/related_ids/checksum/cause/object_version`（可为 `null`，但键必须在）
- [ ] `curl -s "$B/api/runs/$ID/history?seq=3"` → `replay:true`、`allowed_actions:[]`
- [ ] `curl -s $B/api/runs/$ID/evidence` → 200（TRACE 落地后）；落地前 501 也算合格中间态
- [ ] `curl -s -X POST $B/api/runs/$ID/branch -H "Content-Type: application/json" -d '{"seq":3,"reason":"重评估"}'` → 201 且 `parent_run_id` 等于 `$ID`
- [ ] 越权：`-H "X-Actor: u-product"` 提交 `approve` → 403 `forbidden`
- [ ] 回放写：`POST /actions` 到历史运行 → 403 `replay_readonly`
- [ ] 幂等：同 `command_id` 连提两次 → 事件数不增、两次都 200

**C. 四条轨迹（验收裁决点）**

- [ ] `$PY scripts/verify_demo.py` → 四条全过（`normal / blocked / manual / recovery`）
- [ ] 正常：`completed`，六门 `passed`，且**每门都有 evidence**
- [ ] 阻塞：G1 的 `blocking` 含 `G1.support`，页面能读到 `support=3/4`
- [ ] 裁决：value 异议 → HITL-2 → 填理由 → 重新取立场 → G1 通过
- [ ] 恢复：断点后 `retry` 成功且 `billed_calls` 只增失败次数

## 6. "完成"的定义

1. §5 的 A/B/C 全部勾上；`docs/testing.md` 里没有"未归属的红"。
2. 六份 `agent-prompts/*.md` 的 §7 自验收清单，各模块自己勾完并回帖到本文件附录。
3. `docs/` 交付物齐全（CONTRACT §7 十项），`docs/screenshots/` 有 4+1 张图或完整 MANIFEST。
4. 新的错误处理路径**都跑过一次真实失败输入**（本仓库 AGENTS.md 硬规矩 3）：缺席 / 超时 / 预算 / 缺口 / 越权，五个各一次。

## 7. 一句话分工备忘

- **RULE** 只算不写；**DATA** 只存不算；**ORCH** 只调度不判定；**TRACE** 只读不写；**UI** 只显示不信；**TEST** 只测不改。
- 谁越界，就把他重定向到 `docs/INTEGRATION-NOTES.md` 的 `[REQ-TO-X]`，别当场改别人的文件。

## 8. 预估工作量（用于排期，不是验收）

| 模块 | 净新增/改写 | 关键路径 | 风险 |
| --- | --- | --- | --- |
| RULE | ≈ 520 行 | 是（批次 1） | 中：判据要真算，29 项 check 很容易写成新的图章 |
| DATA | ≈ 600 行 | 是（批次 1） | **高**：改 store 同时影响 ORCH/TRACE/TEST 三路 |
| ORCH | ≈ 780 行 | 是（批次 3，最长） | **最高**：`_invoke` 是全场唯一并发写状态的地方 |
| TRACE | ≈ 560 行 | 次（批次 4） | 中：签名与 `_require` 的冲突要先裁决 |
| UI | ≈ 900 行前端 | 后（批次 5） | 中：接口降级路径多，容易造出不存在的字段 |
| TEST | ≈ 720 行 | 穿插（批次 2 + 6） | 低但量大：19 条矩阵要逐条落到用例 |

**总计 ≈ 4000 行净新增**（含前端重写），比基线 2070 行翻一倍。排期上 ORCH 单独占最宽的一段，别让它和其他模块抢同一个下午。

# TRACE · 回放、差异与证据 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §5 O7 / §6 回放契约 / §7 docs / §9 四条轨迹）。
> 建议分支 `feat/evidence-replay`。工作量参考：净新增 ≈ 560 行（replay.py 430 + 两篇文档 130 行文本）。
> 你的模块**被 `app.py` 预先接好了** —— `_require()` 已经会 `getattr(replay, name)`，函数名写错就是 501。

## 1. 你的身份与单一目标

你是 TRACE 模块的唯一负责人。一句话目标：**让"回到任意历史时点"与"从交付反查需求"这两件事真的成立，并让分叉重跑不覆盖父运行**。

交付 `workflow/replay.py`，函数签名由 CONTRACT §6 冻结：`rebuild / diff / branch / evidence_index`，外加 `ReplayUnavailable`。你不写事件、不写状态机、不碰前端。

## 2. 你只能改这些文件

| 路径 | 说明 |
| --- | --- |
| `workflow/replay.py` | 历史重建、版本差异、分支重跑、证据索引。 |
| `docs/demo.md` | 四条演示轨迹的操作步骤（§7）。 |
| `docs/verification.md` | 模拟数据与验证清单（与 TEST 共同署名：你写 §1–§3，TEST 追加 §4）。 |

**不许动**：`workflow/engine.py`、`workflow/provider.py`、`workflow/store.py`、`workflow/events.py`、`workflow/blackboard.py`、`workflow/rules.py`、`workflow/permissions.py`、`app.py`、`frontend/**`、`tests/**`、`docs/CONTRACT.md`。
**要动别人的文件**：`docs/INTEGRATION-NOTES.md` 追加 `[REQ-TO-ORCH]` / `[REQ-TO-DATA]` / `[REQ-TO-LEAD]` / `[REQ-TO-UI]` / `[REQ-TO-TEST]`。

## 3. 开工前必读（含一个必须先发现的缺陷）

1. `docs/CONTRACT.md` §6（四个函数签名、缺口规则、diff 覆盖面、evidence_index 定位）。
2. `app.py` `L191-214 _require(name, run_id, *args, **kwargs)` —— 这是你的**唯一调用入口**。逐字读它做了什么：

   ```
   for owner in (engine, store):
       func = getattr(owner, name, None)            # 先试 engine，再试 store
       if callable(func): return func(run_id, *args, **kwargs)
   from workflow.replay import ReplayUnavailable
   func = getattr(replay, name, None)               # 再试 replay 模块
   return func(store, run_id, *args, **kwargs)      # 注意：这里只传 (store, run_id, ...)
   ```

   **已知缺陷（你必读、必须在 `[REQ-TO-LEAD]` 里报）**：

   - CONTRACT §6 写的是 `branch(store, engine, run_id, seq, reason)`，但 `app.py` 调用的是 `branch(store, run_id, seq, reason=...)` —— **少了 engine**。你的 `branch` 必须写成 `def branch(store, run_id, seq, reason, engine=None)`，靠 `store` 自己造新运行（见 F4 的绕法），并把签名冲突写进 `[REQ-TO-LEAD]`。
   - `engine` 上若有同名方法（`diff` / `branch` / `evidence_index` / `rebuild`），`_require` 会**优先**用 engine 的，你的 replay 函数根本不被调用。落地前先 `grep -n "def diff\|def branch\|def evidence_index\|def rebuild" workflow/engine.py` 确认没有；若 ORCH 后来加了，写 `[REQ-TO-ORCH]` 要求改名或委托。
   - `/history` 现在走的是 `engine.get_run(at=)`（`L129-130`），**不是**你的 `rebuild`。CONTRACT 要求 `rebuild` 统一出口，这属于 LEAD 的口径决定 —— 写 `[REQ-TO-LEAD]`，不要自己改 app.py。
3. `workflow/store.py` `L63-79`：`get(at=)` 与 `events(through=)` 的语义（`L75-78` 的 `through` 被传了两次参数，读一遍确认行为）。
4. `workflow/engine.py` `L134-154 get_run(run_id, at=None)`：`state["replay"] = at is not None`、`allowed_actions = []`、`state["events"] = store.events(run_id, through=version)`。你重建时**必须复刻这条语义**，别另发明一套。
5. `workflow/engine.py` `L100-108`（断点恢复）、`L713-714`（重开讨论）、`L716-739`（退回重跑）：`docs/demo.md` 第 4 条轨迹要用到真实行为。
6. `workflow/store.py` `L39-45` 的 `commands` 表 —— 命令去重的证据面。
7. `app.py` `L153-167` 已接好 `/gaps /evidence /diff /branch`；`L145-152` 的 `/events` 已返回 `gaps`。

## 4. 必做的功能清单

### F1 历史重建 `rebuild`

```python
class ReplayUnavailable(Exception):     # app.py 会 import 它并映射成 409 replay_unavailable
    ...

def rebuild(store, run_id, seq) -> dict
```

返回（字段名照抄，UI 与 TEST 都按这个读）：

```json
{"run_id":"a1b2c3d4e5f6","seq":17,"complete":true,"gaps":[],
 "version":17,"replay":true,"allowed_actions":[],
 "state":{ },
 "at_event":{"seq":17,"id":"E-17","type":"gate.checked","timestamp":"..."},
 "readonly":true,
 "source":{"checkpoint":"S-1","replayed_events":16}}
```

- 重建算法：`store.checkpoints_after(run_id, seq)` 拿最近 ≤ seq 的检查点（DATA 未就绪时退 `store.get(run_id, at=seq)`），再按 `store.events(run_id, after=cp_seq, through=seq)` 逐个应用 delta。
- **必须有缺口检查**：`store.gaps(run_id)` 里有 < seq 的缺号 → `{"complete": false, "gaps": [...], "state": <尽力重建的部分>}`，**不抛异常**。`seq` 本身缺失 → `gaps` 含它，`state` 取最近可用。
- `replay: true` 与 `allowed_actions: []` 是硬约束（CONTRACT §5 不变量 5）。
- **`rebuild` 是纯读**：不调 provider、不调 `store.append`、不改任何行。`grep -n "append\|INSERT\|UPDATE" workflow/replay.py` 只允许 `branch` 里对新 run_id 的写入。
- 自测：`$PY -c "from workflow.replay import rebuild; from workflow.store import RunStore; s=RunStore('data/x.sqlite3'); r=rebuild(s,'<id>',5); print(r['complete'], r['allowed_actions'], r['state']['version'])"` → `True [] 5`。

### F2 版本差异 `diff`

```python
def diff(store, run_id, a, b) -> dict
```

- 返回 `{"run_id","a","b","fields":[{"path","before","after","kind"}],"impact":[{"kind","label","refs":[...]}]}`。
- `path` 用点号路径，**必须覆盖 CONTRACT §6 的六类**：
  `stage/node/status`、`gates`（`gates[i].id` + `gates[i].passed`）、`objections`（`objections[i].status/type/blocking`）、`stances`（`stances[i].role/stance`）、`artifacts`（新增/消失的 `artifacts[i].kind` + `version`）、`confirmations`（`decisions[i].action/scope`）。
- `kind ∈ {"changed","added","removed"}`。
- `impact` 是人话，例如 `{"kind":"gate","label":"G1 由未通过变为通过","refs":["G1"]}`、`{"kind":"baseline","label":"需求基线被签收","refs":["A-9","D-3"]}`。至少实现 5 条 impact 规则，写进 `docs/demo.md`。
- 边界：`a`/`b` 任一不存在 → 抛 `ReplayUnavailable("事件 #N 不存在")`；`a == b` → `fields: []`、`impact: []`（不抛）。
- 自测：对断点前后两个 seq 做 diff，`fields` 里能出现 `path == "status"`。

### F3 证据索引 `evidence_index`

```python
def evidence_index(store, run_id) -> dict
```

返回形状（**UI.md 已按这个写死，别改键名**）：

```json
{"run_id":"...","generated_at":"...",
 "requirements":[
   {"id":"REQ-1","title":"交付确认范围","acceptance":"每项已确认目标都有对应成果",
    "source_id":"C-1","claims":["C-1"],"proposals":["P-1"],"candidates":["C-1"],
    "commit":"CMT-1","tests":["T-1"],"reviews":["R-1"],"signoff":"D-3",
    "signed":true,"scope":"all","unresolved":[]}],
 "orphans":[{"kind":"claim","id":"C-9","reason":"没有需求引用它"}],
 "broken":[{"object_id":"REQ-2","missing":"C-9"}]}
```

- 链条：`requirements[]` → `source_id`（claim 或 plan）→ claim 的 `source_ids`（提案）→ `implementation.tasks[].requirement_id` → `implementation_test.checks[]` → `implementation_review` → `baseline.confirmation`。
- **必须能处理半成品**：只跑到 S1 的运行返回 `requirements: []`、`orphans` 列已产生的 claim；任一环缺失进 `broken` 而**不是抛异常**（`signed: false` 也要能返回）。
- 不依赖 `blackboard.chain()`（避免耦合时序），自己走 `artifacts` 的 `source_id/source_ids/plan_id/baseline_id/commit_id`；字段名以 DATA 的 `blackboard.py` 为准，不一致写 `[REQ-TO-DATA]`。
- 自测：完整跑通的 run 上 `broken == []`、`len(requirements) >= 1`、每条都有 `commit` 与 `signoff`。

### F4 分支重跑 `branch`

```python
def branch(store, run_id, seq, reason, engine=None) -> dict
```

- **不得覆盖父运行任何记录**（O7）。实现路径（因为 `app.py` 不传 `engine`）：
  1. `rebuild(store, run_id, seq)` 拿 fork 点状态；
  2. 深拷贝，生成新 `run_id`（`uuid4().hex[:12]`），写 `parent_run_id=run_id`、`fork_seq=seq`、`fork_reason=reason`、`version=0`；
  3. **不能用父的 seq 续号**：新运行从 1 开始，第一件事是 `store.append(new_state, "run.forked", ...)`；
  4. 把 fork 点之前的 `artifacts/proposals/claims/stances/objections/candidates/decisions` 一起带过去（它们是重建结果，属于新运行的初始资料）；
  5. 返回新运行完整状态（`engine.get_run(new_id)` 若给了 engine 就用，否则用 `rebuild(store, new_id, None)`）。
- `reason` 必填：空字符串 → 抛 `ReplayUnavailable`（`app.py` 已保证非空，你自己也校验一次）。
- `run.forked` 的 `details` 必须含 `{"parent_run_id","fork_seq","fork_reason","parent_event":"E-17"}`，`parent_id` 指向父运行那一条事件（**跨运行引用**，写进文档说明这是唯一例外）。
- 自测：`branch` 后父运行 `store.events(parent)` 条数不变、`get(parent)["version"]` 不变；新运行 `parent_run_id` 正确、事件 #1 是 `run.forked`。

### F5 完整性

```python
def integrity(store, run_id) -> dict   # {"complete":bool,"gaps":[...],"missing_snapshots":[...],"verified":bool}
```

- 由 `store.gaps()` + `store.verify()` 组合（DATA 未就绪时退化成只看 `gaps()`）。
- `docs/demo.md` 要有一条"人为删事件后回放显示不完整"的演示步骤。

## 5. 禁止事项

1. **禁止回放产生新事件**（CONTRACT §6 首条）。`rebuild`/`diff`/`evidence_index` 里出现 `store.append` 即违约。
2. **禁止回放重新请求模型**：`replay.py` 不许 import `provider`，不许碰 `engine._invoke`。`grep -n "provider" workflow/replay.py` → 无输出。
3. **禁止重做人工决定**：`approve/return/resolve_objection` 的历史结果原样带出，不许重新判定、不许用规则重算门禁（重算是 RULE 的 `evaluate` 在当时流程里做的，历史 GateResult 靠 `rule_version` 区分）。
4. **禁止覆盖父运行**：不 UPDATE 父的 `runs`/`events` 行，不改父 `version`，不删父事件。
5. **禁止 `unknown ≠ 0`**：语义要选对 —— "没有确认"是 `signed: false`（不是 `null`），"没有该工件"是 `null`，缺口是 `[]` 不是 `false`。
6. **禁止在缺口时抛异常**：`complete: false` 是返回值，不是错误。只有"事件编号根本不存在"才 `ReplayUnavailable`。
7. **禁止 `except: pass`**；禁止静默吞 sqlite 错误。
8. **禁止改 `app.py`**：签名不合就在 `[REQ-TO-LEAD]` 里给出你要的精确调用方式，等 LEAD 改。
9. **禁止把 `evidence_index` 写成只支持完整运行**（S1 半成品必须能出结果），TEST 会拿半成品状态调它。

## 6. 你必须写的文档

### `docs/demo.md`（四条轨迹，每条都要"照着点就能复现"）

1. **前置**：`python app.py --port 8788`、`--provider demo`、DB 路径、重置数据库命令。
2. **轨迹一 正常走通**：N01→N15→DEV-A 每一步的按钮文案（与 UI.md 一致：`推进下一步 / 确认当前事项 / 退回修订 / …`）、每一步"界面上应该看到什么"（阶段徽标、`allowed_actions`、事件号区间）、终态 `status=completed` 与基线工件 id。
3. **轨迹二 门禁阻塞**：如何让 G1 不过（demo provider 第一轮必出 value 类阻塞异议）、界面上应显示的具体 evidence 文本（`support=3/4`、`G1.objections` 未通过）、`blocking[]` 内容，然后再走 HITL-2 收敛。
4. **轨迹三 人工裁决**：value 异议 → N09 HITL-2 → 填理由（必填）→ 重新取立场 → G1 通过。附 `curl` 版（`POST /actions` 完整 body，含 `command_id`）。
5. **轨迹四 断点恢复 + 分支重跑**：
   - 断点：`_recover_incomplete_steps` 的效果（`step.interrupted` 事件、`status=failed`）→ `retry` 成功 → 断言已成功席位不重跑（`usage.billed_calls` 只增新调用）；
   - 分支：`POST /api/runs/{id}/branch {"seq":N,"reason":"..."}` → 新运行出现 → 父运行 `version` 不变 → `GET /diff?a=&b=` 显示差异。
6. **每条轨迹附一个验证命令**（curl 或 `python -c`），让评审自己复现。另加一条"删一条事件后回放显示 `complete:false`"的破坏性演示。

### `docs/verification.md`（你写 §1–§3，§4 留给 TEST）

1. **模拟数据说明**：demo provider 的固定产物（四席提案标题、聚类结果、challenger 第一轮的 value 异议、三席评价分数），逐条列出并解释"为什么能稳定复现门禁阻塞"。全部标 `simulated: true`，**禁止伪造真实调用数据**。
2. **验证清单（作业三 §9）**：可交付物 → 验收点 → 验证命令/URL → 期望输出，一行一条（≥15 行）。
3. **四条轨迹与自动化的对应**：轨迹 → `scripts/verify_demo.py` 子命令（`normal / blocked / manual / recovery`）→ 通过判据。
4. 留标题 `## 4. 用例矩阵（TEST 维护）` 给 TEST 追加。

## 7. 自验收清单

```bash
PY=python   # 兜底：C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
BASE=http://127.0.0.1:8788
$PY app.py --port 8788
```

- [ ] `$PY -c "import workflow.replay as r; print(sorted(n for n in ('rebuild','diff','branch','evidence_index','ReplayUnavailable') if hasattr(r,n)))"` → 5 个全在
- [ ] `curl -s $BASE/api/runs/<id>/evidence | head -c 200` → 有 `requirements` 键（不是 501）
- [ ] `curl -s "$BASE/api/runs/<id>/diff?a=3&b=9"` → 有 `fields` 与 `impact`
- [ ] `curl -s -X POST $BASE/api/runs/<id>/branch -H "Content-Type: application/json" -d '{"seq":9,"reason":"重新评估范围"}'` → 201 且 `parent_run_id` 非空
- [ ] 分支后父运行 `version` 与分支前一致，`/events` 条数不变
- [ ] 新运行第一个事件是 `run.forked` 且 `details.fork_seq == 9`
- [ ] `curl -s "$BASE/api/runs/<id>/history?seq=5"` → `replay:true`、`allowed_actions:[]`、`version:5`
- [ ] 回放后父运行事件数不变（前后 `grep -c '"seq"'` 一致）
- [ ] 缺口：删一条事件 → `/gaps` 有值 → `/evidence` 与 `/diff` 仍返回（不 500），`rebuild` 返回 `complete:false`
- [ ] `grep -nE "provider|_invoke" workflow/replay.py` → 无输出
- [ ] `grep -n "store.append" workflow/replay.py` → 只在 `branch` 函数体内
- [ ] 半成品：只跑到 S1 的运行，`/evidence` 返回 `requirements: []` + `orphans` 非空，不 500
- [ ] `python -m unittest discover -s tests` 全绿
- [ ] `docs/demo.md` 四条轨迹都有可执行命令，照着跑能复现
- [ ] `docs/verification.md` §1–§3 完成，§4 留标题给 TEST

## 8. 交接说明

### 你消费别人的（字段名精确）

| 提供方 | 接口/字段 | 用途 |
| --- | --- | --- |
| **DATA** | `store.get(run_id, at=seq)`、`store.events(run_id, after=, through=)`、`store.gaps(run_id)`、`store.checkpoints_after(run_id, seq)`、`store.verify(run_id)`、`store.list_runs()` | 重建与完整性 |
| **DATA** | 事件字段 `seq/id/run_id/type/title/timestamp/received_at/stage/node/parent_id/related_ids/object_version/input_snapshot_id/checksum/cause/details` | 时间线与因果链 |
| **DATA** | `artifacts[].{id,kind,title,content,version,node,created_at}`；`content` 内 `source_id/source_ids/plan_id/baseline_id/commit_id/tasks[]/checks[]/requirements[]/confirmation`；`decisions[].{id,action,note,timestamp,version,actor,request_id,scope,scope_items}` | 证据链 |
| **ORCH** | `engine.get_run(run_id, at=None)`（分叉后取新运行）、`engine.fork(source_run_id, seq, reason)`（若 ORCH 提供则优先用） | 分支 |
| **ORCH** | 状态字段 `parent_run_id/fork_seq/fork_reason/replay/status/stage/node/version/round/objections[]/stances[]/gates[]` | 重建语义 |
| **RULE** | 无需调用。门禁历史结果原样带出，靠 `gates[].rule_version` 区分版本 | —— |

### 你产出、别人消费

| 消费方 | 精确契约 |
| --- | --- |
| **LEAD（app.py）** | 模块级函数 `rebuild(store, run_id, seq)` / `diff(store, run_id, a, b)` / `branch(store, run_id, seq, reason, engine=None)` / `evidence_index(store, run_id)` / 异常 `ReplayUnavailable`；`_require` 以 `func(store, run_id, *args, **kwargs)` 调用 |
| **UI** | `GET /evidence` 返回形状（`requirements[].{id,title,acceptance,source_id,claims,proposals,commit,tests,reviews,signoff,signed,scope,unresolved}`、`orphans[]`、`broken[]`）；`GET /diff` 的 `{fields:[{path,before,after,kind}],impact:[{kind,label,refs}]}`；`POST /branch` 返回新运行对象 |
| **TEST** | 纯函数直接调：`rebuild(store, rid, seq)` / `diff(store, rid, a, b)` / `evidence_index(store, rid)`；断言 `complete/gaps/fields/requirements` |
| **docs/demo.md 的读者（评审）** | 四条轨迹的命令与期望输出 |

**立刻写进 `docs/INTEGRATION-NOTES.md` 的四条**：

```markdown
## [REQ-TO-LEAD] _require 与 CONTRACT §6 签名不一致（必改其一）
`_require` 现在调 `func(store, run_id, *args, **kwargs)`，CONTRACT §6 写的是 `branch(store, engine, run_id, seq, reason)`。
我按 `def branch(store, run_id, seq, reason, engine=None)` 实现（engine 缺省时用 store 重建自造新运行）。
另外 `/history` 现在走 `engine.get_run(at=)` 而不是 `replay.rebuild`；若要统一到 rebuild，请把 L129-130 改成
`self._require("rebuild", run_id, self._query_int(query,"seq",minimum=1))`。

## [REQ-TO-DATA] 我需要的读取面
`store.checkpoints_after(run_id, seq) -> [{"seq","checksum","snapshot"}]`、`store.verify(run_id) -> {"ok":bool,"bad":[]}`、
`store.gaps(run_id) -> list[int]`。delta 形状请在 `docs/state-event-dictionary.md` 里写死，我按它重放。

## [REQ-TO-ORCH] 分叉状态字段
`create_run(title, idea, parent_run_id=None, fork_seq=None, fork_reason=None)`；有父子关系时发 `run.forked`
（details 含 `parent_run_id/fork_seq/fork_reason/parent_event`）；`parent_id` 允许跨运行指向父事件（唯一例外）。

## [REQ-TO-TEST] 回放/分支用例
1. 回放 read-only：`rebuild` 前后 `store.events` 条数不变；
2. 缺口：删事件后 `complete:false` 且不抛；
3. 分支：父 `version` 不变、新运行 #1 是 `run.forked`、`fork_seq` 正确；
4. 证据链：完整运行 `broken==[]`，半成品 `broken` 非空且不抛。
```

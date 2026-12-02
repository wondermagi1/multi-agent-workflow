# 集成笔记（所有人追加，不要删别人的）

格式：`- [<模块>] <日期> <类型> <内容>`
类型：`REQ-TO-<模块>` 跨模块请求 / `DECISION` 决定 / `FOUND` 发现的问题 / `DONE` 已完成

---

## LEAD

- [LEAD] 2026-12-02 DECISION 基座定为 `codex/workflow-prototype @92b45fa`，已导入本仓库，`git log` 可见 baseline 提交。所有模块在此之上做加法。
- [LEAD] 2026-12-02 DECISION `docs/CONTRACT.md` 是唯一真源，跨模块字段名以它为准。先改契约再改代码。
- [LEAD] 2026-12-02 FOUND **基线致命 bug①**：`engine._apply()` 在 `action == "advance"` 时无条件调用 `_run_node(state)`，但 N02 / N15 / DEV-A 是人工节点，`handlers` 里没有它们 → `KeyError: 'N02'`。任何在人工节点上发 `advance` 的调用都会 500。归 **ORCH** 修：在 `_run_node` 或 `_apply` 里区分"人工节点不执行"，且人工节点不应出现在 `_allowed()` 的 advance 分支。
- [LEAD] 2026-12-02 FOUND **基线致命 bug②**：六道门禁的 `checks` 全是 `[("标签", True)]` 形式，没有 `id` / `kind` / `evidence`。`scripts/verify_demo.py` 实测 16 项失败。归 **RULE** 修。
- [LEAD] 2026-12-02 FOUND 轨迹2（门禁阻塞）在 DemoProvider 下无法触发：默认永远是 support，所以 G1 永远通过。**TEST** 必须自带脚本化 provider 才能构造阻塞场景。
- [LEAD] 2026-12-02 DECISION `app.py` 的跨模块接口已按契约 §6 预留：`/api/runs/{id}/evidence`、`/diff?a=&b=`、`/branch`、`/gaps`、`/api/actors`。模块未就绪时返回 501，不会让界面崩。
- [LEAD] 2026-12-02 DECISION `app.py` 对 `engine.command()` 用签名探测传参，ORCH 加 `actor/scope/scope_items` 参数后无需再改 app.py。
- [LEAD] 2026-12-02 DECISION 验收裁决点是 `python scripts/verify_demo.py`（四条轨迹）；测试入口是 `python scripts/run_tests.py`。

---

## RULE（门禁与权限）

- [RULE] 2026-12-02 DONE `workflow/rules.py`、`workflow/permissions.py`、`config/gates/rules-2026.12.02.json`、`docs/gates.md`、`docs/permissions.md` 已交付。六门 29 项 check，全部真计算，每项带 `id/kind/evidence`。

## [REQ-TO-ORCH] 门禁求值时点 —— ✅ 已被 ORCH 修复（2026-12-02 晚）

`_gate` 已接上 `rules.evaluate`（engine L292-320），G0 已挪到 N02 确认之后，plan 的 `approach`、specification 的 `unresolved`、decision 的 `scope/scope_items` 都已补齐。现在验收命令六门全 True。

**保留此条只作回归基线**，任何时候下列命令必须输出 `{'G0': True, ..., 'G5': True}` 与 `{...: []}`：

```bash
python -c "
import tempfile
from pathlib import Path
from workflow.engine import WorkflowEngine
from workflow.provider import DemoProvider
from workflow.store import RunStore
d=tempfile.mkdtemp(); e=WorkflowEngine(RunStore(Path(d)/'db.sqlite3'), DemoProvider())
run=e.create_run('t','设计一个可追溯的协作工作台')
for _ in range(300):
    if run['status'] in ('completed','cancelled'): break
    a=run['allowed_actions']
    if not a: break
    act='approve' if run['status']=='waiting_human' else ('advance' if 'advance' in a else a[0])
    run=e.command(run['id'],act,run['version'],note='按当前范围推进')
print({g['id']: g['passed'] for g in run['gates']})
print({g['id']: g['blocking'] for g in run['gates']})
"
# 2026-12-02 实测：{'G0': True, 'G1': True, 'G2': True, 'G3': True, 'G4': True, 'G5': True}
#               {'G0': [], 'G1': [], 'G2': [], 'G3': [], 'G4': [], 'G5': []}
```

### 仍未满足的小项（ORCH 侧）

见本文末尾「[REQ-TO-ORCH] 三项小尾巴」一节，避免重复维护。

## [REQ-TO-ORCH] 权限委托

- `engine._allowed(state)` → 改成委托 `permissions.allowed_commands(state, actor=None)`。我的实现已覆盖 `engine._allowed` 现有全部语义（ready/waiting_human/blocked/failed/paused/终态/running），并额外保证：终态 `[]`、`replay=True` 时 `[]`、未知身份 `[]`。
- `engine.command()` 增加 `actor` 参数，入口调 `permissions.require(actor, capability, state)`；捕获 `permissions.Forbidden`（`.status == 403`，`.code == "forbidden"` 或 `"replay_readonly"`）后转 `WorkflowError(str(exc), exc.status, exc.code)`。
- 动作 → 能力映射（我这边已实现，ORCH 不用判）：`advance→advance`、`retry→retry`、`pause→pause`、`resume→resume`、`cancel→pause`、`return→return`、`approve→按 waiting.id`（HITL-1/HITL-2/HITL-3/DELIVERY）、`resolve_objection→按异议 type`。
- 越权码只许引用 `permissions.FORBIDDEN / STALE_VERSION / DUPLICATE_COMMAND / REPLAY_READONLY / TRANSITION_DENIED / BLOCKING_OBJECTION / NOTE_REQUIRED / INVALID_OBJECTION / NOT_FOUND / INVALID_ACTION`，不要再写字面量。
- `_decision()` 的 `actor` 别再硬编码 `"本地主持人"`，传真实 Actor 的 `id`（`u-host`）。这是"无身份模型"的直接证据，UI 与审计都靠它。

验收命令：

```bash
# 越权应 403
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8788/api/runs/<id>/actions \
  -H "Content-Type: application/json" -H "X-Actor: u-product" \
  -d '{"action":"approve","expected_version":3}'
# → 403

python -c "
from workflow.permissions import allowed_commands as f
print(f({'status':'ready','node':'N01','replay':True}, None))   # []
print(f({'status':'completed','node':'DEV-A'}, None))           # []
"
```

## [REQ-TO-ORCH] `rules.route` / `rules.can_close` 接进 N08/N09

`rules.route(objection)` 返回 `{"path","closer","requires_reason","reason_code","blocks_gate"}`；`rules.can_close(objection, actor, state)` 判 `resolve_objection` 是否放行。请替换 `_route()` 里自己判 `type` 的分支，并在 `_resolve_objection()` 入口加 `can_close` 检查。验收：

```bash
python -c "
from workflow.rules import route, can_close
host={'id':'u-host','seat':'host','role':'host'}
p={'id':'u-product','seat':'product','role':'participant'}
for t in ('fact','tradeoff','value'):
    o={'id':'O-1','type':t,'role':'product','blocking':True,'status':'open'}
    print(t, route(o)['path'], route(o)['requires_reason'], can_close(o,host,{}), can_close(o,p,{}))
"
# fact      evidence False True  True
# tradeoff  compare  True  True  False
# value     human    True  True  False
```

## [REQ-TO-LEAD] /api/actors 形状

`describe_actors()` **零参数**返回 7 条目录，`app.py` 的 `/api/actors` 已按 `{"actors": [...], "default": "u-host"}` 消费，**无需再改 app.py**。
条目形状：`{"id","name","seat","role","capabilities": [...]}`。实测 `len()==7`，首条 `u-host`。

## [REQ-TO-LEAD] `approve_delivery` 请补登契约

契约 §4 的 `CAPABILITIES` 表没有覆盖 `DEV-A`「确认原型交付」（`waiting.id == "DELIVERY"`）。我在 `permissions.CAPABILITIES` 补了一条 `"approve_delivery": {"role": ["host"]}`，否则交付确认会落进"无能力可用"。请在 `docs/CONTRACT.md` §4 补登（或告诉我改成复用哪个既有能力）。

## [REQ-TO-TEST] 门禁用例（6 门各 1 正 1 负）

重点负例（我本地已用 `tmp/rule_selftest.py` 验过，可直接搬进 `tests/gates/`）：

1. **G1 缺席不缩小分母**：3 support + 1 absent → `support=3/4=0.75`，`G1.support` false，但 `G1.stances` true（缺席也算表态过）。
2. **G1 conditional 不算赞同**：3 support + 1 conditional → 同上 false。
3. **G1 阻塞异议**：`objections=[{type:"value",blocking:True,status:"open"}]` → `G1.objections` false。
4. **G3 三席版本不一致**：`inputs.plan_version` 为 `30,31,31`，plan 版本 `30` → `G3.plan_version` false，reason `version_mismatch`。
5. **G5 partial 越界**：`scope_items=["REQ-1","REQ-99"]` → `G5.scope_items` false，evidence 含 `REQ-99`。
6. **G5 过期回复**：`decided_at > expires_at` → `G5.confirmation` false，reason `expired_reply`。
7. **G5 非 host 签收**：`actor="u-product"` → `G5.signer_permission` false。
8. **G0 任务图有环** / **G4 source_id 未知** / **G2 approach 未写取舍**。

不变量断言（每门都要）：

```python
assert result["passed"] == all(c["passed"] for c in result["checks"])
assert result["blocking"] == [c["id"] for c in result["checks"] if not c["passed"]]
assert result["passed"] is False if result["blocking"] else True
assert all(c["evidence"] for c in result["checks"])
assert all(c["kind"] in {"fact","ratio","count","reference","permission"} for c in result["checks"])
```

另外请加一条**健壮性**用例：`evaluate("G1", {})`、`evaluate("G1", None)`、`evaluate("GX", {"state": {}})` 都不抛，且 `verdict == "not_applicable"`。

## [FOUND-RULE→ORCH] `engine.py` L262 的 `NameError` —— ✅ 已修复

曾出现：`_apply` 里 `self._approve(..., scope=scope, scope_items=scope_items)`，而 `scope`/`scope_items` 在该作用域未定义，任何 `approve` 都会 500。ORCH 已在 `command()` → `_apply()` 链路补上这两个参数，`python scripts/run_tests.py` 现已 9/9 全绿。

保留作回归哨兵：**任何 `approve` 一旦抛 `NameError`，就是这条又回来了**。

## [FOUND-RULE→ORCH] `verify_demo.py` 轨迹 2/4 —— ✅ 都已修复，`4/4 通过`

曾有两处失败，都不在 RULE 判据上，是剧本/事件词表的问题，ORCH 已修：

1. ~~轨迹 2 断言 `应存在未通过的门禁` 失败~~：`verify_blocked()` 原来用 `drive(..., limit=12)`，12 步只到 `N10`，G1 还没求值。**判据本身一直是对的**——实测 limit=14 时 G1 明确 `blocking=['G1.support']`，`support=3/4=0.75 < 0.8`（conditional 不算赞同），运行停在 `N11 blocked`、不进 S2。**已把步数改成驱动到出现 blocked 为止**，现通过（14 项检查）。

2. ~~轨迹 4 抛 `EventValidationError: 事件类型 'node.rejected' 不在契约 §2 的封闭词表里`~~：`_run_node_safe` 对人工节点抛 `human_required`，`_apply` 写 `node.rejected` 事件。**已改用词表内的类型**，现通过（10 项检查）。

当前状态：`python scripts/verify_demo.py` → **4/4 条轨迹通过**（64 / 14 / 6 / 10 项检查，全 0 失败）。

## [REQ-TO-ORCH] 三项小尾巴（不影响门禁通过，影响审计口径）

1. **`_decision()` 的 `actor` 仍硬编码**（`"actor": actor or "本地主持人"`）。G5 的 `signer_permission` 走的是 `evaluate` 传入的 `actor` 参数，所以不影响判定；但 `state["decisions"][].actor` 是中文串，UI/审计拿它做身份追溯会断。请传真实 Actor id（`u-host`）。
2. **`G5.spec_version` 靠 `artifact_id` 兜底**：decision 里还没有 `spec_version`。语义够用，但建议 N15 签收时显式写 `"spec_version": spec["version"]`，evidence 才会是直接那句 `spec=A-12@71 confirmation@71`。
3. **`waiting` 里没有 `expires_at`**：所以"过期回复"判据在真实流程中暂不触发（会跳过、不作废）。要演示 `expired_reply` 需在 `waiting` 写 `expires_at`；TEST 可用夹具直接构造（判据已验证正确）。

## [FOUND-RULE] 一个我在真实 state 上抓到的自己的 bug（已修）

`_spec_requirements` 原来用 `_latest_artifact(state, "specification", "baseline")` 优先取 `baseline`。签收后 engine 会产出 `baseline`，它的 `version` 是**签收那一刻的全局版本号**（如 72），不是规格版本（如 71），于是 `G5.spec_version` 把"版本一致"误判成不一致。已改为优先 `specification`、`baseline` 只作兜底。这个是靠跑真实 demo 运行（而不是只跑构造 ctx）才暴露的。

## DATA（事件与持久化）

- [DATA] 2026-12-02 DONE `workflow/events.py` / `workflow/store.py` / `workflow/blackboard.py` / `docs/state-event-dictionary.md` 已交付。事件 16 字段 + `checksum`、29 个封闭 type 校验、检查点/增量分离、`gaps()`、`Receipt` 兼容层全部就绪。`scripts/run_tests.py` 9/9 通过。
- [DATA] 2026-12-02 DECISION `events.build()` **严格**校验封闭词表：词表外的 type 直接抛 `EventValidationError`（`workflow/events.py` §EVENT_TYPES）。契约 §2 写明"新增要改本节"，所以我没有自己往词表里加。`engine.py` 曾出现过的 `node.rejected` 已自行撤除，现在 engine 发出的 type 全在词表内。

## [REQ-TO-LEAD] 新增事件类型必须先改契约 §2

**现状**：`workflow/events.py` 的 `EVENT_TYPES` 与 `docs/CONTRACT.md` §2 逐字一致（29 个）。
**问题**：任何模块新增一个 type（例如 `node.rejected`、`evidence.linked` 之外的交付类事件），`store.append()`
会直接抛 `EventValidationError: 事件类型 'xxx' 不在契约 §2 的封闭词表里`，整条命令 500。
**请求**：ORCH / RULE 若要发新 type，先在 `docs/CONTRACT.md` §2 加词，再在 `workflow/events.py` 的
`EVENT_TYPES` 与 `EVENT_META` 各加一行（`EVENT_META` 缺了会 KeyError），最后 `docs/state-event-dictionary.md` §4 补一行。
**验收命令**：

```bash
"$PY" -c "from workflow.events import EVENT_TYPES, EVENT_META, describe_types; print(len(EVENT_TYPES), len(describe_types()))"
# 两个数必须相等（29 现在），且 describe_types() 能为每个 type 取到元数据
```

## [REQ-TO-ORCH] append 新增因果参数（现在一个都没传）

**现状**：`workflow/engine.py` 里 **0 处**使用 `parent_id=` / `related_ids=` / `object_id=` / `cause=`，
所以 `GET /api/runs/{id}/events` 返回的因果箭头全是 `null`，UI 画不出因果链，TRACE 也无法验证"跨并行合流指父"。

**请求的行为**（都是 `store.append()` 已就绪的仅关键字参数，不用改别处）：

| 调用点 | 现在 | 期望 |
| --- | --- | --- |
| `_invoke()` 里每个 `agent.completed` | 不传 | `parent_id=` 对应的 `agent.started` 的 id；`related_ids=[attempt_id]` |
| `_invoke()` 里每个 `agent.failed` | 不传 | 同上 |
| `_propose()` 的 `proposals.released` | 不传 | `parent_id=` 最后一条 `agent.completed` 的 id；`related_ids=[提案产物 id]` |
| `_gate()` 走 `_move(... event_type="gate.checked")` | 不传 | `object_id=f"GATE-{gid}"`、`object_version=state["version"]`、`cause=f"rule:{gid}"` |
| `_move()` 的 `node.completed` | 不传 | `parent_id=` 该节点 `node.started` 的 id |
| `_recover_incomplete_steps()` 的 `step.interrupted` | 不传 | `cause="recovery"` |

**取值方式**：`self.store.append(...)` 的返回值就是事件 dict，可以直接存进局部变量：

```python
started = self.store.append(state, "agent.started", ...)   # 返 event
self.store.append(state, "agent.completed", ..., parent_id=started["id"],
                   related_ids=[attempt["id"]])
```

**验收命令**：

```bash
"$PY" -c "
import tempfile, json
from pathlib import Path
from workflow.engine import WorkflowEngine
from workflow.provider import DemoProvider
from workflow.store import RunStore
d=Path(tempfile.mkdtemp()); e=WorkflowEngine(RunStore(d/'w.sqlite3'), DemoProvider())
r=e.create_run('t','设计符合既定目标和约束的软件工作流')
for _ in range(40):
    if r['status']=='completed': break
    a='approve' if r['status']=='waiting_human' else 'advance'
    if a not in r['allowed_actions']: break
    r=e.command(r['id'],a,r['version'],note='推进')
ev=e.store.events(r['id'])
print('有 parent 的事件:', sum(1 for x in ev if x['parent_id']), '/', len(ev))
print('有 cause 的事件:', sum(1 for x in ev if x['cause']), '/', len(ev))
"
# 期望：两个数都明显大于 0（现在都是 0）
```

## [REQ-TO-ORCH] `receipt()` 已改成 `Receipt`，两处比较仍然成立

`store.receipt()` 现在返回 `Receipt(dict)`：`{"action","seq","event_id","accepted_at"}`。
`Receipt.__eq__` 覆写过，所以 `engine.py` 现有的 `if receipt == action:` 与 `if receipt is not None:`
**不改也能跑**（测试已验证）。建议后续改成显式读字段：

```python
r = self.store.receipt(run_id, command_id)
if r is not None:
    if r["action"] != action:
        raise WorkflowError("命令标识已被使用。", 409, "duplicate_command")
    return self.get_run(run_id)
```

改完后 `Receipt` 的 `__eq__` 兼容层即可删除（标记 `deprecated-after-ORCH`）。

## [REQ-TO-ORCH] `store.append()` 现在会对**跳号**和**重复命令**抛异常

新增两个异常，都不在 `engine.py` 的 `except` 列表里，未捕获会 500：

| 异常 | 触发条件 | `.code` | 建议的处理 |
| --- | --- | --- | --- |
| `SequenceGap` | `seq != 库里 max_seq + 1` | `sequence_gap` | 说明 `state` 版本与库不一致：刷新状态后重试，返回 409 |
| `DuplicateCommand` | 同一 `command_id` 重复写事件 | `duplicate_command` | 返回原受理结果（幂等），返回 200 |

`engine.command()` 在写之前已经用 `receipt()` 挡了一层同 `command_id` 的情况，所以正常路径不会撞上；
但 `_recover_incomplete_steps()` 与并发重试路径没有这层保护，建议在那里 catch 一下。

**验收命令**：

```bash
"$PY" -c "
import tempfile
from pathlib import Path
from workflow.store import RunStore, SequenceGap, DuplicateCommand
d=Path(tempfile.mkdtemp()); s=RunStore(d/'g.sqlite3')
st={'id':'r','version':0,'stage':'S0','node':'N01','artifacts':[]}
s.append(st,'run.created','新建',{})
st['version']=9
try: s.append(st,'node.completed','跳号',{})
except SequenceGap as exc: print('ok sequence_gap:', exc.code)
try: s.append(s.get('r'),'node.completed','重复',{},'c1','advance'); s.append(s.get('r'),'node.completed','重复',{},'c1','advance')
except DuplicateCommand as exc: print('ok duplicate_command:', exc.code)
"
```

## [REQ-TO-ORCH] 恢复轨迹有一个真实 bug：人工节点上的 `retry` 必然 409

**复现**（不涉及 DATA，纯粹 ORCH 逻辑）：

```bash
"$PY" scripts/verify_demo.py recovery
# WorkflowError: 该节点需要人工处理，请使用确认操作。 (409 human_required)
```

**根因**：运行停在 `N02`（人工节点，`status=waiting_human`）→ 模拟中断后 `_recover_incomplete_steps()`
把状态改成 `failed` → `_allowed()` 看到 `failed` 就给出 `retry` → 但 `retry` 走 `_run_node_safe()`，
那里对 `HUMAN_NODES` 一律抛 `human_required`。**`_allowed()` 与 `_run_node_safe()` 对人工节点的判断不一致。**

**验证过**：把 `workflow/store.py` 换回基线版本跑同一条轨迹，仍然同样报错 → 与本模块无关。

**两个修法（建议前者）**：
1. `_allowed()` 里，`failed` 且 `state["node"] in HUMAN_NODES` 时不返回 `retry`，只返回 `approve/return/cancel`（保持人工语义）；
2. 或在 `_run_node_safe()` 里对"恢复出来的人工节点"退化成回到 `waiting_human`，不抛异常。

## [REQ-TO-TRACE] 你需要的读取面已全部就绪

| 接口 | 返回 | 说明 |
| --- | --- | --- |
| `store.gaps(run_id)` | `list[int]` | 缺失 seq 升序，无缺口 `[]` |
| `store.contiguous_through(run_id)` | `int` | 已连续到哪；首条就缺返回 `0` |
| `store.checkpoints_after(run_id, seq)` | `[{"seq","checksum","snapshot"}]` | 选重放起点 |
| `store.checkpoint_count(run_id)` | `int` | 每 20 条一份 + 首条一份 |
| `store.verify(run_id)` | `{"ok","bad","checked","legacy","gaps"}` | 老事件无 checksum 记 `legacy` 不算坏 |
| `store.checkpoint(run_id, seq=None)` | `{"run_id","seq","checksum"}` | 手动补检查点 |
| `store.cursor(run_id=None)` | `{"last_seq","server_time","run_id"}` | UI 断线重连 |
| `events.checksum(payload)` | `"sha256:…"` | 比对重建结果 |

**`get(run_id, at=k)` 的语义（rebuild 请按这个写）**：
1. `events` 里 `seq=k` 那行不存在 → **返回 `None`**（版本缺失，不抛异常）；
2. `checkpoints` 有 `seq=k` → 直接返回；
3. 否则"最近检查点 + 逐条 delta 重放"；条数对不上就放弃；
4. 兜底老 `events.snapshot`。

**delta 形状**（重放要按它来，详见 `docs/state-event-dictionary.md` §5）：

```json
{"base": 20, "set": {"status": "blocked"}, "append": {"artifacts": [ ... ]}, "remove": ["_paused_status"]}
```

`append` 是**纯追加列表的新增切片**，重放时直接 `extend`。

**`rebuild` 建议返回**：缺口时 `{"complete": false, "gaps": [...]}`（契约 §6 已定）。

## [REQ-TO-TEST] DATA 侧可用的断言抓手

- `events.build()` + `validate()`：`validate(e) == []` 即合格；`validate(e, prev_seq=n)` 额外查连续性。
- `validate()` 能抓到的（都有真实用例，见 `tmp/data_selfcheck.py`）：词表外 type、`id != E-{seq}`、
  跳号、`parent_id` 指向未来/自身、`related_ids` 非 list、时间格式、`checksum` 不匹配、
  `content_visible=false` 却带 `proposal/proposals/summary/rationale/text`。
- `store.gaps()` / `contiguous_through()`：手工 `DELETE FROM events WHERE seq=?` 造缺口。
- `store.verify()`：改一条事件的 `title` 后 `ok` 必须变 `False`、`bad` 含该 seq。
- `Board(state).reference_gaps()`：完整跑通的 run 上必须 `[]`；把任一 `source_id` 改坏必须能列出。
- `Receipt`：`store.receipt(rid, cid) == "advance"` 与 `["action"]` 两种写法都成立（兼容期）。
- 现成脚本：`tmp/data_selfcheck.py`（32 项，不依赖 engine/rules，可单独跑）。

## [REQ-TO-UI] 事件里多了 6 个可用字段

`GET /api/runs/{id}/events` 返回的每个事件新增（都在顶层，老字段一个没少）：

| 字段 | 用途 |
| --- | --- |
| `parent_id` | 因果箭头：指向上游事件 |
| `related_ids` | 关联的产物/观点/异议 id，可点 |
| `cause` | "为什么发生"（`rule:G1#blocking_objections` / `recovery`） |
| `object_id` / `object_version` | 同一对象（如 `GATE-G1`）的历次事件可串成一条线 |
| `checksum` | 事件指纹，可显示"未篡改" |

`GET /api/runs/{id}/gaps` 与 `/events?after=` 的 `gaps` 字段现在**真的有值**了（之前是 `[]` 兜底）。

---

## TEST（测试与夹具）2026-12-02

### 交付内容

- `tests/support/`：`scripted.py`（ScriptedProvider，支持 absent/超时/按序 pop/count）、
  `states.py`（门禁 state 构造器）、`builders.py`（make_engine/run_until/feed/advance_all/reach_signoff）、
  `assertions.py`（10 个不变量断言）、`harness.py`（全组唯一入口）、`test_support.py`（夹具自测 30 条）。
- `tests/gates/`：TEST-01/02（73 条）。
- `tests/workflow/`：TEST-03/04（43 条）。
- `tests/contracts/`：事件/权限/HTTP 契约（60 条）。
- `docs/testing.md`：19 条场景 × 用例 × 现状矩阵 + 缺口归属。
- 合计 **207 条**（其中 20 条 `expectedFailure` 对应下面 11 个缺口）。基线 9 条未改动。

### 全组可直接用的夹具（5 行）

```python
import sys; sys.path.insert(0, "tests")          # 让 `support.*` 可导入
from support.harness import ScriptedProvider, make_engine, run_until, feed, Asserts
provider = ScriptedProvider({("evidence", "proposal"): [{"absent": True}]})
engine = make_engine(self, provider)              # self 是 TestCase，自动清理 tempfile
run = run_until(engine, make_run(engine), node="N11")
```

### [REQ-TO-TEST] `tests/workflow/` 的包遮蔽守卫（**不要删**）

`python -m unittest discover -s tests` 把 `tests/` 当 top_level_dir，于是
`tests/workflow/test_x.py` 的模块名是 `workflow.test_x` —— 这个目录会顶在产品的
`workflow/` 包前面，任何 `from workflow.engine import …` 直接
`ModuleNotFoundError: No module named 'workflow.engine'`（实测：`scripts/run_tests.py`
从 9/9 全绿变成 4 个 error）。

`tests/workflow/__init__.py` 里那三行把产品目录挂到 `__path__` 末尾，修掉了这个问题。
约束：
1. 不要把那个文件改回纯 docstring；
2. 不要在 `tests/workflow/` 下放 `engine.py` / `store.py` 等与产品同名的文件；
3. `tests/support/test_support.py::PackageShadowingTests` 盯着它。

### [REQ-TO-ORCH] Issue 1：`engine.py` 还有 5 处门禁图章字面量

`workflow/engine.py` 的 `_gate(state, gate_id, checks=None)` 已经**完全不用** `checks`
（判据来自 `rules.evaluate`），但三个调用点还在传字面量：

| 行 | 内容 |
| --- | --- |
| `L652` | `_plan`：`[("范围、路径和资源齐全", True), ("风险及验证方式已说明", True)]` |
| `L745` | `_requirements`：`[("每条需求可追溯且可验收", True)]` |
| `L781` | `_approve`(N15)：`[("当前版本与范围已确认", True), ("无阻塞项", True)]` |

**影响**：六门判定仍然全部真算（所以 `verify_demo.py` 4/4 通过），但这 5 行会让
"禁止图章"无法自查——契约 §3 硬要求 1 是要能 grep 出来的。
**修法**：纯删这三个调用点的 `checks` 实参（`self._gate(state, "G2")`），零语义变化。
**对应用例**：`tests/gates/test_other_gates.py::GateBaselineTests::test_no_literal_stamps_anywhere_in_workflow_package`
（`expectedFailure`，已用 `rules.py` 那半份断言证明判据本身是干净的）。

### [REQ-TO-ORCH] Issue 2：`engine.command()` 没有接权限矩阵，越权会被放行

`workflow/engine.py` 全文 **0 处** `import permissions`。`command(..., actor=...)` 收下了
`actor` 参数，但从不拿它做校验。复现：

```python
engine.command(run_id, "approve", version, note="冒充", actor="u-product")
# 实际：200，运行从 N02 进入 N03（产品席冒充主持人确认成功）
# 期望：WorkflowError(403, "forbidden")
```

判据侧是对的（`permissions.allowed_commands({"status":"waiting_human",...}, u-product) == []`，
`G5.signer_permission` 也能挡），只是 **engine 没调它**。
**修法**（RULE 在下面的 `[REQ-TO-ORCH] 权限委托` 里已给动作→能力映射）：
`_apply` 入口取能力 → `permissions.require(actor, capability, state)` →
捕获 `Forbidden` 转 `WorkflowError(str(exc), 403, exc.code)`。
**对应用例**：`tests/gates/test_human_actions.py::SeatPermissionTests::test_engine_rejects_product_seat_approve`、
`::test_engine_forbids_observer_from_advancing`。

### [REQ-TO-ORCH] Issue 3：`decisions[].actor` 写的是中文字面量

`engine.py::_decision()`：`"actor": actor or "本地主持人"`。UI 与审计拿
`decisions[].actor` 做身份追溯，而 `permissions.DEFAULT_ACTOR["id"]` 是 `u-host`。
**期望**：写真实 Actor id（`u-host`）。
**对应用例**：`tests/gates/test_human_actions.py::SeatPermissionTests::test_decision_records_real_actor_id`。
（AI 记着这条：RULE 已经提过两次，仍未落地。）

### [REQ-TO-ORCH] Issue 4：O6 部分签收只"记录"不"生效"

`_approve()` 把 `scope/scope_items` 写进 decision，**但**：
1. `scope_items ⊄ 需求 id` 时不报错（契约 §5 O6 要求 `400 invalid_scope`）；
2. `status` 不会变成 `"partial"`；
3. `allowed_actions` 里没有 `signoff_rest`；
4. `partial` 之后没有"补签剩余"的动作。

复现：N15 上 `approve(scope="partial", scope_items=["REQ-99"])` → 200，直接进 DEV-C，
随后 `G5.blocking == ["G5.scope_items"]`（门禁事后才发现，人已经被送走了）。
**对应用例**：`test_partial_signoff_out_of_range_is_400_invalid_scope`、
`test_partial_signoff_sets_partial_status_and_signoff_rest`。
另需 RULE 在 `permissions.allowed_commands` 里给 `status=="partial"` 返回
`["signoff_rest","return"]`（`[REQ-TO-RULE]`）。

### [REQ-TO-ORCH] Issue 5：O1 席位缺席被当成"输出无效"

provider 返回 `{"absent": True, "reason": …}` 时，`_invoke` 把它当缺字段的非法输出
（`InvalidOutput`）→ 发 `agent.failed`，attempt.status 是 `"failed"`。
契约 §5 O1 要求 `status="absent"` + 事件 `agent.absent`，且**只有必需席位缺席才算失败**
（`state["seats"][].required`）；非必需席位缺席应继续。
`state["absent_seats"]` 目前也不存在。
**对应用例**：`tests/workflow/test_execution.py::AbsentSeatTests`（3 条，2 条 expectedFailure）。

### [REQ-TO-ORCH] Issue 6：O2 超时/错误分类没落地

`_invoke` 的 `except Exception` 不读 `ProviderError.error_class`，一律
"模型请求失败"。契约 §5 O2：超时发 `agent.timeout`，`timeout/connection/invalid_output/
rate_limited` 要能区分，details 带 `error_class`（只放稳定分类名，不放异常原文）。
**对应用例**：`test_timeout_emits_agent_timeout_event_with_error_class`、
`test_connection_error_is_classified_separately_from_invalid_output`。

### [REQ-TO-ORCH] Issue 7：O3 预算没有执行

`state["budget"]` 只有 `{max_calls, max_tokens}`，没有 `used{}`；`_invoke` 完全不读它。
契约 §5 O3：超限**不派发**、节点 `blocked`、事件 `budget.exceeded`、
`allowed_actions == ["return","pause","cancel"]`。
**对应用例**：`tests/workflow/test_execution.py::BudgetTests`（2 条 expectedFailure）。

### [REQ-TO-ORCH] Issue 8：O4 重试会重跑全部席位

`retry` 重跑整个节点：4 个席位全部重新调用，没有 `attempts[].reused_from`，
`usage` 里也没有 `reused_calls`。契约 §5 O4 要求只重跑
`status in {failed, absent, timeout}` 的 attempt，成功的复用。
这不只是省不省钱的问题——重跑会让"已经表态过的席位"重新表态，讨论就不可复现了。
**对应用例**：`test_retry_does_not_rebill_successful_seats`。

### [REQ-TO-ORCH] Issue 9：O5 提交标识完全不存在

`state` 里没有 `commits` 键；`implementation` 工件只有 `{baseline_id, tasks, simulated}`；
`implementation_test` / `implementation_review` 都没有 `commit_id`。
所以"DEV-T 与 DEV-R 必须引用同一个 commit"这条**无从检查**（恒等于"没有不一致"）。
事件 `delivery.committed / delivery.tested / delivery.reviewed` 也从未发出。
**对应用例**：`tests/workflow/test_delivery.py::CommitConsistencyTests`（其中 4 条 expectedFailure）。
注：`tests/workflow/test_delivery.py::test_baseline_and_implementation_point_at_the_same_baseline`
是这条缺口**目前能测的那一半**（三件工件都指向同一个 baseline），已绿。

### [REQ-TO-ORCH] Issue 10：交付门禁不看测试结果

`_testing` 如实记下 `checks[].passed`（含 `acceptance` 为空 → `False`），
但 `_review` 不看它，`_move` 照样走到 DEV-A，`allowed_actions` 里还有 `approve`。
即：**一条没通过验收的需求仍然可以被确认交付**。
`_review` 也缺 ORCH.md 要求的三项真检查（test_id 指向存在、commit_id 相同、实现覆盖全部需求）。
**对应用例**：`test_failed_test_blocks_delivery`、`test_review_blocks_delivery_when_implementation_does_not_cover_requirements`。

### [REQ-TO-RULE] Issue 11：一席否决挡不住 G3

`rules.py::_gate_g3` 的 `G3.verdicts` 只检查：`verdict` 与 `passed` 自洽、无
`constraint_violations`。一个席位只说"不可接受"（`passed=False, verdict=False`，
不列违反项）时三项检查全过 → `G3.passed=True`，运行一路 completed。

复现（`tests/workflow/test_delivery.py::ReviewBlockTests::test_evaluation_verdicts_are_per_seat_not_averaged`）：

```
technology 席返回 {"passed": false, "verdict": false, "constraint_violations": [], "scores": 全 5}
→ evaluation.passed == False   （engine 自己算的）
→ G3.passed == True, G3.blocking == []   （门禁说的）
```

**期望**：`G3.verdicts` 同时要求每席 `verdict is True`，或新增 `G3.vetoes` 检查项
（`kind="fact"`，evidence 写明"否决席位=technology"），两条证据才不互相打脸。
带 `constraint_violations` 的否决**能**挡住（`test_constraint_violation_blocks_regardless_of_scores` 已绿）。

### 【FOUND】契约 §5 与实现的其它小差异（已用用例锁定，暂不归属）

- `run.created` 的 `object_version` 是 `null` 而不是 1 —— 这是**对的**（"未知不是 0"），
  用例里已作为正面样本断言。
- 新建运行没有 `work_plan` 键（`/workflow` 用 409 `plan_not_ready` 拒绝）——
  这也是**对的**，用例已锁死不允许改成 `[]`。
- `GET /api/actors` 的 `default` 是 `"host"`（席位别名）而不是 `"u-host"`；
  经 `permissions.normalize()` 解析后一致，用例按解析结果断言。

---

## [REQ-TO-LEAD] 请复核 `tests/` 的 git 归属

上面第 1 次 `git status` 时我注意到 `tests/support/_probe6.py`（我的临时探针）曾被一并
提交进 `8481606`；我已删除该文件。现在 `tests/` 下的正式交付是：
`support/{__init__,harness,scripted,states,builders,assertions,test_support}.py`、
`gates/{__init__,test_g1_consensus,test_other_gates,test_human_actions}.py`、
`workflow/{__init__,test_execution,test_delivery}.py`、
`contracts/{__init__,test_events,test_permissions,test_http}.py`。

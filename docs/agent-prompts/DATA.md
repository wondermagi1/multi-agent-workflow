# DATA · 事件与持久化 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §2 事件契约 / §6 回放契约 / §8 质量门）。
> 建议分支 `feat/blackboard-events`。工作量参考：净新增 ≈ 600 行（events.py 240 + store.py 220 + blackboard.py 140）。
> 你是全模块的**数据地基**：ORCH 的每一次 append 走你的函数，TRACE 的每一次重建读你的表。你的字段名一改，另外五个模块全挂。

## 1. 你的身份与单一目标

你是 DATA 模块的唯一负责人。一句话目标：**把"每个事件存一份全量快照"的基线，升级成"事件带因果与校验 + 独立检查点 + 缺口可检测"的可回查存储**。

交付三个库：`workflow/events.py`（构造与校验）、`workflow/store.py`（SQLite + 增量 + 检查点 + 命令去重）、`workflow/blackboard.py`（黑板对象字典与版本关系）。你不推进状态机、不算门禁、不碰 HTTP、不写前端。

## 2. 你只能改这些文件

| 路径 | 说明 |
| --- | --- |
| `workflow/events.py` | 事件构造、字段校验、序号、幂等、快照/检查点、缺口检测。 |
| `workflow/store.py` | SQLite 持久化、增量游标、快照表、命令去重。 |
| `workflow/blackboard.py` | 黑板对象字典（议题/简报/提案/观点/立场/异议/决策/需求/签收）与版本关系。 |
| `docs/state-event-dictionary.md` | 你的文档（§7）。 |

**不许动**：`workflow/rules.py`、`workflow/permissions.py`、`workflow/engine.py`、`workflow/provider.py`、`workflow/replay.py`、`app.py`、`frontend/**`、`tests/**`、`config/**`、`docs/CONTRACT.md`。
**要动别人的文件**：`docs/INTEGRATION-NOTES.md` 追加 `[REQ-TO-ORCH]` / `[REQ-TO-TRACE]` / `[REQ-TO-TEST]` 条目。

## 3. 开工前必读

1. `docs/CONTRACT.md` §2 全文（事件 JSON 示例、封闭词表 29 个 type、序号单调、幂等、脱敏）。
2. `docs/CONTRACT.md` §6（`rebuild/diff/branch/evidence_index` 会调你的什么）。
3. `workflow/store.py` 全文 128 行，重点：
   - `L88-128 append(state, event_type, title, details=None, command_id=None, action=None)` —— **签名必须保持兼容**，engine 有 6 处位置参数调用（`L131/L236/L258/L295/...`）。你只能加 `**extra` 关键字，不能改前 4 个参数的位置。
   - `L90 seq = state["version"] + 1` —— 序号来源，不许改。
   - `L91 snapshot = {**state, "version": seq, ...}` —— **每个事件一份全量快照**，这正是要修的：改成"检查点 + 增量重放"。
   - `L104-121` 事务与 `UPDATE ... WHERE version=?` 乐观锁，保留这个机制。
   - `L39-45 commands` 表 —— 命令去重的现状。
   - `L63-71 get(run_id, at=None)` / `L73-79 events(run_id, after, through)` —— engine 和 app 都在用，签名别动。
4. `workflow/engine.py` 你被调用的全部位置（grep `store.`）：`L101 list_runs`、`L135 get(at=)`、`L149 events(through=)`、`L193 get`、`L206 receipt`、`L131/236/258/295/321/327` append。
5. `app.py` `L187-190 _gaps` —— 用 `getattr(store,"gaps",None)` 探测，你补上 `gaps()` 就自动生效，别改 app.py。
6. `workflow/engine.py` `L100-108 _recover_incomplete_steps` —— 断电恢复的现状，你要让它的事件带上 `cause="recovery"`。

## 4. 必做的功能清单

### F1 事件构造（`events.py`）

```python
EVENT_TYPES = (...)          # 照抄 CONTRACT §2 的 29 个，元组顺序不重要，集合要一致
REQUIRED_FIELDS = ("seq","id","run_id","type","title","timestamp","received_at","stage","node")
LEGACY_FIELDS = ("seq","type","title","timestamp","stage","node","details")   # 前端兼容，必须继续存在

def build(seq, run_id, event_type, title, *, stage, node, details=None,
          parent_id=None, related_ids=None, object_id=None, object_version=None,
          input_snapshot_id=None, cause=None, received_at=None) -> dict
def validate(event: dict) -> list[str]      # 返回问题列表，空=合格；不抛
def checksum(payload: dict) -> str          # "sha256:" + 64 hex
```

`build` 产出（字段顺序照 CONTRACT §2 的示例）：

```json
{"seq":17,"id":"E-17","run_id":"a1b2c3d4e5f6","type":"gate.checked","title":"G1 未通过，可继续讨论",
 "timestamp":"2026-12-02T13:45:00.123+00:00","received_at":"2026-12-02T13:45:00.125+00:00",
 "stage":"S1","node":"N11","parent_id":"E-14","related_ids":["O-1"],
 "object_id":"GATE-G1","object_version":16,"input_snapshot_id":"S-16",
 "checksum":"sha256:9f2c…","cause":"rule:G1#blocking_objections","details":{}}
```

- `received_at` 缺省 = `timestamp`（同一进程内几乎相同），宿主层可覆盖。
- `checksum` 对 `{**event 去掉 checksum 与 received_at}` 做 `json.dumps(..., sort_keys=True, ensure_ascii=False, separators=(",",":"))` 再 sha256；`received_at` 不进校验和（它受 IO 抖动影响）。
- `validate` 必须抓到：`type not in EVENT_TYPES`、`seq != prev_seq+1`（调用方传 `prev_seq` 时）、`id != f"E-{seq}"`、`parent_id` 指向未来或自身、`related_ids` 非 list、`timestamp` 不合法 ISO、`checksum` 不匹配、`details` 里出现 `content_visible=False` 却带正文。
- **脱敏硬约束**：`validate` 检查"当 `details.get("content_visible") is False` 时不得出现 `proposal`/`summary`/`rationale` 等正文字段名"（键名黑名单 `FORBIDDEN_WHEN_HIDDEN = {"proposal","proposals","summary","rationale","text"}`），命中即报问题。
- 自测：`$PY -c "from workflow.events import build, validate; e=build(2,'r1','gate.checked','t',stage='S1',node='N11'); print(validate(e))"` → `[]`。

### F2 检查点与快照分离（`store.py`）

新增表（用 `CREATE TABLE IF NOT EXISTS`，别动老表结构）：

```sql
CREATE TABLE IF NOT EXISTS checkpoints (
  run_id TEXT NOT NULL, seq INTEGER NOT NULL, checksum TEXT NOT NULL,
  object_version INTEGER, snapshot TEXT NOT NULL,
  PRIMARY KEY (run_id, seq));
CREATE TABLE IF NOT EXISTS delta (
  run_id TEXT NOT NULL, seq INTEGER NOT NULL, patch TEXT NOT NULL,
  PRIMARY KEY (run_id, seq));
```

- 策略：每 `CHECKPOINT_EVERY = 20` 个事件写一份 `checkpoints`（全量快照）；中间的每个事件只写 `delta`（对上一状态的最小差异，`{"set":{...}, "append":{"artifacts":[...]}}` 形状，自己定义并在文档里写死）。
- `delta` 只是**冗余加速**，`get(at=None)` 仍读 `runs` 表；`get(at=k)` 用"最近的 ≤k 检查点 + 逐个 delta 重放"。检查点缺失时退回逐事件全量快照表（老数据必须能读）。
- **旧数据兼容**：`events.snapshot` 列保留不删（老库靠它），但新写入时允许写 `""`（空串表示"靠 checkpoints+delta 取"）；`get(at=k)` 的读取顺序必须是：`checkpoints` 命中 → `delta` 重放 → 老 `events.snapshot` 兜底。这条写进文档。
- `checkpoint(run_id)` 与 `verify(run_id) -> {"ok":bool,"bad":[...]}`（逐事件校验 checksum）。
- 自测：跑一遍 demo 引擎（>20 事件），`$PY -c "...; print(store.checkpoint_count(run_id))"` ≥1，`store.verify(run_id)["ok"]` 为 True。

### F3 缺口检测

```python
def gaps(self, run_id) -> list[int]        # 缺失的 seq，升序；无缺口返回 []
def contiguous_through(self, run_id) -> int  # 已连续到的最大 seq
```

- 从 1 到 `max(seq)` 求差集。用一条 SQL + Python 补齐即可，不要 N+1 查询。
- **app.py 已经在探测这个方法**，你补齐后 `GET /api/runs/{id}/gaps` 与 `/events?after=` 的 `gaps` 字段立即有值，不会 501。
- 自测：手动 `DELETE FROM events WHERE run_id=? AND seq=?` 后 `gaps()` 必须返回那一个 seq，`get(at=)` 不得抛异常（缺检查点时退回可用检查点）。

### F4 增量游标

```python
def events(self, run_id, after=0, through=None) -> list[dict]   # 签名不变
def cursor(self) -> dict     # {"last_seq": N, "server_time": "..."}，供 UI 断线重连
```

- `events(after=N)` 只查 `seq > N`，保持现在行为；新增**强制上限** `MAX_EVENTS_PER_CALL = 500` 并在返回里不带截断标志的情况下也不抛——超限由 `cursor()` 配合分页（ORCH/UI 自己循环）。
- 自测：造 3 条事件后 `len(store.events(rid, after=1)) == 2`。

### F5 幂等与命令去重

```python
def receipt(self, run_id, command_id) -> dict | None
# {"action":"advance","seq":9,"event_id":"E-9","accepted_at":"..."}
def remember(self, run_id, command_id, action, seq) -> None
```

- **破坏性变更警告**：基线 `receipt()` 返回的是**字符串** `action`，而 `engine.py` `L206-210` 现在是 `receipt == action` / `receipt is not None` 两处比较。改成 dict 必须同步让 ORCH 改，**在 `[REQ-TO-ORCH]` 里写清楚**（给出精确替换片段）。在你落地前，先让 `receipt()` 返回 dict 但保留 `__eq__` 兼容：返回一个 `dict` 子类 `Receipt(dict)`，覆写 `__eq__` 使 `r == "advance"` 仍然成立。这样 ORCH 不改也能跑，改了更清晰。这条兼容层写进文档并标 `deprecated-after-ORCH`。
- `remember` 里 `INSERT OR IGNORE`，同 `(run_id, command_id)` 不同 action → 抛 `DuplicateCommand`（`.code="duplicate_command"`）。
- 自测：同 command_id 提交两次 `advance`，事件数不增；提交 `advance` 后再 `pause` 同 id，抛 DuplicateCommand。

### F6 `append` 的向后兼容签名

```python
def append(self, state, event_type, title, details=None, command_id=None, action=None,
           *, parent_id=None, related_ids=None, object_id=None, object_version=None,
           input_snapshot_id=None, cause=None) -> dict
```

- 前 4 个位置参数**一个都不能挪**；`**receipt` 目前传的是 `command_id`/`action`，照旧接住。
- 内部：`seq = state["version"] + 1`；`event = events.build(...)`；写 `events` + 条件写 `checkpoints`/`delta`；`state.update(version=seq, updated_at=now)`；返回 event。
- **序号跳号检测**：写之前若 `run_id` 已有 `max_seq` 且 `seq != max_seq + 1`，抛 `SequenceGap`（`.code="sequence_gap"`），不静默写。
- 脱敏：`content_visible` 从 `details` 提出到事件顶层（保留在 details 里也行，但顶层要有一份），方便 TEST 断言。

### F7 黑板对象字典（`blackboard.py`）

```python
KINDS = ("brief","brief_baseline","proposals","claim_pool","review_round","challenge",
         "candidates","plan","evaluation","specification","baseline","implementation",
         "implementation_test","implementation_review","delivery_acceptance")
class Board:
    def __init__(self, state): ...
    def add(self, kind, content, *, node=None, source_ids=None) -> dict   # {"id":"A-3","kind":...,"version":7,...}
    def latest(self, kind) -> dict | None
    def chain(self, object_id) -> list[dict]        # source_id → ... 追溯链
    def requirements(self) -> list[dict]            # 从 baseline 取需求条目
    def reference_gaps(self) -> list[dict]          # [{"object_id":"REQ-2","missing":"C-9"}]
```

- `add` 里的 `version` 必须与事件 seq 同步：调用方传入 `state["version"] + 1`；`id` 用 `f"A-{len(state['artifacts'])+1}"` 与基线一致。
- `chain()` 走 `source_id`（工程里已有：brief_baseline→brief、baseline→specification、delivery 相关互相引用）。
- `reference_gaps()` 是 TEST 的抓手：任何引用指向不存在的对象都要能被列出来。
- 自测：`Board(state).reference_gaps()` 在完整跑通的 run 上必须返回 `[]`。

## 5. 禁止事项

1. **禁止改老表结构**（`runs`/`events`/`commands` 的列与语义），新能力只能新表 + 新方法。老库必须能直接打开。
2. **禁止跳号**：`seq` 只能 `version+1`。不允许"为了补缺口回填"。缺了就报 `gaps`，让 TRACE 显示不完整。
3. **禁止 unknown 填 0**：`object_version` 没有就是 `None`，不许写 0；`checksum` 算不出就 `None` 并不写库。JSON 里 `None` → `null`，不是 `0`。
4. **禁止把 `received_at` 参与 checksum**（会让每次读都校验失败）。
5. **禁止事件里出现提案正文**：`content_visible: false` 期间 `details` 只允许 `attempt_id/role/model/usage/status`。这条 TEST 会硬查。
6. **禁止在 store 里 import engine / rules / permissions**（`engine` 已经 `from .store import VersionConflict, utcnow`，反向 import 立刻循环）。
7. **禁止 `except: pass`**：SQLite 错误要么带上下文重抛，要么落 `LOGGER`（`logging.getLogger("workflow.store")`）。
8. 禁止改 `utcnow()` 的返回格式（`isoformat(timespec="milliseconds")` 带 `+00:00`，TRACE 与 UI 都在按这个解析）。

## 6. 你必须写的文档

`docs/state-event-dictionary.md`（唯一文档，但必须齐全）：

1. **状态字典**：`state` 全部键、类型、初值、谁写谁读（至少 `id/title/idea/version/created_at/updated_at/stage/node/status/waiting/error/round/max_rounds/support_threshold/artifacts/proposals/claims/stances/objections/gates/attempts/decisions/candidates/proposal_release/seats/budget/open_items/parent_run_id/fork_seq/fork_reason/replay`）。
2. **事件字典**：每个 `type` 一行 —— `type | 触发节点 | 必带 details 键 | parent_id 规则 | related_ids 规则`（29 行，逐行写全）。
3. **字段表**：`seq/id/run_id/type/title/timestamp/received_at/stage/node/parent_id/related_ids/object_id/object_version/input_snapshot_id/checksum/cause/details` 每个字段的"取值规则 + 示例 + 是否可空 + 是否进 checksum"。
4. **版本与序号**：`version ↔ seq` 一一对应、检查点间隔 20、delta 形状、老库兼容读取顺序。
5. **三个 JSON 示例**：`agent.completed`（脱敏）、`gate.checked`（带 related_ids）、`run.forked`（带 parent_run_id）。
6. **迁移说明**：老库直接可用；`events.snapshot` 空串的含义；`receipt()` 的 dict 兼容与废弃时间点。

## 7. 自验收清单

```bash
PY=python   # 兜底：C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
```

- [ ] `$PY -c "from workflow.events import build,validate; e=build(1,'r','run.created','t',stage='S0',node='N01'); print(len(validate(e)), e['id'], e['checksum'][:7])"` → `0 E-1 sha256:`
- [ ] `$PY -c "from workflow.events import EVENT_TYPES; print(len(EVENT_TYPES))"` → `29`
- [ ] `$PY -c "from workflow.store import RunStore; s=RunStore('data/_chk.sqlite3'); print(s.gaps('nope'))"` → `[]`
- [ ] 完整跑通一遍后：`checkpoint_count(run_id) >= 1`、`verify(run_id)["ok"] is True`、`gaps(run_id) == []`
- [ ] 人为删一条事件：`gaps(run_id)` 返回该 seq，`get(run_id, at=该seq)` 返回 `None` 而不是抛异常（历史版本缺失的语义要一致）
- [ ] 事件字段：`$PY -c "..."` 打印 `set(event)` ⊇ `{seq,id,run_id,type,title,timestamp,received_at,stage,node,parent_id,related_ids,object_version,input_snapshot_id,checksum,cause,details}`
- [ ] 老库兼容：用基线 db 文件（或先 `git stash` 生成一份）打开新 store，`list_runs()` 与 `get(at=k)` 都正常
- [ ] `grep -n "except:" workflow/store.py workflow/events.py workflow/blackboard.py` → 无输出
- [ ] `grep -n "import.*engine" workflow/store.py workflow/events.py` → 无输出
- [ ] 脱敏：`$PY -c "..."` 断言 `agent.completed` 事件的 `details` 不含 `proposals`/`summary`/`rationale` 键
- [ ] 幂等：同 command_id 连提两次，`events` 计数不变；换 action 抛 `duplicate_command`
- [ ] `curl -s http://127.0.0.1:8788/api/runs/<id>/gaps` → `{"run_id":"...","gaps":[]}`（不再是 501）
- [ ] `python -m unittest discover -s tests` 全绿
- [ ] `docs/state-event-dictionary.md` 里 29 个 type 与代码 `EVENT_TYPES` 数量一致

## 8. 交接说明

### 你产出、别人消费

| 消费方 | 精确接口 | 字段名 |
| --- | --- | --- |
| **ORCH** | `store.append(state, type, title, details, **receipt)` 全部保留；新增关键字 `parent_id=, related_ids=, object_id=, object_version=, input_snapshot_id=, cause=`。ORCH 必须在并发汇合处传 `parent_id`（指向汇合事件的父） | 返回 event dict；读 `event["seq"]`、`event["id"]` |
| **ORCH** | `events.build` / `events.validate` 可直接用于"派发前先校验"；`store.gaps(run_id)`；`store.receipt(run_id, cmd)` 返回 `Receipt`（`== "advance"` 仍成立） | `receipt["seq"]`、`receipt["event_id"]` |
| **TRACE** | `store.events(run_id, after, through)`、`store.checkpoints_after(run_id, seq)`、`store.gaps(run_id)`、`store.verify(run_id)` | `checkpoints_after` 返回 `[{"seq","checksum","snapshot"}]` |
| **TRACE** | `events.checksum(payload)` 用于回放时比对"重建结果是否与记录一致" | —— |
| **UI** | 通过 `GET /api/runs/{id}/events` 拿到事件；需要 `parent_id`/`related_ids`/`cause` 才能画因果箭头 | 事件顶层字段，见 §2 |
| **TEST** | 直接构造事件断言 `validate([]) == []`；用 `gaps()` 造缺口 | —— |

### 你消费别人的

| 提供方 | 你读什么 | 字段名精确要求 |
| --- | --- | --- |
| **ORCH** | `state["version"]`（int，append 前是"上一版本"，append 后变成本事件 seq） | 必须 `type(...) is int` |
| **ORCH** | `state["stage"]`、`state["node"]`、`state["id"]` | str |
| **ORCH** | 需要 `parent_id` 时由 ORCH 传；你不去猜 | `"E-14"` 形式 |
| **DATA（你自己）** | 事件 type 必须在 `EVENT_TYPES`；ORCH 新增事件类型需先改 CONTRACT，不许私下加 | —— |

**立刻写进 `docs/INTEGRATION-NOTES.md` 的三条**：

```markdown
## [REQ-TO-ORCH] append 新增因果参数
汇合点（`_invoke` 返回后、`_move` 之前）请传 `parent_id=` 指向该波次派发事件的 id，
`related_ids=` 传涉及的 attempt id 列表；`_gate` 处传 `object_id=f"GATE-{gid}"`、`object_version=state["version"]`、
`cause="rule:{gid}"`；`_recover_incomplete_steps` 传 `cause="recovery"`。

## [REQ-TO-ORCH] receipt 变成 dict
`store.receipt()` 现在返回 `Receipt`（dict 子类，`== "advance"` 仍然成立，但 `is not None` 检查照旧可用）。
建议改成：`r = store.receipt(rid, cid); if r: return self.get_run(rid) if r["action"]==action else raise DuplicateCommand`。

## [REQ-TO-TRACE] 你需要的读取面
`store.checkpoints_after(run_id, seq)`、`store.gaps(run_id)`、`store.verify(run_id)`、`events.checksum()` 已就绪。
rebuild 请按"最近检查点 + delta 重放"的方向写，缺口时返回 `{"complete": false, "gaps": [...]}`。
```

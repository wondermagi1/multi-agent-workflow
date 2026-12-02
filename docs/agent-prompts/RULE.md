# RULE · 门禁与权限 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §3 门禁 / §4 权限 / §8 质量门）。
> 建议分支 `feat/gate-rules`。工作量参考：净新增 ≈ 520 行（rules.py 380 + permissions.py 140）。
> 术语严格用：提案 / 观点 / 立场 / 异议 / 门禁 / 签收 / 回放 / 分支重跑。

## 1. 你的身份与单一目标

你是 RULE 模块的唯一负责人。一句话目标：**把六道门禁从图章改造成可解释的真计算，并给出身份-席位-能力矩阵**。你交付两个纯函数库：

- `workflow/rules.py` → `evaluate(gate_id, ctx) -> GateResult`
- `workflow/permissions.py` → `allowed_commands(state, actor)`、`can(actor, capability, state, target)`

你不推进状态机、不写数据库、不碰 HTTP。你的产出必须能被 ORCH 在任意状态快照上调用，且**同一输入永远同一输出**。

## 2. 你只能改这些文件

照 CONTRACT §1 逐个列全，一个不能多：

| 路径 | 说明 |
| --- | --- |
| `workflow/rules.py` | G0–G5 判据、分流矩阵、规则版本。纯函数，无 IO。 |
| `workflow/permissions.py` | 身份/席位/能力矩阵。 |
| `config/gates/*.json` | 规则表版本化数据（与 rules.py 二选一或并用，**必须自洽**）。 |
| `docs/gates.md` | 你的文档（§7）。 |
| `docs/permissions.md` | 你的文档（§7）。 |

**不许动**：`workflow/engine.py`、`workflow/provider.py`、`workflow/store.py`、`workflow/events.py`、`workflow/blackboard.py`、`workflow/replay.py`、`app.py`、`frontend/**`、`tests/**`、`docs/CONTRACT.md`。
**要动别人的文件**：在 `docs/INTEGRATION-NOTES.md` 追加 `## [REQ-TO-ORCH]` / `[REQ-TO-TEST]` / `[REQ-TO-LEAD]` 条目（一条一个诉求，写明字段名、期望行为、验收命令）。文件不存在就创建，只追加你自己的段落。

## 3. 开工前必读

1. `docs/CONTRACT.md` §3 全文（GateResult 字段、六门判据表、分流矩阵）。
2. `docs/CONTRACT.md` §4 全文（Actor 结构、CAPABILITIES 表、越权码）。
3. `workflow/engine.py` 里你要替换的东西，逐行看：
   - `L277-281 _gate(state, gate_id, checks)` —— 现在的 checks 是 `[(label, bool)]`，你要让 ORCH 换成 GateResult。
   - `L347-366 _brief` → **G0 图章**：`[("议题和目标明确", True), ("约束、假设和任务依赖已登记", True)]`。
   - `L517-539 _check_consensus` → G1 半真：`support_count / len(SEATS)`，缺席席位被当反对、分母不变但也不区分缺席，逐条要重算。
   - `L541-554 _plan` → **G2 图章**：`[("范围、路径和资源齐全", True), ("风险及验证方式已说明", True)]`。
   - `L556-595 _evaluate` + `L597-620 _clean_evaluation` → G3 半真：只用聚合 `passed`，没校验三席是否同一方案版本。
   - `L622-648 _requirements` → **G4 图章**：`[("每条需求可追溯且可验收", True)]`。
   - `L650-682 _approve`（N15 分支）→ **G5 图章**：`[("当前版本与范围已确认", True), ("无阻塞项", True)]`。
   - `L650-654 _decision` → `"actor": "本地主持人"` 硬编码，这是无身份模型的证据。
4. `app.py` `L87-98 _actor` 与 `L106-112 /api/actors` —— LEAD 已经在调 `describe_actors()`，**你的签名必须零参数返回 list**，否则线上 500。
5. `workflow/store.py` `L88-128 append` —— 你会从 `state` 里读什么，自己核对字段是否真存在。

## 4. 必做的功能清单

### F1 规则版本与配置装载

```python
RULE_VERSION = "gates-2026.12.02"
GATE_IDS = ("G0", "G1", "G2", "G3", "G4", "G5")

def rule_config() -> dict          # 深拷贝返回，调用方可改不影响下次
def reload_config() -> dict        # 重新读 config/gates/*.json，供测试注入
```

- `config/gates/rules-2026.12.02.json` 至少含：`{"version": RULE_VERSION, "support_threshold": 0.8, "max_rounds": 5, "score_min": 1, "score_max": 5, "gates": {"G1": {"checks": ["G1.proposals", ...]}, ...}}`。
- 文件缺失/JSON 坏 → 用 `DEFAULT_CONFIG` 内联副本，并在返回的 GateResult 里加 `"config_fallback": true`（不要抛异常，门禁不能因为配置丢了就全挂）。
- 自测：`python -c "from workflow.rules import rule_config as r; print(r()['version'])"`；再把 JSON 临时改名跑一次，确认仍能返回且带 `config_fallback`。

### F2 evaluate 契约

```python
def evaluate(gate_id: str, ctx: dict) -> dict
```

`ctx` 由 ORCH 提供，只保证这三把钥匙：`{"state": <完整运行快照>, "rule_config": <rule_config() 结果>, "actor": <Actor 或 None>}`。你**不得**在 ctx 缺失时抛异常，缺 `state` 时返回 `verdict="not_applicable"` + `checks=[]` + `next_actions=["缺少运行快照"]`。

返回（字段名逐字照抄，多一个不许多）：

```json
{
  "id": "G1", "rule_version": "gates-2026.12.02",
  "passed": false, "verdict": "blocked",
  "checks": [{"id": "G1.support", "label": "有效赞同达到 80%", "passed": false,
              "kind": "ratio", "evidence": "support=3/4=0.75 < 0.8", "detail": {"support": 3, "denominator": 4, "threshold": 0.8}}],
  "blocking": ["G1.support"], "next_actions": ["重新获取立场", "补充证据"],
  "computed_at": "2026-12-02T13:45:00.123+00:00",
  "input_version": 16, "gate_id": "G1", "config_fallback": false
}
```

- `verdict` ∈ `passed | blocked | waiting | not_applicable`。`passed == all(checks[].passed)` 且 `blocking == [c["id"] for c in checks if not c["passed"]]`——**这两条是 TEST 的不变量，写死在函数里，不要调用方传**。
- `kind` ∈ `fact | ratio | count | reference | permission`，只用于 UI 分组。
- `input_version = state["version"]`；`computed_at` 用 `datetime.now(timezone.utc).isoformat(timespec="milliseconds")`。
- `rule_version` 用注入的 `ctx["rule_config"]["version"]`，回放旧门禁不会被重算。
- 自测：`python -c "from workflow.rules import evaluate; print(evaluate('G1', {'state': {}, 'rule_config': {}, 'actor': None}))"` 必须不抛。

### F3 六道门的真算（每门 ≥ 契约表所列项，可增不可减）

逐门给出 check id、判据、evidence 句式。**evidence 必须含实际数字或标识**，这是"门禁能解释"的唯一证据。

- **G0 定题**（4 项）
  - `G0.brief`：`brief` 工件存在且 `summary` 非空、`goals` 长度 ≥1。evidence：`brief=A-1 goals=2 constraints=1 assumptions=1`。
  - `G0.constraints`：constraints 允许空数组，但**登记即通过**，evidence 必须写清 `constraints=0（已登记为空）`。
  - `G0.tasks`：任务图非空、`id` 无重复、`depends_on ⊆ id 集合`、无环（用 Kahn 拓扑，自己实现，别 import engine）。evidence：`tasks=4 edges=4 acyclic=true`。
  - `G0.seats`：`state["seats"]` 存在且 `required` 席位 ≥1。evidence：`required=4/4`。
  - `G0.hitl1`：存在 `HITL-1` 的确认记录（`state["decisions"]` 里 `action=="approve"` 且 `request_id=="HITL-1"`）。evidence：`decision=D-1 actor=u-host`。
- **G1 讨论**（6 项）——分母**不缩小**：`denominator = len([s for s in state["seats"] if s["required"]])`。
  - `G1.proposals`：`len(state["proposals"]) == required 席位数` 且 `proposal_release is True`。
  - `G1.candidates`：`len(state["candidates"]) >= 2`。
  - `G1.objections`：无 `status=="open" and blocking is True` 的异议。
  - `G1.stances`：本轮每个 required 席位都有 stance 记录（`stance in {support, conditional, oppose}` 或缺席记录）。**缺席不计为赞同**，在 evidence 里单列 `absent=1`。
  - `G1.support`：`support / denominator >= threshold`，`conditional` 与 `absent` 都不算 support。
  - `G1.rounds`：`state["round"] <= rule_config["max_rounds"]`。
- **G2 方案**（4 项）：字段齐全（`title/scope/approach/resources/risks/validation`）；引用 ≥1 个候选方向（`plan["candidates"]` 里的 id 能在 `state["candidates"]` 找到）；候选可比较 ≥2 且 `approach` 提到保留/放弃理由（长度 ≥40 字并含"保留"或"放弃"，否则 evidence 写明"未说明理由"）；`risks`、`validation` 各 ≥1。
- **G3 评价**（5 项）：三席齐（`len(reviews)==3` 且 role 集合 = `{product,user,technology}`）；**同一方案版本**（`{r["inputs"]["plan_version"]}` 长度必须为 1 且等于当前 plan 工件 version）；`verdict` 与 `passed` 自洽（`passed == verdict and not constraint_violations`）；分数全在 `[score_min, score_max]`；无 open+blocking 异议。
- **G4 规格**（4 项）：条目 ≥1；每条有 `acceptance` 与 `source_id`，且 `source_id` 能在 claim 或 plan 里找到（逐条列出失配 id 到 evidence）；标题无重复（重复时 evidence 给重复标题）；`unresolved` 键**存在**（可为 `[]`，登记即通过）。
- **G5 签收**（5 项）：`confirmation` 存在且 `scope ∈ {all, partial}`；`partial` 时 `scope_items` 非空且 ⊆ 当前需求 id 集合；`confirmation["spec_version"] == 当前 specification 工件 version`（不等就 evidence 写 `spec=REQ@7 confirmation@6`）；无 blocking 异议；确认人具备 host 能力（调 `permissions.can(actor, "signoff_hitl3", state)`）。**未回复/过期回复不算确认**：`decision["decided_at"] > waiting["expires_at"]` 时该 check 判 false 并 `reason_code="expired_reply"`。

### F4 分歧分流矩阵

```python
def route(objection: dict) -> dict
# {"path": "evidence"|"compare"|"human", "closer": ["author","recorder","host"],
#  "requires_reason": bool, "reason_code": "fact_pending_evidence"|"tradeoff_compare"|"value_needs_human"}

def can_close(objection: dict, actor: dict, state: dict) -> bool
```

| type | path | closer | requires_reason |
| --- | --- | --- | --- |
| `fact` | evidence | 提出者本人（`objection["role"]` 对应席位）或 recorder | False |
| `tradeoff` | compare | host | True |
| `value` | human（HITL-2） | host | True |
| `blocking=True` 且未解决 | 一律挡门禁 | 同类型 | 同类型 |

`can_close` 必须调 `permissions.can(actor, "resolve_fact"/"resolve_tradeoff"/"resolve_value", state)`，不能自己判 seat 字符串。自测：构造三个 objection 字典逐个打印 `route()`。

### F5 权限矩阵

```python
DEFAULT_ACTOR = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}
def normalize(actor) -> dict            # str | dict | None → Actor；未知 seat/role 抛 Forbidden
def describe_actors() -> list[dict]     # 零参数！app.py L109 直接调
def allowed_commands(state, actor) -> list[str]
def can(actor, capability, state, target=None) -> bool
def require(actor, capability, state, target=None) -> None   # 越权抛 Forbidden
class Forbidden(Exception):             # .status = 403, .code = "forbidden"
```

- `describe_actors()` 返回 7 个席位的目录：`[{"id":"u-host","name":"主持人","seat":"host","role":"host","capabilities":["approve_hitl1",...]}, ...]`，至少含 host / product / technology / evidence / challenger / recorder / observer。
- `normalize` 接受 `None`（→ `DEFAULT_ACTOR`）、字符串（`"host"` 与 `"u-host"` 都必须能解析 —— **`app.py L23` 现在传的是 `"host"`**）、dict（校验 seat 与 role 在枚举内）。**未知身份不许降级成 host**，直接 403。
- `allowed_commands(state, actor)`：`§5` 不变量 4/5 归你保证——
  - `state["status"] in {"completed","cancelled"}` → `[]`
  - `state.get("replay") is True` → `[]`，且 ORCH 应据此返回 `replay_readonly`
  - 先算该状态的动作集合（与 `engine._allowed` 现有语义一致：ready→`advance/pause/cancel`；waiting_human→`approve/return/pause/cancel`；blocked→`return/pause/cancel` + N08 有 open 非 value 异议时加 `resolve_objection` + N11 未达上限时加 `retry`；failed→`retry/cancel`；paused→`resume/cancel`），再按 `CAPABILITIES[cap].role` 过滤。
  - 映射固定：`advance→advance, retry→retry, pause→pause, resume→resume, approve→approve_hitl1/hitl2 或 signoff_hitl3（按 waiting.id）, return→return, resolve_objection→resolve_fact/tradeoff/value（按异议 type）, cancel→pause`。
  - **新增两条**（ORCH 的 O6 依赖你）：`status == "partial"` → `["signoff_rest","return","pause","cancel"]`；`signoff_rest` 的 capability 用 `signoff_hitl3`（仅 host）。**这两条不实现，部分签收后界面没有任何可点的动作**。
- `can()` 越权时只返回 False，不抛；`require()` 才抛。
- 自测：`python -c "from workflow.permissions import describe_actors as d; print(len(d()))"` → 7。

### F6 越权错误码常量

```python
FORBIDDEN = "forbidden"            # 403
STALE_VERSION = "stale_version"    # 409
DUPLICATE_COMMAND = "duplicate_command"  # 409
REPLAY_READONLY = "replay_readonly"      # 403
TRANSITION_DENIED = "transition_denied"  # 409
```
ORCH/LEAD 只允许引用这些常量，不许再写字面量字符串（在 `[REQ-TO-ORCH]` 里点名要求）。

## 5. 禁止事项

1. **禁止任何 `("xxx", True)` 形式的字面量门禁**，也禁止 `{\"id\": \"G2.x\", \"passed\": True}` 这种图章。TEST 会 `grep -nE '\(\s*\"[^\"]+\"\s*,\s*True\s*\)' workflow/` 并断言 0 命中（在你自己文件上）。
2. **禁止 `unknown ≠ 0` 违规**：缺席席位不能计入 support，但也**不能缩小分母**；没有分数时 `score` 写 `null` 不能写 0；没有 usage 时不能补 0。
3. **禁止 IO**：`rules.py` 不读 sqlite、不写文件、不调模型、不 `import engine`（会循环依赖）、不用 `time.time()` 参与判定（只允许 `computed_at` 打点）。唯一允许的文件读取是 `rule_config()` 读 `config/gates/*.json`。
4. **禁止把判断搬到调用方**：`passed`/`blocking`/`verdict` 三者必须在 `evaluate` 内部自洽，不许让 ORCH 传 `passed` 进来。
5. 禁止在 `permissions.py` 里硬编码任何真实姓名、邮箱、token、QQ 号；身份只有 `u-*` 假 id。
6. 禁止用三席平均分代替逐席 verdict（G3。平均值会让"一席反对两席满分"过关）。
7. 禁止改 `docs/CONTRACT.md`；口径冲突写 `[REQ-TO-LEAD]`。
8. 禁止往 `tests/` 里加自己的用例（TEST 的地盘）。自测用 `python -c` 或 `%TEMP%` 下的临时脚本，正式用例写进 `[REQ-TO-TEST]` 条目。

## 6. 你必须写的文档

### `docs/gates.md`

1. 版本与生效范围（`RULE_VERSION`、配置文件路径、回放旧版本不重算的口径）。
2. 六门 check 总表：`check id | 门 | kind | 判据一句话 | evidence 模板`（6 门共 29 项，逐项列全）。
3. 每门一节的详细判据 + 一个真实 GateResult JSON 片段（含 blocking 与 next_actions）。
4. 理由码表（`reason_code`）：`expired_reply / absent_seat / blocking_objection / version_mismatch / unknown_source / duplicate_title / ratio_below_threshold / plan_not_comparable`。
5. 规则版本变更记录：`gates-2026.12.02` 的变更条目（G0/G2/G4/G5 由图章改为真算），旧版本号保留说明。
6. 与 ORCH 的边界：ctx 字段、`passed/blocking` 自洽约定、`state` 里用到的键清单。

### `docs/permissions.md`

1. Actor 结构与 seat/role 枚举。
2. 能力矩阵表（照抄 CONTRACT §4 的 CAPABILITIES，一行一条）。
3. `allowed_commands` 的推导表：状态 × 可用动作 × 所需能力。
4. 越权码与 HTTP 映射：`forbidden→403`、`stale_version→409`、`duplicate_command→409`、`replay_readonly→403`、`transition_denied→409`。
5. 默认单人本地模式的边界：HTTP 未带身份用 `DEFAULT_ACTOR`，但**不得**把未知身份降级为 host。
6. 演示脚本：三行 curl 演一次 403（见 §7）。

## 7. 自验收清单

```bash
PY=python   # 若无 python，用 C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
```

- [ ] `$PY -c "import workflow.rules as r; print(r.RULE_VERSION, len(r.GATE_IDS))"` → `gates-2026.12.02 6`
- [ ] `$PY -c "from workflow.rules import evaluate; g=evaluate('G1',{'state':{},'rule_config':{},'actor':None}); print(g['verdict'], g['checks'], g['blocking'])"` → `not_applicable [] []`，不抛
- [ ] 用 demo 引擎跑一遍后，把真实 state 喂给 `evaluate`，六门全部返回 `checks` 非空且每条 `evidence` 非空字符串：
      `$PY -c "from workflow.rules import evaluate; ...; [print(g['id'], len(g['checks']), all(c['evidence'] for c in g['checks'])) for g in [...]]"`
- [ ] `grep -nE '\(\s*"[^"]+"\s*,\s*True\s*\)' workflow/rules.py workflow/permissions.py` → 无输出
- [ ] `$PY -c "from workflow.permissions import describe_actors as d; a=d(); print(len(a), a[0]['id'])"` → `7 u-host`
- [ ] `$PY -c "from workflow.permissions import allowed_commands as f; print(f({'status':'completed','node':'DEV-A'}, None))"` → `[]`
- [ ] `$PY -c "from workflow.permissions import allowed_commands as f; print(f({'status':'ready','node':'N01','replay':True}, None))"` → `[]`
- [ ] `$PY -c "from workflow.permissions import allowed_commands as f; print(f({'status':'partial','node':'DEV-A','waiting':{'id':'HITL-3'}}, {'id':'u-host','seat':'host','role':'host'}))"` → 含 `signoff_rest`
- [ ] `$PY -c "from workflow.permissions import can; print(can({'id':'u-p','seat':'product','role':'participant'}, 'signoff_hitl3', {}))"` → `False`
- [ ] 起服务后越权演示 403：
      `curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8788/api/runs/<id>/actions -H "Content-Type: application/json" -H "X-Actor: u-product" -d '{"action":"approve","expected_version":3}'` → `403`（若返回 200 说明 ORCH 没接你的 `allowed_commands`，写 `[REQ-TO-ORCH]`）
- [ ] `config/gates/rules-2026.12.02.json` 临时改名 → `evaluate` 仍返回且 `config_fallback=true`，改回后变 `false`
- [ ] `docs/gates.md` 里 6 门 × 29 条 check id 与代码里的 `CHECKS` 一一对应（用 `python -c` 打印代码侧 id 列表逐行核对）
- [ ] `python -m unittest discover -s tests` 仍全绿（你没有改 tests，回归只确认没炸 import）

## 8. 交接说明

### 你产出、别人消费

| 消费方 | 精确接口 | 字段名 |
| --- | --- | --- |
| **ORCH**（`engine.py`） | `rules.evaluate(gate_id, {"state": state, "rule_config": rules.rule_config(), "actor": actor})`，替换 `_gate` 调用点：`L362`(G0)、`L520`(G1)、`L553`(G2)、`L588`(G3)、`L644`(G4)、`L674`(G5)。结果整体塞进 `state["gates"].append(result)` | 读 `id/passed/verdict/checks/blocking/next_actions/rule_version/input_version`；每 check 读 `id/label/passed/kind/evidence` |
| **ORCH** | `permissions.allowed_commands(state, actor)` 替换 `engine._allowed` 全部逻辑（改为委托，签名 `_allowed(self, state, actor=None)`）；`permissions.require(actor, cap, state)` 在 `command()` 入口调 | 异常 `Forbidden.code == "forbidden"` → ORCH 转 `WorkflowError(..., 403, "forbidden")` |
| **ORCH** | `rules.route(objection)` 决定 N08/N09 去向；`rules.can_close(objection, actor, state)` 决定 `resolve_objection` 是否放行 | 读 `path/closer/requires_reason/reason_code` |
| **TRACE** | 回放时读历史 `gates[]` 原样展示，**不重算**；靠 `rule_version` 区分 | `gates[].rule_version` |
| **UI** | 门禁面板直接渲染 `checks[].evidence` + `blocking[]` + `next_actions[]` | 同上 |
| **TEST** | 夹具里造 state 调 `evaluate`，断言 `passed == all(checks.passed)` 与 `blocking == 未通过 id` | —— |

### 你消费别人的

| 提供方 | 你读什么 | 字段名精确要求 |
| --- | --- | --- |
| **ORCH** | `ctx["state"]` 必须有这些键，缺任何一个你的 check 判 false 而不是抛异常 | `version, status, node, stage, round, max_rounds, support_threshold, seats[], proposals[], proposal_release, claims[], candidates[], stances[], objections[], gates[], artifacts[], decisions[], waiting, budget, open_items` |
| **ORCH** | `state["seats"]` 形状必须逐字如此 | `[{"role":"product","label":"产品与用户","required":true}, ...]` |
| **DATA** | 工件版本号用于 G3/G5 版本比对 | `artifact["version"]`（int，与事件 seq 同源） |
| **ORCH** | HITL-3 确认记录形状（G5 依赖） | `decision = {"id":"D-3","action":"approve","note":...,"timestamp":...,"actor":"u-host","request_id":"HITL-3","scope":"all"|"partial","scope_items":[...],"spec_version":7,"decided_at":"..."}`；`waiting = {"id":"HITL-3","expires_at":"..."}` |

**立刻写进 `docs/INTEGRATION-NOTES.md` 的四条**（不要等收工）：

```markdown
## [REQ-TO-ORCH] 门禁改真算
请把 L362/L520/L553/L588/L644/L674 的 `self._gate(...)` 换成 `rules.evaluate(gid, {"state": state, "rule_config": rules.rule_config(), "actor": actor})`，
并把结果 append 到 `state["gates"]`（保留 `node`/`round` 两个展示字段由 ORCH 补上）。
另外请在 `create_run` 里写 `state["seats"]`（见 RULE.md §8 形状）、`state["budget"]`、`state["open_items"]=[]`。

## [REQ-TO-ORCH] 权限委托
`engine._allowed(state)` 改为 `permissions.allowed_commands(state, actor)`；`command()` 增加 `actor` 参数并 `permissions.require(...)`。

## [REQ-TO-LEAD] /api/actors 形状
`describe_actors()` 零参数返回 7 条目录，`/api/actors` 已按 `{"actors": [...], "default": "host"}` 返回（`app.py` 的 `DEFAULT_ACTOR` 现在是字符串 `"host"`，不是 CONTRACT §4 的 `u-host`）。
我的 `normalize()` 两种都能解析（`"host"` / `"u-host"` / dict / None）。建议 LEAD 二选一：保持 `"host"`，或改成 `"u-host"` 并把 `app.py L23` 的常量一起换 —— 改完通知我，我只需要确认 `normalize` 仍能解析。

## [REQ-TO-TEST] 门禁用例
请为 6 门各写 1 正 1 负用例，重点负例：缺席席位不算 support 且分母不变、G3 三席版本不一致、G5 partial 签收 scope_items 越界、G5 过期回复。
```

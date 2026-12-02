# TEST · 测试与夹具 施工提示词

> 下发对象：单个子 agent。唯一真源 `docs/CONTRACT.md`（§1 所有权 / §5 不变量 / §7 docs/testing.md / §8 质量门）。
> 建议分支 `test/disagreement-gates`。工作量参考：净新增 ≈ 720 行（`tests/support/` 200 + `tests/gates/` 180 + `tests/workflow/` 200 + `tests/contracts/` 140）。
> 你是**唯一能改 `tests/` 的人**，也是"工具只检查别人"的例外——你的夹具本身必须被测到。

## 1. 你的身份与单一目标

你是 TEST 模块的唯一负责人。一句话目标：**把 CONTRACT §5 的 5 条不变量和 §9 的四条轨迹变成可一键回归的用例，并让其他五路在"自己的模块还没到位"时也能用你的夹具自测**。

交付 `tests/support/`（夹具）、`tests/gates/`（TEST-01/02）、`tests/workflow/`（TEST-03/04）、`tests/contracts/`（契约回归）+ `docs/testing.md`。你不改任何产品代码。

## 2. 你只能改这些文件

| 路径 | 说明 |
| --- | --- |
| `tests/support/` | 脚本化 provider、夹具、断言辅助。 |
| `tests/gates/` | TEST-01/02。 |
| `tests/workflow/` | TEST-03/04。 |
| `tests/contracts/` | 契约回归（字段/版本/权限）。 |
| `docs/testing.md` | 19 条场景 × 用例 × 现状矩阵 + 缺口归属。 |

**不许动**：`workflow/**`、`app.py`、`frontend/**`、`config/**`、`scripts/**`、`docs/CONTRACT.md`、`docs/demo.md`、`docs/verification.md`（§4 除外，见 §6）、其他模块的 docs。
**现有 `tests/test_engine.py` / `test_http.py` / `test_provider.py` 也不归你**（它们是 LEAD 的基线，保持不动、保持全绿）。要改它们 → `[REQ-TO-LEAD]`。
**要产品代码配合**：`docs/INTEGRATION-NOTES.md` 追加 `[REQ-TO-ORCH]` / `[REQ-TO-DATA]` / `[REQ-TO-RULE]` / `[REQ-TO-TRACE]` / `[REQ-TO-UI]` / `[REQ-TO-LEAD]`。

## 3. 开工前必读

1. `docs/CONTRACT.md` §5 的 **5 条不变量**（逐条抄下来当断言语料）+ §9 四条轨迹。
2. 基线三个测试文件，看懂现有写法与跑法（**沿用**，别另起一套）：
   - `tests/test_engine.py`（51 行）：`WorkflowEngine(RunStore(Path(folder)/"x.sqlite3"), DemoProvider())` + `tempfile.TemporaryDirectory()`。
   - `tests/test_http.py`（87 行）：`WorkbenchServer(0, engine, "demo", {...})` + `HTTPConnection` + `serve_forever(poll_interval=0.02)`。
   - `tests/test_provider.py`（99 行）：`patch("workflow.provider._open_request", side_effect=...)`。
3. `workflow/provider.py` `L42-45`（`Provider` 协议：`generate(...) -> {"data","model","usage"}`）、`L298-308`（DemoProvider）、`L47-54`（`ProviderError.status/retryable/usage`）。
4. `workflow/engine.py` `L283-333 _invoke`：`ScriptedProvider` 要精确打在它的每个分支上（成功/异常/absent/超时）。
5. `workflow/store.py` `L88-128 append`：你要构造事件与缺口。
6. `scripts/run_tests.py`（LEAD 已写）：`python scripts/run_tests.py gates|workflow|contracts` 按目录前缀筛选 —— **你的目录名必须与它完全一致**，否则筛选失效。

## 4. 必做的功能清单

### F1 `tests/support/scripted.py` —— 脚本化 provider（全组都要用）

```python
class ScriptedProvider:
    """按 (role, kind) 取脚本；用尽后回退到最后一个 / 抛 / 返回 absent。"""
    mode = "scripted"
    model_tiers = {"economy": "scripted-economy", "balanced": "scripted-balanced", "strong": "scripted-strong"}
    def __init__(self, script=None, *, default=None, record=True): ...
    def generate(self, role, instruction, payload, tier): ...
    @property
    def calls(self) -> list[tuple[str, str]]      # [(role, kind)]，按调用顺序
    def count(self, role=None, kind=None) -> int
# 脚本条目四种形态：
# 1) dict  正常返回 {"data": d, "model": ..., "usage": ...}
# 2) {"absent": True, "reason": "..."}  原样作为 data 返回（provider 层缺席）
# 3) Exception 实例（可带 error_class/usage 的 ProviderError）→ 直接 raise
# 4) callable(role, payload) 动态生成
```

- 键查找顺序：`(role, kind)` → `("*", kind)` → `default`；列表按调用次数 pop（用尽后重复最后一个，并在 `calls` 末尾记 `("*reused*", kind)` 便于断言"没重跑"）。
- 必须能**重复调用同一 (role,kind) 得到不同结果**（第 1 次成功、第 2 次 absent）—— 这是测 O4 重试的关键。`_invoke` 用线程池，`calls` 追加要加 `Lock`。自测放在 `tests/support/test_support.py`（见 F5）。

### F2 `tests/support/builders.py` —— 状态与事件构造

```python
def make_engine(case, provider=None) -> WorkflowEngine       # case 是 TestCase，用 case.addCleanup 收尾 tempdir
def make_run(engine, idea="...") -> dict                     # create_run 包装
def run_until(engine, run, *, node=None, status=None, max_steps=30) -> dict
    # 自动 advance/approve 推进到目标节点或状态，返回快照；超步数 raise AssertionError
def feed(engine, run, action, **kw) -> dict                  # command 包装，默认 command_id 自增唯一
def advance_all(engine, run, limit=30) -> dict               # 推进到终态或 blocked
def demo_script() -> dict                                    # 一条完整 demo 路径的脚本字典（四席提案/聚类/质询/评价/需求）
```

- `run_until` 必须处理三种停点：`waiting_human`（按 `waiting.id` 决定 approve/其他）、`blocked`、`failed`，且**不自动绕过门禁**（blocked 就停，让用例自己断言）。
- `feed` 的 `command_id` 默认 `f"c-{n}"`，允许显式传同一个来测幂等。
- 自测：`run_until(..., status="completed")` 在基线代码上能跑完（证明夹具对现有实现有效）。

### F3 `tests/support/assertions.py` —— 断言辅助

```python
class Asserts(unittest.TestCase):
    def assert_events_monotonic(self, run)          # seq 连续 1..N，version 相等
    def assert_no_gaps(self, run)                   # 缺口 = []
    def assert_gate_invariants(self, run)           # 每个 gate.passed==True → blocking==[]
    def assert_release_hidden(self, run)            # proposal_release False 时 proposals==[] 且事件无正文
    def assert_terminal_empty(self, run)            # 终态 allowed_actions==[]
    def assert_no_literal_true_checks(self)         # 扫 workflow/ 下 (\"x\", True) 与等价图章
    def assert_unknown_not_zero(self, value, label) # 断言不是 0 而应是 None/[]
    def assert_event_fields(self, event, required)  # 契约字段齐全
    def assert_readonly(self, client, run_id)       # 回放态写操作被拒
```

- `assert_no_literal_true_checks` 用 `re.findall(r'\(\s*"[^"]+"\s*,\s*True\s*\)', src)`，扫 `workflow/*.py`；命中就失败并**打印文件:行号**。这是把"禁止图章"变成可执行断言的关键。
- 自测：故意在临时字符串里放 `("x", True)`，断言该辅助函数能抓到。

### F4 `tests/gates/` —— TEST-01 / TEST-02

- `test_proposal_independence.py`（TEST-01 上半）：
  - 四席在 `proposals.released` 之前拿不到彼此内容（`agent.completed` 事件 `content_visible is False`、`details` 无正文键）；
  - 事件 `seq(proposals.released)` 大于全部 4 个 `agent.completed`；
  - `proposal_release=False` 时 `state["proposals"] == []`（不变量 1）。
- `test_consensus_threshold.py`（TEST-01 下半）：
  - 用 `ScriptedProvider` 造 3 support + 1 conditional → `support=3/4=0.75 < 0.8` → G1 不通过，`blocking` 含 `G1.support`；
  - **缺席不计赞同且分母不缩小**：1 席 absent + 3 support → `support=3/4`（不是 3/3），G1 仍不通过；
  - 4 support → 通过；把 threshold 调到 0.7 后 3/4 通过（规则版本/配置生效）。
- `test_blocking_objections.py`：
  - open+blocking 的 fact 异议挡住 G1；resolve 后通过；
  - value 异议走 HITL-2（`waiting.id == "HITL-2"`），未裁决前永远 blocked；
  - 非阻塞异议不影响门禁。
- `test_gate_explainability.py`（跨模块硬要求）：
  - 每个 GateResult 的每个 check 都有非空 `evidence` 字符串，且 `evidence` 里至少含一个数字或 `=`；
  - `passed == all(checks[].passed)`；`blocking == [c.id for c in checks if not c.passed]`；
  - G0/G2/G4/G5 **不再是图章**：构造缺字段的 state，对应门必须 `passed is False`（这是专门治"图章"的用例，ORCH/RULE 没落地时会红——**红是对的**，写进 `docs/testing.md` 的"缺口归属"）。

- `test_human_actions.py`（TEST-02）：
  - `expected_version` 过期 → 409 `stale_version`；
  - 同 `command_id` 重复 → 不新增事件，返回原结果（幂等）；换 action 同 id → 409 `duplicate_command`；
  - 越权：product 身份 `approve` → 403 `forbidden`（`allowed_commands` 不含该动作）；
  - `note_required`：`return` 无理由 → 400 `note_required`；
  - 终态后任何 action → 409 `transition_denied`。

### F5 `tests/workflow/` —— TEST-03 / TEST-04

- `test_failures_and_retry.py`（TEST-03）：
  - 一次 `ProviderError(error_class="timeout")` → 事件 `agent.timeout` 且 `attempts[].status == "timeout"`；
  - `{"absent": True}` → `agent.absent` + `status == "absent"`，**不是** `agent.failed`；
  - **重试不重跑已成功席位**：四席中第 3 席首次失败 → retry → `provider.count(role="product", kind="proposal") == 1`（成功席位只调一次），失败席位 2 次；
  - **重试不重复计费**：`usage.billed_calls` 只增失败次数；`usage.reused_calls >= 1`；
  - 断点恢复：手工把 state 的 `status` 置 `running` 并留一个 `attempt.status=="running"`，重开 engine → `step.interrupted` 事件 + `status=="failed"`（对应 `_recover_incomplete_steps`）；
  - 预算：`budget.max_calls=1` → `blocked` + `budget.exceeded` + `allowed_actions == ["return","pause","cancel"]`。
- `test_signoff_and_delivery.py`（TEST-04）：
  - 签收前（N15 之前）**不允许**进入 DEV（`stage != "DEV"`、无 `baseline` 工件）；
  - 签收后才产生 `baseline` 工件，且 `baseline["confirmation"]["note"]` 非空；
  - 部分签收：`scope="partial"` + `scope_items=["REQ-1"]` → `status="partial"`、`allowed_actions` 含 `signoff_rest`；`scope_items` 越界 → 400 `invalid_scope`；
  - 交付一致性：`DEV-T` 与 `DEV-R` 的 `commit_id` 不同 → blocked（O5）；
  - `acceptance` 为空的需求 → `delivery.tested` 的 `passed is False`（治 `bool(item["acceptance"])` 恒真）。
- `test_replay_and_branch.py`（TRACE 的回归，你写）：
  - 回放不产生新事件：`rebuild` 前后 `len(store.events(rid))` 相等；
  - 回放态 `allowed_actions == []`，写操作 403 `replay_readonly`；
  - 缺口：删事件后 `complete:false` 且不抛；
  - 分支：父 `version` 不变、新运行 #1 是 `run.forked`、`fork_seq` 正确、父事件条数不变；
  - `evidence_index`：完整运行 `broken == []`；半成品（只到 S1）不抛且 `requirements == []`、`orphans` 非空。
- `test_support/test_support.py`（**测你自己的夹具**）：
  - `ScriptedProvider` 按序 pop、用尽重复最后一个、`calls` 线程安全；
  - `run_until` 在超步数时 raise 而不是死循环；
  - `assert_no_literal_true_checks` 能抓到构造的违规字符串；
  - 每个 assertions 辅助都各有一个"该失败时必须失败"的负例（用 `assertRaises(AssertionError)` 包住）。

### F6 `tests/contracts/` —— 字段与版本回归

- `test_event_contract.py`：事件必带 §2 全字段；老字段（`seq/type/title/timestamp/stage/node/details`）一个不少；`type` 全在封闭词表内；`checksum` 形如 `sha256:+64hex`；`parent_id` 不指向未来。
- `test_state_contract.py`：`GET /api/runs/{id}` 返回的键集合 ⊇ CONTRACT §5 与 UI 依赖的键（`allowed_actions/events/phases/usage/node_label/replay/work_plan`）；`status` 值在枚举内。
- `test_permissions_contract.py`：`CAPABILITIES` 表与 CONTRACT §4 逐行对齐；越权码是 `forbidden`（不是 403 文本）。
- `test_http_contract.py`：12 个接口逐个打一遍，断言状态码与顶层键；TRACE 未就位时 `/evidence /diff /branch` 返回 501 `not_implemented`（**允许的中间态**，用 `self.skipTest("TRACE 未接入")`，不写 `assert False`）。
- **禁改基线**：三个基线测试文件保持原样并通过；若你的改动让它红了，改你自己的。

## 5. 禁止事项

1. **禁止改 `workflow/**`、`app.py`、`frontend/**`、`scripts/**`** —— 一个字符都不行。发现 bug 写 `[REQ-TO-X]` + 在 `docs/testing.md` 标红，**不许顺手修**。
2. **禁止让测试依赖网络**：全部用 `DemoProvider` / `ScriptedProvider`；网络类测试必须 `patch("workflow.provider._open_request")`（照 `test_provider.py` 的手法）。
3. **禁止用固定路径的 database**：一律 `tempfile.TemporaryDirectory()`；禁止写 `data/` 目录。
4. **禁止"跳过即通过"**：中间态允许 `skipTest`，但必须在 `docs/testing.md` 列为缺口并归属到具体模块。
5. **禁止把断言写成"跑完不报错就算过"**：每条用例至少一个**具体值**断言（数量、字符串、状态名），不许只 `assertIsNotNone`。
6. **禁止 `except: pass`**；测试里的清理用 `addCleanup`。
7. **禁止把未知值当 0**：`usage.total_tokens` 的 `None` 与 `0` 是不同语义，别写 `assertEqual(usage["total_tokens"] or 0, 0)`。
8. **禁止改 `scripts/run_tests.py`**：目录名对齐它即可。
9. **禁止伪造通过**：不许 mock 掉 `engine.command` 去测"状态变化"；要测就测真实路径。

## 6. 你必须写的文档

### `docs/testing.md`（这是全组唯一的"哪条还没做"的台账）

1. **19 条场景矩阵**：`编号 | 场景 | 用例文件::方法 | 现状 | 缺口归属`，现状三档：`绿 / 红（已知缺陷） / skip（接口未接入）`。至少覆盖：
   - 独立提案未公开前互不可见；四席齐备才公开；门禁阈值；阻塞异议；缺席席位；价值裁决；事实补证；权衡比较；
   - 过期版本；命令去重；越权 403；暂停恢复；重试不重跑；预算超限；
   - 需求签收后才进交付；部分签收；交付版本一致；回放只读；分支不覆盖；缺口不完整；证据链完整性。
2. **四条演示轨迹 → 用例映射**：`正常 / 门禁阻塞 / 人工裁决 / 断点恢复` 各对应哪些用例，能否自动跑。
3. **"什么算完成"的定义**：`python -m unittest discover -s tests` 全绿；`python scripts/run_tests.py` 三个分组全绿；红项必须有归属模块与 `[REQ-TO-X]` 编号。
4. **夹具使用说明**：`ScriptedProvider` 的四种脚本条目、`run_until` 的停点、`Asserts` 的九个辅助 —— 给其他五路一段可复制的 5 行示例。
5. **缺口归属表**：每条红项 → 归属模块 → 对应 `docs/INTEGRATION-NOTES.md` 里的条目编号。
6. 追加到 `docs/verification.md` 的 `## 4. 用例矩阵（TEST 维护）`，与本文 §1 保持一致。

## 7. 自验收清单

```bash
PY=python   # 兜底：C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
```

- [ ] `$PY -m unittest discover -s tests` → 基线 9 条仍全绿（你没碰基线文件）
- [ ] 三个分组各自能跑（不是 0 tests）：`tests/gates`、`tests/workflow`、`tests/contracts` 各建 `__init__.py`；`$PY scripts/run_tests.py` 三个分组都执行
- [ ] `$PY -m unittest discover -s tests -v 2>&1 | grep -c "ok$"` → 用例数 ≥ 30
- [ ] 每个 `assert*` 辅助都有"该失败时失败"的负例：`grep -rn "assertRaises(AssertionError)" tests/support/` 非空
- [ ] `$PY -c "from tests.support.scripted import ScriptedProvider"` 可导入
- [ ] 夹具无网络、无固定 db：`grep -rnE "socket|requests|urlopen|data/workflow" tests/support/ tests/gates/ tests/workflow/ tests/contracts/` → 无输出
- [ ] 图章检测真的有效：临时把 `("x", True)` 写进一个被扫到的 .py，`assert_no_literal_true_checks` 必须失败
- [ ] `$PY -m unittest discover -s tests 2>&1 | grep -i "skip"` 的每一条都在 `docs/testing.md` 里有归属
- [ ] `docs/testing.md` 的 19 行矩阵每行都有"用例文件::方法"或"缺口归属"，无空行

## 8. 交接说明

### 你消费别人的（字段名精确）

| 提供方 | 你读什么 | 用途 |
| --- | --- | --- |
| **ORCH** | `WorkflowEngine(store, provider)`、`create_run(title, idea, parent_run_id=None, fork_seq=None, fork_reason=None)`、`command(run_id, action=, expected_version=, note=, objection_id=, command_id=, actor=, scope=, scope_items=)`、`get_run(run_id, at=None)` | 主路径 |
| **ORCH** | 状态新键 `seats[]/budget{}/absent_seats[]/commits[]/usage.reused_calls`；`attempts[].reused_from`；`status=="partial"`；动作 `signoff_rest` | O1–O8 的断言 |
| **ORCH** | provider 返回 `{"absent": True, "reason": ...}`；`ProviderError.error_class ∈ {timeout,connection,invalid_output,rate_limited,provider_error}` | TEST-03 |
| **DATA** | `store.events(run_id, after, through)`、`store.gaps(run_id)`、`store.verify(run_id)`、`store.checkpoints_after(run_id, seq)`、`store.receipt()` | 事件/缺口/幂等断言 |
| **DATA** | 事件字段全集（见 DATA.md §2），尤其 `parent_id/related_ids/checksum/cause/object_version` | 契约回归 |
| **RULE** | `rules.evaluate(gid, ctx)`、`rules.rule_config()`、`permissions.allowed_commands(state, actor)`、`permissions.can(...)`、`permissions.CAPABILITIES`、`permissions.FORBIDDEN` 等常量 | TEST-01/02、契约回归 |
| **TRACE** | `replay.rebuild/diff/branch/evidence_index`、`ReplayUnavailable` | 回放用例 |
| **LEAD** | `app.WorkbenchServer(port, engine, provider_name, model_tiers)`、12 个 HTTP 接口、错误体 `{"error":{"code","message"}}` | HTTP 契约 |

### 你产出、别人消费

| 消费方 | 精确契约 |
| --- | --- |
| **ORCH** | `from tests.support.scripted import ScriptedProvider`；构造 `ScriptedProvider({("product","proposal"): [{...}], ("*","critique"): [...]})`，用 `provider.count(role, kind)` 断言"没有重跑"。这是 O4 唯一可行的验证手段，**ORCH 会依赖它** |
| **ORCH** | `from tests.support.builders import make_engine, make_run, run_until, feed, advance_all, demo_script` |
| **DATA** | `from tests.support.assertions import Asserts`；用 `feed` 造真实事件流后用 `store.gaps()` / `verify()` 断言 |
| **RULE** | 用 `builders` 造出"各种缺字段的 state"喂 `evaluate` 做正负例；用 `Asserts.assert_no_literal_true_checks` 自检 |
| **TRACE** | 用 `advance_all` + 删事件造缺口，再用 `rebuild/diff/evidence_index` 断言 |
| **UI** | DOM 契约（`data-view / data-action / data-event / data-run / data-replay / data-objection / data-filter`）由你写端到端用例来锁定；UI.md 已列同一份清单 |
| **docs/demo.md** | 你的用例名会被 TRACE 引用为"轨迹 X 的自动验证"；**用例类名/方法名一旦定稿就写进 `[REQ-TO-TRACE]` 通知，别改** |

**立刻写进 `docs/INTEGRATION-NOTES.md` 的四条**：

```markdown
## [TEST] 全组可用的夹具
from tests.support.scripted import ScriptedProvider        # 支持 absent / 超时 / 按序 pop / count()
from tests.support.builders import make_engine, run_until, feed, advance_all, demo_script
from tests.support.assertions import Asserts                # 9 个不变量断言
运行：python -m unittest discover -s tests

## [REQ-TO-ORCH] TEST-03/04 依赖的字段（缺一即红）
seats[]{role,label,required}、budget{max_calls,max_tokens,used{}}、absent_seats[]、commits[]{id,base,files,summary}、
attempts[].{status,reused_from,error,usage}、usage.{calls,billed_calls,reused_calls,total_tokens}、
status 含 "partial"、allowed_actions 含 "signoff_rest"、
provider 返回 {"absent": True, "reason": ...}、ProviderError.error_class。

## [REQ-TO-DATA] 事件与新表
事件全字段（含 parent_id/related_ids/checksum/cause/object_version），store.{gaps,verify,checkpoints_after}。

## [REQ-TO-UI] 端到端选择器锁定
用例按 data-view/data-action/data-event/data-run/data-replay/data-objection/data-filter 选择元素，
不要改这些属性名；改则先写 [REQ-TO-TEST]。
```

## 附：用例骨架（`tests/gates/test_consensus_threshold.py`）

```python
class ConsensusThresholdTests(Asserts):
    def test_three_support_one_conditional_blocks_g1(self):
        engine = make_engine(self, ScriptedProvider())
        run = run_until(engine, make_run(engine), node="N11")
        gate = next(g for g in run["gates"] if g["id"] == "G1")
        self.assertIn("G1.support", gate["blocking"])
        self.assertTrue(all(c["evidence"] for c in gate["checks"]))
```

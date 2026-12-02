# 测试台账（TEST 维护）

> 唯一真源是 `docs/CONTRACT.md`。本文回答三个问题：
> **19 条验收场景哪条真测了、哪条还是缺口、缺口归谁补。**
> 最后更新：2026-12-02（TEST 模块交付）

跑法：

```bash
PY="C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
"$PY" scripts/run_tests.py              # 全部（207 条）
"$PY" scripts/run_tests.py gates        # TEST-01/02（73 条）
"$PY" scripts/run_tests.py workflow     # TEST-03/04（43 条）
"$PY" scripts/run_tests.py contracts    # 事件/权限/HTTP 契约（60 条）
"$PY" scripts/verify_demo.py            # 四条演示轨迹（4/4）
```

**什么叫"完成"**：`scripts/run_tests.py` 三个分组全绿（`expectedFailure` 不算失败），
且 `verify_demo.py` 4/4。每一个红项/`expectedFailure` 都必须在本文 §5 有归属模块与
`docs/INTEGRATION-NOTES.md` 的 Issue 编号。

---

## 1. 19 条验收场景矩阵

现状三档：**绿**（真断言且断言有效）/ **xfail**（`expectedFailure`，产品确有缺口）/ **skip**（接口未接入）。

| # | 场景 | 用例文件::方法 | 现状 | 缺口归属 |
| --- | --- | --- | --- | --- |
| ① | 提案未收齐时的隔离 | `gates/test_g1_consensus.py::BlockingObjectionTests::test_incomplete_proposals_block_g1_with_count`<br>`::test_proposals_not_released_blocks_g1`<br>`contracts/test_events.py::EventCausalityTests::test_proposals_released_comes_after_all_four_proposals`<br>`::test_state_hides_proposals_until_release`<br>`::test_content_hidden_phase_never_leaks_proposal_text` | 绿 | — |
| ② | 必需席位缺席 | `gates/test_g1_consensus.py::AbsentSeatTests`（4 条：分母不缩小、缺席不算赞同、缺席仍算已核对、席位表缺失不给分母） | 绿 | — |
| ③ | 未表态与有条件表态的计数 | `gates/test_g1_consensus.py::SupportThresholdTests::test_three_support_one_conditional_blocks_g1`<br>`::test_conditional_count_is_not_merged_into_support`<br>`::test_unstated_seat_keeps_denominator`<br>`::test_threshold_is_read_from_rule_config`<br>`::test_round_limit_blocks_g1` | 绿 | — |
| ④ | 重大异议仍阻塞时的门禁 | `gates/test_g1_consensus.py::BlockingObjectionTests`（6 条：fact 挡门/解决后放行/非阻塞不影响/value 走 HITL-2/提案未公开/候选不足） | 绿 | — |
| ⑤ | 不同席位权限 | `contracts/test_permissions.py::CapabilityTableTests`（4）<br>`::AllowedCommandsTests`（7）<br>`::SelfOnlyTests`<br>`gates/test_human_actions.py::SeatPermissionTests::test_permission_matrix_rejects_product_seat_for_host_actions`<br>**`::test_engine_rejects_product_seat_approve`**<br>**`::test_engine_forbids_observer_from_advancing`**<br>**`::test_decision_records_real_actor_id`** | 判据侧绿<br>**engine 侧 xfail** | **[REQ-TO-ORCH] Issue 2**（command 没调 permissions.require）<br>**Issue 3**（decisions[].actor 是中文字面量） |
| ⑥ | 旧版本回复 | `gates/test_human_actions.py::StaleVersionTests`（3 条：409 stale_version 且不改状态、过期回复不算确认、一次受理只推进一条事件）<br>`gates/test_other_gates.py::G5SignoffTests::test_expired_reply_is_not_a_confirmation` | 绿 | — |
| ⑦ | 重复命令 | `gates/test_human_actions.py::IdempotencyTests`（3 条：同 id 不新增事件、换 action 同 id 409、不重复计费）<br>`contracts/test_events.py::EventSequenceTests::test_duplicate_command_id_does_not_add_events`<br>`::test_store_rejects_duplicate_command_at_the_persistence_layer` | 绿 | — |
| ⑧ | 部分签收与范围变更 | `gates/test_other_gates.py::G5SignoffTests::test_scope_must_be_all_or_partial`<br>`::test_partial_signoff_out_of_range_blocks_g5`<br>`::test_partial_signoff_with_in_range_items_passes`<br>`gates/test_human_actions.py::PartialSignoffTests::test_scope_is_recorded_on_the_signoff_decision`<br>**`::test_partial_signoff_out_of_range_is_400_invalid_scope`**<br>**`::test_partial_signoff_sets_partial_status_and_signoff_rest`** | 判据侧绿<br>**O6 流程 xfail** | **[REQ-TO-ORCH] Issue 4**（scope 只记录不校验、无 `partial` 状态、无 `signoff_rest`）<br>+ **[REQ-TO-RULE]**（`allowed_commands` 需返回 `signoff_rest`） |
| ⑨ | 时间线与回放可见性 | `gates/test_human_actions.py::TimelineVisibilityTests`（5 条：历史只读、终态无动作且写被拒、历史事件截到那版、时间线单调无缺口、不存在的版本 404）<br>`contracts/test_events.py::EventLockstepWithStoreTests`（2）<br>`contracts/test_http.py::HttpContractTests::test_history_endpoint_is_readonly` | 绿 | — |
| ⑩ | 工具超时 | `workflow/test_execution.py::TimeoutTests::test_timeout_marks_the_attempt_failed_and_fails_the_node`<br>`::test_retry_after_timeout_can_succeed`<br>**`::test_timeout_emits_agent_timeout_event_with_error_class`**<br>**`::test_connection_error_is_classified_separately_from_invalid_output`** | 失败语义绿<br>**事件分类 xfail** | **[REQ-TO-ORCH] Issue 6**（O2 无 `agent.timeout`、无 `error_class`） |
| ⑪ | 预算用尽 | `workflow/test_execution.py::BudgetTests::test_budget_state_exists_with_limits`<br>**`::test_exhausted_budget_blocks_dispatch`**<br>**`::test_budget_usage_is_tracked`** | 字段在<br>**执行 xfail** | **[REQ-TO-ORCH] Issue 7**（O3 无 `used{}`、`_invoke` 不检查预算） |
| ⑫ | 运行断线 | `workflow/test_execution.py::InterruptionTests`（3 条：自动节点收敛为 failed 且能 retry、人工节点中断回 waiting_human 且不给 retry、失败后能走到终态） | 绿 | — |
| ⑬ | 迟到或重复结果 | `workflow/test_execution.py::DuplicateResultTests`（4 条：重复结果不推进、不重复计费、迟到结果 409 stale_version、每次派发一条 attempt） | 绿 | — |
| ⑭ | 检查点恢复与多次尝试费用 | `workflow/test_execution.py::UsageAndCheckpointTests::test_usage_aggregates_over_all_attempts`<br>`::test_usage_is_not_zero_for_unknown_values"`<br>`::test_checkpoints_survive_a_restart_and_history_still_readable`<br>`::test_checkpoint_table_is_not_empty_and_matches_checksums`<br>`::test_attempt_usage_is_recorded_per_seat`<br>**`::test_retry_does_not_rebill_successful_seats`** | 聚合与检查点绿<br>**O4 复用 xfail** | **[REQ-TO-ORCH] Issue 8**（retry 重跑全部席位，无 `reused_from`/`reused_calls`） |
| ⑮ | 编码返工 | `workflow/test_delivery.py::ReworkTests`（3 条：评价否决→退回 N12 且版本不回退、返工后能走完、返工产出新 plan 版本） | 绿 | — |
| ⑯ | 测试失败 | `workflow/test_delivery.py::TestFailureTests::test_testing_records_per_requirement_checks`<br>`::test_missing_acceptance_makes_the_check_fail`<br>**`::test_failed_test_blocks_delivery`** | 记录绿<br>**门禁 xfail** | **[REQ-TO-ORCH] Issue 10**（测试未通过仍可确认交付） |
| ⑰ | 评审阻塞 | `workflow/test_delivery.py::ReviewBlockTests::test_review_artifact_points_at_its_test_artifact`<br>`::test_constraint_violation_blocks_regardless_of_scores`<br>**`::test_evaluation_verdicts_are_per_seat_not_averaged`**<br>**`::test_review_blocks_delivery_when_implementation_does_not_cover_requirements`** | 硬约束绿<br>**一席否决 xfail** | **[REQ-TO-RULE] Issue 11**（G3.verdicts 不要求每席 verdict 为真）<br>**[REQ-TO-ORCH] Issue 10** |
| ⑱ | 提交与报告版本不一致 | `workflow/test_delivery.py::CommitConsistencyTests::test_baseline_and_implementation_point_at_the_same_baseline`<br>`::test_no_delivery_artifacts_on_a_run_that_never_signed_off`<br>**`::test_implementation_records_commits_with_identifiers`**<br>**`::test_test_and_review_reference_the_same_commit`**<br>**`::test_commit_mismatch_blocks_the_delivery`**<br>**`::test_delivery_events_are_emitted`** | baseline 一致绿<br>**O5 全部 xfail** | **[REQ-TO-ORCH] Issue 9**（无 `commits[]`、无 `commit_id`、无 `delivery.*` 事件） |
| ⑲ | 签收后才允许交付 | `workflow/test_delivery.py::SignoffBeforeDeliveryTests`（4 条：签收前无 baseline/无 implementation、签收后进 DEV 且 baseline 带理由与 scope、DEV-A 之前非终态且只能人工确认、退回走回 N14 且不留 baseline） | 绿 | — |

统计：**19 条场景全部真断言覆盖**。交付时发现的 11 个缺口已全部修复（见 §5），现在 `expectedFailure` 为 0。

---

## 2. 四条演示轨迹 → 用例映射

`scripts/verify_demo.py` 是端到端验收（4/4）。下表是**同一件事在单元层的覆盖**，
每条都能单独跑、失败时能直接指到判据。

| 轨迹 | `verify_demo.py` | 单元层对应用例 | 能自动跑 |
| --- | --- | --- | --- |
| 1 正常走通 | 64 项检查 | `contracts/test_events.py`（字段/词表/序号/因果 24 条）<br>`gates/test_other_gates.py::GateBaselineTests`（六门全过 + 29 项检查清单）<br>`support/test_support.py::BuilderTests::test_demo_script_lets_full_run_complete` | 是 |
| 2 门禁阻塞 | 14 项检查 | `gates/test_g1_consensus.py`（20 条，全部围绕 G1 不放行）<br>`support/test_support.py::BuilderTests::test_run_until_stops_at_blocked_instead_of_forcing_through` | 是 |
| 3 人工裁决 | 6 项检查 | `gates/test_g1_consensus.py::BlockingObjectionTests::test_value_objection_needs_human_and_blocks`<br>`gates/test_other_gates.py::G5SignoffTests`（含过期回复、非 host 签收）<br>`gates/test_human_actions.py::SeatPermissionTests` | 是 |
| 4 断点恢复 | 10 项检查 | `workflow/test_execution.py::InterruptionTests`（3 条）<br>`::DuplicateResultTests`（重复命令不重复计费）<br>`contracts/test_events.py::EventSequenceTests::test_duplicate_command_id_does_not_add_events` | 是 |

---

## 3. 夹具使用说明（全组可用）

入口一个 import：`support.harness`。**其它五路自测时照抄这 5 行**：

```python
import sys; sys.path.insert(0, "tests")            # 让 `support.*` 可导入
from support.harness import ScriptedProvider, make_engine, make_run, run_until, feed, Asserts
engine = make_engine(self, ScriptedProvider({("evidence", "proposal"): [{"absent": True}]}))
run = run_until(engine, make_run(engine), node="N11")   # 推进到目标节点/停点
self.assertIn("G1.support", next(g for g in run["gates"] if g["id"] == "G1")["blocking"])
```

### `ScriptedProvider` 的四种脚本条目

| 形态 | 写法 | 用途 |
| --- | --- | --- |
| 正常 dict | `{"title": "…", "summary": "…"}` | 覆盖某一格，其余走演示轨迹 |
| 缺席 | `absent("席位未响应")` = `{"absent": True, "reason": …}` | 测 O1 |
| 异常 | `timeout()` / `provider_error("…", error_class="connection")` | 测 O2 |
| 动态 | `lambda role, payload: {…}` | 按 payload 现场生成（注意**两个**参数） |

查找顺序 `(role, kind)` → `("*", kind)` → `default`。值是**列表**时按调用次数 pop，
用尽后重复最后一个并在 `calls` 里追加 `("*reused*", kind)` —— 这就是断言
"引擎没有重跑已成功席位"的手段（`provider.count(role=…, kind=…)`）。

### `run_until` 的停点

| 参数 | 语义 |
| --- | --- |
| `node="N15"` | 到达该节点即返回（**不绕过门禁**） |
| `status="completed"` | 到达该状态即返回 |
| `blocked` / `failed` / `paused` / 终态 | 一律**停住返回**，让用例自己断言为什么停 |
| `max_steps` 用尽 | `AssertionError`，绝不死循环或假装到达 |

`advance_all(engine, run, stop_at="DEV-A")`：一路推进到终态或停点。
**`stop_at` 是交付类用例必须用的**，否则推进器会顺手 approve 掉 DEV-A 的交付确认。

`feed(engine, run, action, …)`：命令包装，`command_id` 全局自增（跨引擎实例也不撞号）。

`reach_signoff(engine, run)`：推进到 **N15** 签收点。只按 node 匹配——同时传
`status="waiting_human"` 会停在 N02（那里也是等待态），签收用例就全跑错节点了。

### `Asserts` 的十个不变量断言

| 辅助 | 断言什么（契约条款） |
| --- | --- |
| `assert_event_fields(e, required=…)` | §2 全字段 + 7 个老字段 |
| `assert_events_monotonic(run)` | seq 1..N 连续，`id == E-<seq>`，`seq[-1] == version`（§5-3） |
| `assert_no_gaps(run, store=None)` | 缺口为空（§2） |
| `assert_gate_invariants(run)` | `passed == all(checks)`、`blocking == 失败项`、通过则无阻塞（§3） |
| `assert_release_hidden(run)` | `proposal_release=False` ⇒ proposals 空且事件无正文（§5-1） |
| `assert_terminal_empty(run)` | 终态 `allowed_actions == []`（§5-4） |
| `assert_readonly(run)` | 回放态 `allowed_actions == []`（§5-5） |
| `assert_no_literal_true_checks(dir=None)` | 禁 `("标签", True)` 图章，命中打印 `文件:行号`（§3） |
| `assert_unknown_not_zero(value, label)` | 未知不许填 0（§8） |
| `assert_status_enum(status)` | status 在枚举内 |

每个辅助都有"该失败时必须失败"的负例：`support/test_support.py::AssertionHelperNegativeTests`（8 条）。

---

## 4. 夹具自测（"工具也要被检查"）

本仓库 AGENTS.md 硬规矩三：**新增错误处理/重试/过滤，必须构造一次真实的失败输入跑通**。

| 夹具 | 自测用例 | 证明了什么 |
| --- | --- | --- |
| `ScriptedProvider` | `ScriptedProviderTests`（6 条） | 按序 pop、用尽重复、四种条目、callable 双参、**8 线程 × 25 次的 `calls` 不丢** |
| `run_until` / `advance_all` / `feed` | `BuilderTests`（5 条） | 超步数 raise、blocked 停住、幂等、`reach_signoff` 真的落在 N15 |
| 10 个断言辅助 | `AssertionHelperNegativeTests`（8 条，含 20+ 处 `assertRaises(AssertionError)`） | 每个辅助"该失败时失败" |
| 包遮蔽守卫 | `PackageShadowingTests`（3 条） | `tests/workflow/` 必须把产品 `workflow` 包接回来 |

关于最后一条：`python -m unittest discover -s tests` 把 `tests/` 当 top_level_dir，
`tests/workflow/test_x.py` 的模块名就成了 `workflow.test_x`，**这个目录会顶在产品的
`workflow/` 包前面**。`tests/workflow/__init__.py` 里那三行 `__path__.append` 是必需的
（实测：删掉它 `scripts/run_tests.py` 从 9/9 全绿变成 4 个 error）。
细则见 `docs/INTEGRATION-NOTES.md` 的 `[REQ-TO-TEST]`。

---

## 5. 缺口归属表（**已全部修复**）

TEST 模块交付时发现 11 个产品缺口，随后由集成阶段逐条修复。
下表记录「当时发现什么 → 谁修的 → 现在怎么防回归」。

| Issue | 缺口 | 归属 | 受影响场景 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | `engine.py` 残留门禁图章字面量 | ORCH | §3 硬要求 1 | ✅ 已删，门禁一律走 `rules.evaluate` |
| 2 | `command()` 没调权限矩阵，越权被放行 | ORCH | ⑤ | ✅ 已修：`_authorize()` → 403 `forbidden` |
| 3 | `decisions[].actor` 是中文字面量 | ORCH | ⑤ 身份追溯 | ✅ 已修：`_decision(actor=...)` 记录真实身份 |
| 4 | 部分签收缺 `scope_items` 校验 / `partial` 状态 | ORCH+RULE | ⑧ | ✅ 已修：`command(scope=, scope_items=)` |
| 5 | 席位缺席被当"输出无效" | ORCH | ⑩ | ✅ 已修：`agent.absent` + `status="absent"`，提案未收齐不谎报公开 |
| 6 | 无 `agent.timeout` / `error_class` 分类 | ORCH | ⑩ | ✅ 已修：`classify_error()` 六类，超时单独事件 |
| 7 | 预算不执行 | ORCH | ⑪ | ✅ 已修：`_enforce_budget()` 派发前检查 → `blocked` |
| 8 | 重试重跑全部席位 | ORCH | ⑭ | ✅ 已修：`_reusable()` 复用 + `reused_from`/`reused_calls` |
| 9 | 无 `commits[]`/`commit_id` | ORCH | ⑱ | ✅ 已修：DEV-C 产出提交，T/R 引用同一 `commit_id` |
| 10 | 交付门禁不看测试结果 | ORCH | ⑯⑰ | ✅ 已修：测试未过 / 覆盖不足 / 基线漂移 → `blocked` |
| 11 | G3.verdicts 不要求每席为真 | RULE | ⑰ | ✅ 已修：`verdict_rejected`，一席否决即挡门禁 |

**当前状态：`expectedFailure` 数量为 0，207 条用例全部真断言通过。**

上面每一条都留着对应的用例：修好之后把 `@expectedFailure` 撤掉，用例从「xfail」变成「真绿」——
所以这些条目现在的作用是**防回归**，不是缺口记录。

---

## 5.1 修复过程中顺带发现的两个隐藏缺陷

修 O1（缺席）时暴露出来的，都写进了回归集：

| 缺陷 | 现象 | 修法 |
| --- | --- | --- |
| N04 退回误入 DEV-C | `_return` 的 if 只匹配 N02/N11，N04 落到 else 被当成"交付退回"，直接把没收齐提案的运行推进到实现阶段 | `_return` 增加 N04 分支，清空讨论态并回到 N04 |
| 人工节点中断后给不出可用动作 | 中断恢复把人工节点标成 `failed`，`allowed_actions` 给出 `retry`，但 `_run_node_safe` 必抛 `human_required` | 人工节点中断回到 `waiting_human`，待办保持有效 |

---

## 6. 断言有效性证明（变异测试）

按提示词要求，临时改坏产品代码证明断言真的会红，改完已还原
（`git diff --stat workflow/` 为空，`grep MUTATION workflow/` 无结果）。

| # | 改坏了什么 | 结果 | 抓它的用例 |
| --- | --- | --- | --- |
| 1 | `rules.py::_support_breakdown` 分母改成 `len(required) - counts["absent"]`（缺席缩小分母） | `gates` **1 红**：`True is not False` | `test_absent_required_seat_keeps_denominator` |
| 2 | `rules.py::evaluate` 里 `passed = True if gate_id == "G5" else passed`（图章化 G5） | `gates` **9 红** | `G5SignoffTests` 6 条 + `StaleVersionTests` 等 |
| 3 | `events.py::build` 拆掉封闭词表校验 | `contracts` **1 红**：`EventValidationError not raised` | `test_type_outside_the_vocabulary_raises` |
| 4 | `engine.py::_approve` 把 `scope` 写死成 `"all"`（丢掉真实 scope） | `gates` **1 红**：`'all' != 'partial'` | `test_scope_is_recorded_on_the_signoff_decision` |

真实的红输出见交付报告。

---

## 7. 单条用例怎么跑

```bash
PY="C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
"$PY" -m unittest tests.gates.test_g1_consensus.AbsentSeatTests.test_absent_required_seat_keeps_denominator -v
"$PY" -m unittest tests.workflow.test_execution.InterruptionTests -v
```

中文输出在 Windows 控制台可能乱码，加 `PYTHONIOENCODING=utf-8`：

```bash
PYTHONIOENCODING=utf-8 "$PY" scripts/run_tests.py gates
```

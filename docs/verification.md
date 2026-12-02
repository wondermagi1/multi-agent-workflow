# 模拟数据与验证清单（作业三 §9）

首版按作业二建议，用一个议题、六个座位、模拟执行器和事件文件验证。本文件列出**验证场景 × 预期可见结果 × 判据**，并注明每项的自动化状态。

---

## 一、模拟数据构成

| 项目 | 内容 |
| --- | --- |
| 议题 | 一条用户输入的需求文本（例如「为小组交付一个能回查每个决定的工作台」） |
| 席位 | 四席：产品与用户 / 技术与可行性 / 证据与资源 / 独立质疑者；另有记录与整合、主持人 |
| 任务图 | N01 生成的 4 个任务（W01–W04），带角色、难度、依赖，无环 |
| 执行器 | `DemoProvider`：本地确定性输出，**不联网、不计费** |
| 事件 | SQLite 中的 `events` 表，一条完整运行约 79 条事件 |
| 用量 | 模拟计数（19 次调用 / 约 1.6 万 tokens），`source=demo`，费用恒为 0 |

**模拟与真实分开保存**：`usage.source` 区分 `demo` / 真实提供方；`billed` 标明是否真实计费。未知值一律写 `null`，**不填 0**。

---

## 二、验证清单（作业三 §9 原文 11 项）

| # | 验证场景 | 预期可见结果 | 判据 | 自动化 |
| --- | --- | --- | --- | --- |
| 1 | 正常走通 | N01–N15、G0–G5 与三类人工记录可追溯，**签收后才发布基线** | 六门全过；签收前无 `baseline` 产物 | ✅ 轨迹1（64 项） |
| 2 | N04 仅收到 3/4 | 显示待到齐座位，**不公开**其他人的独立初稿、不提前汇总 | `proposal_release=false` 时 `proposals=[]`；事件里无提案正文 | ✅ TEST-01 |
| 3 | 同意率达标但有阻塞 | 显示具体异议及 G1 未满足项，**不进入方案阶段** | G1 `passed=false` 且 `blocking` 非空；stage 仍为 S1 | ✅ 轨迹2（14 项） |
| 4 | 缺席或未表态 | 显示未审完，**分母不缩小**，不把缺席计为默认赞同 | `support/required`，分母为必需席位数；`absent` 不计入 support | ✅ TEST-01 |
| 5 | 旧版本人工回复 | 命令被拒绝并展示差异，**阶段不改变**，保留拒绝原因 | `stale_version`(409)；`state.version` 不变 | ✅ 轨迹4（10 项） |
| 6 | 断线重连与重复事件 | 按序号补齐，状态收敛，**计数和用量不重复累计** | `gaps=[]`；`seq` 连续；同 `command_id` 不新增事件 | ✅ TEST-03 + 轨迹4 |
| 7 | 采集缺口或未知费用 | 提示数据不完整，**不伪造**已同步、零成本或通过结论 | `gaps` 非空；`usage.partial=true`；未知写 `null` | ✅ TEST-03 |
| 8 | 测试或评审失败 | 定位提交、用例和意见，修复后产生**新尝试**与复审记录 | DEV-T 失败 → `attempt.status=failed`；重试产生新 `attempt.id` | ⚠️ 部分（见 §四） |
| 9 | 历史回放与分支重跑 | 回放**无外部调用**；重跑有**新运行号**且不覆盖旧签收 | `rebuild` 前后事件数相同；`branch` 父运行 version 不变 | ✅ 实测通过 |
| 10 | 暂停后仍有在途调用 | 显示实际未终止活动及新增消耗，**不虚报瞬时停止** | 暂停不杀在途；`in_flight` 保留真实状态 | ⚠️ 部分（见 §四） |
| 11 | 门禁放行可回查 | 从「当前状态」下钻到「事件、版本、产物」，再回到历史时点 | 每个 check 有 `evidence`；事件有 `parent_id` 链 | ✅ 轨迹1 + 截图 |

---

## 三、自动化验收输出

```
$ python scripts/verify_demo.py
第11组作业三 · 四条演示轨迹验收（4 条）

[通过] 轨迹1 正常走通 —— 64 项检查，0 项失败
[通过] 轨迹2 门禁阻塞 —— 14 项检查，0 项失败
[通过] 轨迹3 人工裁决 —— 6 项检查，0 项失败
[通过] 轨迹4 断点恢复 —— 10 项检查，0 项失败

汇总：4/4 条轨迹通过
```

```
$ python scripts/run_tests.py
用例总数 9 | 失败 0 | 错误 0 | 跳过 0
结论：全部通过
```

---

## 四、能力覆盖现状

交付时列出的缺口已全部补齐，下面是**现在能真实验证**的能力（原表 §二 中带 ⚠️ 的条目已转正）：

| 能力 | 现在怎么验证 | 证据 |
| --- | --- | --- |
| 席位缺席（O1） | provider 返回 `{"absent": true}` → attempt 记 `absent`、事件 `agent.absent`；提案未收齐 → `proposal_release=false`、节点 `blocked`、事件写「提案未收齐，等待 N 席」 | `test_absent_provider_blocks_a_required_node_without_claiming_release` |
| 超时与错误分类（O2） | 超时 → `agent.timeout` + `error_class=timeout`；连接失败 → `agent.failed` + `error_class=connection`；输出破损 → `invalid_output` | `test_timeout_emits_agent_timeout_event_with_error_class` 等 |
| 预算（O3） | 设 `budget.max_calls` → 超限不派发、节点 `blocked`、事件 `budget.exceeded`、只留 `return/pause/cancel` | `test_exhausted_budget_blocks_dispatch` |
| 重试不重复计费（O4） | 一席失败后 retry，只新增 1 次调用（此前是 4 次），三席产物复用并标 `reused_from` | `test_retry_does_not_rebill_successful_seats` |
| 提交标识（O5） | DEV-C 产出 `commits[]`，DEV-T/DEV-R 引用同一 `commit_id`，三个 `delivery.*` 事件都发 | `test_implementation_records_commits_with_identifiers` |
| 交付门禁 | 测试未过 / 评审覆盖不足 / 签收后基线漂移 → 一律 `blocked`，不给 `approve` | `test_failed_test_blocks_delivery` 等 |
| 权限 | 非主持人 `approve` → 403 `forbidden`；观察者不能推进 | `test_engine_rejects_product_seat_approve` |
| 一席否决 | 任一评价席 `verdict=false` → `G3.verdicts` 不通过（`verdict_rejected`） | `test_evaluation_verdicts_are_per_seat_not_averaged` |

## 五、仍未覆盖 / 后续范围

诚实标注，不假装覆盖：

| 项 | 现状 | 原因 |
| --- | --- | --- |
| 接入真实代码仓库执行 | 模拟产物 | 首版范围外；`commit_id` 字段已就位，接 git 即可 |
| 多账号协作 | 单机 | 面向本机单人演示 |
| 真实计费对账 | 估算值 | 演示模式 `billed=false`；接 DeepSeek 后为估算 |

## 六、怎么自己复跑全部验证

```bash
# 1. 单元与契约回归
python scripts/run_tests.py

# 2. 四条演示轨迹
python scripts/verify_demo.py

# 3. 单独跑某条
python scripts/verify_demo.py blocked

# 4. 起可交互的演示服务
python scripts/serve_demo.py
#    按提示打开 http://127.0.0.1:<PORT>/#workflow
```

要求：Python 3.10+，零第三方依赖。

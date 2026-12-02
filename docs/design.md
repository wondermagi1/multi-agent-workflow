# 多智能体软件工程工作台 · 设计文档

工作台把三次作业的产出连成一条可回查的主线。作业一规定怎样发散、质疑、比较和确认需求；作业二用共享黑板、节点与门禁表达流程；作业三在同一份数据上呈现角色、运行记录、异常、人工决定和历史时点。

**使用者选择任意节点，就能定位它需要的输入、实际产生的产物，以及导致下一步的原因。**

---

## 一、主线与人工节点

> **输入是设计规格（Design Spec），不是一句话想法。** 作业三的定位是「相对通用可定制的
> SE workflow，具体项目只是测试案例」——本工作台不生成代码，它把**一段规格如何被拆解、
> 讨论、收敛、签收、实现、验收**的全过程做成可回查的证据链。

| 阶段 | 主要交付 | 关键控制 |
| --- | --- | --- |
| S0 想法提出 | 简报、任务拆解、角色及依赖 | 人工定题（HITL-1）、冻结输入 |
| S1 多体讨论 | 独立提案、观点、质询、立场与异议 | 四路统一公开、分歧分流、收敛门禁 G1 |
| S2 建设方案 | 有来源的方案 | 关联候选方向与讨论结论（G2） |
| S3 多方评价 | 三席独立评分及各自依据 | 同一方案版本，一席否决即挡（G3） |
| S4 需求规格 | 需求条目及验收条件 | 可追溯、可验收、未决项显式登记（G4） |
| S5 需求确认 | 已确认版本、范围与理由 | 人工签收、支持部分签收与补签（G5） |
| 实现与交付 | 模拟代码变更、测试与评审 | 证据绑定同一提交，交付另设验收 |

### 流程可定制（config/workflows）

同一套工作台支持四种流程模板，**按项目类型选不同流程**：

| 模板 | 阶段 | 门禁 | 适用 |
| --- | --- | --- | --- |
| 标准判据型 `standard` | S0–S5 + DEV | 6 道 | 多角色利益冲突、需完整证据链 |
| 轻量快速型 `lean` | S0/S2/S4/S5/DEV | 4 道 | 需求清晰、单人主导、时间紧 |
| 严谨评审型 `rigorous` | S0–S5 + DEV | 6 道 | 高风险、对外交付、需审计 |
| 探索验证型 `explore` | S0/S1/S2/S4 | 4 道 | 只定范围、先不实现 |

模板裁掉的阶段**不执行、不开门禁**；门禁判据会识别「本流程无 S1」而放宽相应检查，
不会拿没发生过的阶段去卡人。轮次上限与赞同阈值也随模板变化。

### 节点与门禁

- **N01–N03** 定题：生成简报与任务图 → 人工确认 → 冻结并派单
- **N04–N11** 讨论：四席独立提案 → 聚类 → 质询 → 反例 → 分歧分流 → 组合修订 → G1
- **N12–N13** 方案与评价：建设方案 → 三席评分
- **N14–N15** 规格与签收
- **DEV-C / DEV-T / DEV-R / DEV-A** 编码、测试、评审、交付验收

### 群体讨论的核心规则

同一份冻结输入。初稿互相隔离，必需提案收齐后统一写入可见范围。聚类保留原提案出处。质询按**事实 / 价值 / 权衡**三类分歧分别处理。仍有阻塞问题时能定位到具体意见与证据。**显式同意与门禁结论分别记录，从不合并。**

---

## 二、门禁：从图章到可解释

作业三的核心要求是「为什么放行或阻塞」必须能回答。本项目把六道门禁全部做成**纯函数逐项判定**（`workflow/rules.py`），每项检查产出：

```json
{
  "id": "G1.support",
  "label": "有效赞同达到 80%",
  "passed": true,
  "kind": "ratio",
  "evidence": "support=4/4=1.00 ≥ 0.8（conditional=0 absent=0 oppose=0）",
  "detail": {"support": 4, "denominator": 4, "threshold": 0.8}
}
```

共 **29 项检查**，逐项带证据：

| 门 | 检查项 |
| --- | --- |
| G0 定题 | brief / constraints / tasks / seats / hitl1 |
| G1 讨论 | proposals / candidates / objections / stances / support / rounds |
| G2 方案 | fields / candidates / comparability / risks_validation |
| G3 评价 | reviews / plan_version / verdicts / scores / objections |
| G4 规格 | items / traceability / titles / unresolved |
| G5 签收 | confirmation / scope_items / spec_version / signer_permission / objections |

**关键判据**（完整版见 [gates.md](gates.md)）：

- **赞同分母固定为必需席位数**。缺席、有条件赞同、未表态**都不算赞同**，也**不缩小分母**。这条是「不被数字掩盖」的实质。
- **有条件赞同**在条件被明确解决并重新表态前，不计入有效赞同。
- G3 校验三席**评的是同一个方案版本**，避免把不同版本的结论拼成「已通过」。
- G5 比对人确认的**规格版本**与当前版本，过期回复一律拒绝。

---

## 三、事件模型：因果不靠时间戳

每条事件 16 个字段，见 [state-event-dictionary.md](state-event-dictionary.md)。要点：

| 设计 | 理由 |
| --- | --- |
| `seq` 单调连续，等于 `state.version` | 断线可续读，缺口可检测（`store.gaps()`） |
| `parent_id` + `related_ids` + `cause` | 跨并行节点的因果**不靠时间戳先后推断** |
| 检查点 + 增量（delta） | 不再每个事件存全量快照；体积从约 1.2MB 降到约 30KB |
| `checksum`（排除 `received_at`） | 事件内容可验，不影响同一事实的重复接收 |
| 封闭 type 词表（29 种） | 新增类型必须先改契约，防止事件语义漂移 |
| `content_visible: false` | 初稿隔离期间，事件里**不出现提案正文** |

实测：一条完整运行 79 条事件，其中 77 条带 `parent_id`，78 条带 `cause`（只有 `run.created` 是根）。

---

## 四、权限：身份决定可用动作

七类身份（`u-host` / 四席 / 记录 / 观察者），能力矩阵见 [permissions.md](permissions.md)。

- 默认单人本地模式：缺省身份是主持人，但**接口接受显式声明**（`X-Actor` 头或 `actor` 字段）。
- 越权返回 **403 `forbidden`**，与 `stale_version`(409)、`duplicate_command`(409) 明确区分。
- **回放态任何写操作一律拒绝**（`replay_readonly`）。
- 未知身份**不降级为主持人**，直接拒绝。

---

## 五、从界面追到记录

| 使用者的问题 | 界面入口 | 落到哪条记录 |
| --- | --- | --- |
| 现在走到哪一步？ | 工作流总览的阶段轨迹 + **执行时间线** | 快照的 `stage`/`node`/`status` |
| 任务怎么拆的、谁依赖谁？ | **任务依赖图**（SVG DAG） | `work_plan` 的 `depends_on` |
| 为什么卡住了？ | **门禁总览**（逐道进度条）+ 逐项证据 | `gate.checked` 事件的 `details.gate` |
| 谁赞同谁反对？ | 立场矩阵 | `stances` + `review_round` 产物 |
| 这条决定依据哪一版？ | 事件详情的 before/after | `parent_id` 链 + 快照版本 |
| 当时到底长什么样？ | 「回放至此」 | `GET /history?seq=N` 只读快照 |
| 这个交付对应哪条需求？ | 需求与交付的追溯 | `/evidence` 证据索引 |
| 这条运行用的是哪套流程？ | 标题栏「流程 xxx」标签 + 跳过的阶段置灰 | `state.workflow` |

---

## 六、HTTP 入口

| 路径 | 用途 |
| --- | --- |
| `GET /api/info` | 当前模型模式与档位 |
| `GET /api/workflows` | **流程模板目录**（四套可定制流程） |
| `GET /api/actors` | 身份与席位目录 |
| `GET /api/runs` | 运行列表 |
| `POST /api/runs` | 建运行（`title`、`idea`、`template`） |
| `GET /api/runs/{id}` | 当前快照（含门禁、立场、异议、产物、事件） |
| `POST /api/runs/{id}/actions` | 执行操作（`action`、`expected_version`、`note`、`objection_id`、`command_id`、`actor`、`scope`、`scope_items`） |
| `GET /api/runs/{id}/events?after=N` | 增量拉取（带 `gaps`） |
| `GET /api/runs/{id}/gaps` | 缺口检测 |
| `GET /api/runs/{id}/history?seq=N` | 只读历史快照 |
| `GET /api/runs/{id}/workflow?seq=N` | 导出编排任务图 |
| `GET /api/runs/{id}/evidence` | 证据索引（需求→…→签收） |
| `GET /api/runs/{id}/diff?a=&b=` | 两个版本的差异 |
| `POST /api/runs/{id}/branch` | 分支重跑（新运行，不覆盖原轨迹） |

---

## 七、六个工作包

| 成员 | 分支 | 任务 | 模块入口 |
| --- | --- | --- | --- |
| 俞哲（0215） | `feat/gate-rules` | RULE-01~04 门禁规则、人工表单、分歧分流、签收范围 | `workflow/rules.py`、`permissions.py`、`config/gates/` |
| 舒鸿 | `feat/workbench` | UI-01~04 任务字段、过程工作台、前端交互、四张效果图 | `frontend/`、`docs/screenshots/` |
| 郭希冉 | `feat/blackboard-events` | DATA-01~04 黑板对象、事件契约、快照与增量、版本基线 | `workflow/events.py`、`store.py`、`blackboard.py` |
| 张跃威 | `feat/orchestrator` | ORCH-01~04 状态机、并行汇合、执行控制、用量 | `workflow/engine.py`、`provider.py` |
| 俞哲（0217） | `feat/evidence-replay` | TRACE-01~04 证据关联、历史回放、交付追溯、演示材料 | `workflow/replay.py`、`docs/demo.md` |
| 周凌锐 | `test/disagreement-gates` | TEST-01~04 分歧、异常、权限、门禁回归 | `tests/`、`docs/testing.md` |

---

## 八、验证方式

```bash
python scripts/run_tests.py      # 单元与契约回归
python scripts/verify_demo.py    # 四条演示轨迹端到端验收
```

**验收裁决不看界面美观，看三件事**：

1. **门禁能解释** —— 每个检查项都有 `evidence`，能说出实际数字与判据。
2. **事件与界面一致** —— 序号连续，界面状态与事件流对得上，`passed == all(checks[].passed)`。
3. **重复与断线处理正确** —— 幂等去重、旧版本拒绝、重启后可恢复、失败后给出的动作真的可用。

---

## 九、边界

- 面向**本机单人**课堂演示，服务只监听 `127.0.0.1`。
- 编码 / 测试 / 评审使用**模拟产物**；接入真实代码仓库执行是后续范围。
- 演示模式的用量是**模拟计数**，不代表真实计费；接入 DeepSeek 后费用为估算值，与账单分开记录。
- 历史回放可重建**记录**，但不等于重新生成会得到相同文本 —— 模型输出本身不确定。

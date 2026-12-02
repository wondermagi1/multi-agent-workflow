# 第 11 组 · 多智能体软件工程工作台（作业三）

一个**本地单机**的多智能体软件工程工作台。输入一段需求，工作台组织四席独立提案、聚类、质询与分歧分流，经收敛门禁后推进建设方案、多方评价、需求规格与人工签收，再进入编码、测试、评审。

**每一次派发、门禁判定、失败、恢复与版本变更都能从界面回查。**

本仓库是作业三「可观测性执行框架」的完整实现，承接作业一的讨论流程与作业二的编排器设计。

---

## 快速开始

需要 Python 3.10 或更高版本，**零第三方依赖**。

```bash
python app.py
```

打开 <http://127.0.0.1:8765>。默认使用本地演示模型，无需 API 密钥。

```bash
python app.py --port 8788 --db data/workflow.sqlite3
```

### 一分钟看效果

```bash
python scripts/serve_demo.py
```

会自动建一条运行并推进到实现阶段，然后打印端口。打开对应的四个视图即可看到完整工作台（端口以终端输出为准）。

## 接入 DeepSeek（可选）

```powershell
$env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'DeepSeek API Key' -AsSecureString)).Password
try { python app.py --provider deepseek } finally { Remove-Item Env:DEEPSEEK_API_KEY }
```

`DEEPSEEK_FAST_MODEL` 默认 `deepseek-flash`，`DEEPSEEK_REASONING_MODEL` 默认 `deepseek-v4-pro`。模型按节点难度由后端选择；**放行与否始终由编排规则判定，不由模型决定**。用量与估算费用记录在工作台，区分模拟 / 估算 / 已结算。

## 验证

```bash
# 单元与契约回归
python scripts/run_tests.py

# 四条演示轨迹的端到端验收（正常 / 门禁阻塞 / 人工裁决 / 断点恢复）
python scripts/verify_demo.py
```

`scripts/verify_demo.py` 是本项目的**验收裁决点**。它不检查界面好不好看，只检查三件事：

1. **门禁能解释** —— 每个检查项都有 `evidence`，能说出实际数字与判据
2. **事件与界面一致** —— 序号连续、状态与事件流对得上、`passed == all(checks[].passed)`
3. **重复与断线处理正确** —— 幂等去重、旧版本拒绝、重启可恢复、失败后给出的动作真的可用

## 目录

| 路径 | 职责 |
| --- | --- |
| `app.py` | 本机 HTTP 入口与 JSON API |
| `workflow/rules.py` | **门禁规则** G0–G5 的逐项判定（纯函数，29 项检查） |
| `workflow/permissions.py` | **身份 / 席位 / 能力矩阵** |
| `workflow/events.py` | **事件契约**：16 字段、序号、幂等、校验 |
| `workflow/store.py` | SQLite 持久化、检查点 + 增量、缺口检测 |
| `workflow/blackboard.py` | **黑板对象字典**与版本关系 |
| `workflow/engine.py` | 状态机、派发、汇合、命令校验、因果链 |
| `workflow/provider.py` | 模型适配（演示 / DeepSeek） |
| `workflow/replay.py` | 历史重建、版本差异、分支重跑、证据索引 |
| `frontend/` | 工作流总览、群体讨论、运行记录、需求与交付 |
| `config/gates/` | 版本化门禁规则表 |
| `tests/` | 契约回归、门禁回归、工作流回归 |
| `scripts/` | 测试入口、演示轨迹验收、演示服务 |
| `docs/` | 设计、契约、状态与事件字典、权限、测试矩阵、演示脚本 |

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/CONTRACT.md](docs/CONTRACT.md) | **接口契约（唯一真源）**：事件、门禁、权限、编排、回放 |
| [docs/design.md](docs/design.md) | 总体设计：主线、门禁、事件模型、权限、追踪路径 |
| [docs/state-event-dictionary.md](docs/state-event-dictionary.md) | 状态与事件字典（字段/类型/示例/版本） |
| [docs/gates.md](docs/gates.md) | G0–G5 判据表与理由码 |
| [docs/permissions.md](docs/permissions.md) | 交互权限规则 |
| [docs/testing.md](docs/testing.md) | 19 条场景 × 用例 × 现状矩阵 |
| [docs/demo.md](docs/demo.md) | 四条演示轨迹的操作步骤 |
| [docs/verification.md](docs/verification.md) | 模拟数据与验证清单 |
| [docs/screenshots/](docs/screenshots/) | 四张前端效果图（对应图 8–11） |

## 分工

六个工作包对应六位成员，见 [docs/design.md](docs/design.md) 第七节。

```bash
git log --oneline           # 提交历史
```

## 边界

- 面向本机单人课堂演示，服务只监听 `127.0.0.1`。
- 编码 / 测试 / 评审使用**模拟产物**；接入真实代码仓库执行是后续范围。
- 演示模式的用量是**模拟计数**，不代表真实计费。
- 历史回放能重建记录，但不保证重新生成会得到相同文本。

# 四条演示轨迹（作业三 §9）

本文件说明怎样**亲手**走完作业三要求的四条轨迹。每条都能在界面上逐步看到结果。

前提：`python app.py`，浏览器打开 <http://127.0.0.1:8765>。

> 自动化版本：`python scripts/verify_demo.py` 会跑下面四条，共 94 项检查。本文件是**人工演示**脚本。

---

## 轨迹 1：正常走通（N01 → N15 → DEV-A）

**证明什么**：六阶段 + 实现交付能连贯推进；**签收之后才发布基线**；全程可回查。

| 步 | 界面操作 | 应看到 |
| --- | --- | --- |
| 1 | 点「新建运行」，输入议题（例如「为小组交付一个能回查每个决定的工作台」） | 进入 N01，自动生成简报与任务图 |
| 2 | 工作流视图 →「推进下一步」 | 简报产出，停在 **N02 等待人工** |
| 3 | 「确认当前事项」，填理由 | 进入 S1，**G0 面板出现且逐项有证据** |
| 4 | 连续「推进下一步」 | N04 四席提案 → N05 归类 → N06 质询 → N07 反例 → N08 分流 |
| 5 | 若出现 N09「价值取舍待处理」 | 这是 HITL-2，按轨迹 3 处理 |
| 6 | 继续推进到 N10 / N11 | **G1 面板展开，6 项检查逐条带 evidence** |
| 7 | N12 方案 → N13 评价 | G2、G3 分别展开 |
| 8 | N14 规格 → N15 | **G4 通过，停在 N15 等待签收** |
| 9 | 点「确认当前事项」 | **G5 通过后才生成 `baseline` 产物** |
| 10 | DEV-C → DEV-T → DEV-R → DEV-A | 编码 / 测试 / 评审 / 交付验收 |

**核对点**

- 第 8 步停在 N15 时，产物列表里**不应有** `baseline`，界面也不给「推进」按钮。
- 第 9 步之后，`baseline` 出现，且 `confirmation` 里写着签收人与 `scope`。
- 运行记录视图里，74+ 条事件序号**连续无跳号**。

---

## 轨迹 2：门禁阻塞（G1 不放行）

**证明什么**：门禁真的会拦；理由具体到**哪一项、差多少**；不进下一阶段。

**怎么造出来**：让质疑席始终「有条件赞同」。命令行方式：

```python
# tmp/make_blocked.py
import sys, tempfile
from pathlib import Path
sys.path.insert(0, '.')
from workflow.engine import WorkflowEngine
from workflow.provider import DemoProvider
from workflow.store import RunStore

class Conditional(DemoProvider):
    def generate(self, role, instruction, payload, tier):
        r = super().generate(role, instruction, payload, tier)
        if payload.get("kind") == "critique" and role == "challenger":
            r["data"]["stance"] = "conditional"
        return r

d = tempfile.mkdtemp()
e = WorkflowEngine(RunStore(Path(d) / "db.sqlite3"), Conditional())
run = e.create_run("阻塞演示", "设计一个可追溯的协作工作台")
for _ in range(25):
    if not run["allowed_actions"]:
        break
    act = "approve" if run["status"] == "waiting_human" else "advance"
    run = e.command(run["id"], act, run["version"], note="演示")
print(run["id"], run["stage"], run["status"])
```

把打印出来的运行编号粘到界面上打开。

**应看到**

- G1 面板：`G1.support` 判为**未通过**，证据形如
  `support=3/4=0.75 < 0.8（conditional=1 absent=0 oppose=0）`
- `blocking` 列出 `G1.support`
- `next_actions` 给出下一步建议
- **阶段仍是 S1**，产物里**没有** `plan`（建设方案）

**核对点**：有条件赞同**没有被算成赞同**；分母仍是 4，没有因为一个人“有条件”就缩成 3。

---

## 轨迹 3：人工裁决（HITL-2 价值取舍）

**证明什么**：价值类分歧必须人工裁；裁决要写理由；裁决后重新取立场再收敛。

| 步 | 操作 | 应看到 |
| --- | --- | --- |
| 1 | 正常推进到 N09 | 页面提示「价值取舍待处理」，绑定了具体异议编号 |
| 2 | 直接点确认、**理由留空** | **被拒绝**（提示需要填写处理依据） |
| 3 | 填写理由，例如「优先保障核心交付，扩展能力暂缓」 | 异议状态转为「已处理」，记录 `decision_id` |
| 4 | 继续推进 | 回到 N06 **重新获取各席位立场**（不是直接跳走） |
| 5 | 走到 N11 | G1 用**新一轮**立场重新判定 |

**核对点**

- 空的裁决理由**必须被拒**（`note_required`）。
- 裁决后进入的是「重新取立场」，而不是直接放行。
- 异议详情里能看到 `resolution` 与 `decision_id`。

---

## 轨迹 4：断点恢复

**证明什么**：断线不会让运行卡死；重复提交不重复计费；**恢复后给出的动作真的能点**。

### 4a 旧版本拒绝

在界面上停留一会儿（另一个标签页已经推进过），然后点任意操作 → 应提示「快照版本已变化，请刷新」并拒绝。

命令行等价：

```python
engine.command(run_id, "pause", expected_version=run["version"] - 1, note="旧版本")
# 期望 WorkflowError code == "stale_version"
```

### 4b 重复命令幂等

```python
a = engine.command(rid, "pause", v, note="暂停", command_id="dup-1")
b = engine.command(rid, "pause", v, note="暂停", command_id="dup-1")   # 同号同动作
# 期望 b["version"] == a["version"]，不新增事件
engine.command(rid, "resume", v, command_id="dup-1")                    # 同号异动作
# 期望 WorkflowError code == "duplicate_command"
```

### 4c 进程中断后重启

| 步 | 操作 | 应看到 |
| --- | --- | --- |
| 1 | 推进到某个节点，`Ctrl+C` 杀掉服务 | —— |
| 2 | 重新 `python app.py` | 打开同一条运行 |
| 3 | 查看状态 | **不会卡在「进行中」**：非人工节点转为「失败」并记 `step.interrupted`；**人工节点回到「等待人工」**，待办仍然有效 |
| 4 | 点可用动作 | 失败节点可「重新尝试」；人工节点只能「确认 / 退回」——**不会给出点了就报错的按钮** |

**核对点**

- 重启后**绝不允许**停在 `running`。
- 人工节点中断后**不能**标成「失败」——它没有“重跑”语义，标错了会给出点不动的按钮。
- 已经成功完成的节点不会被重放。

---

## 附：这些轨迹为什么能自动验收

`scripts/verify_demo.py` 对每条轨迹都做**行为断言**而非截图比对：

| 轨迹 | 关键断言 | 本次结果 |
| --- | --- | --- |
| 正常 | 六门全过；通过的门禁 `blocking` 必为空；每项检查有 `evidence`；事件序号连续；终态无可操作项；签收前无 baseline | 64 项 |
| 阻塞 | G1 必不通过；`G1.support` 必未通过；有效赞同 ≤ 3；阶段不进 S2；无 plan 产物 | 14 项 |
| 裁决 | 空理由被拒；裁决后版本前进；有已关闭异议 | 6 项 |
| 恢复 | 旧版本报 `stale_version`；重复命令幂等；同号异动作报 `duplicate_command`；重启不停在 running；**给出的动作真的可用**；用量区分计费 | 10 项 |

**共 94 项检查，全部通过。**

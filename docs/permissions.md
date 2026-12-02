# 身份 · 席位 · 能力矩阵（RULE-02 / 契约 §4）

> 唯一真源是 `docs/CONTRACT.md` §4。本文档是实现说明：枚举、矩阵、推导表、越权码。
> 代码：`workflow/permissions.py`。

---

## 1. Actor 结构与枚举

```python
Actor = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 稳定假 id，`u-*` 形式。**不含任何真实姓名/邮箱/token/QQ 号** |
| `name` | str | 展示名（席位名） |
| `seat` | str | 席位，见下表 |
| `role` | str | 角色，见下表 |

### seat 枚举（7 个）

| seat | 展示名 | 说明 |
| --- | --- | --- |
| `product` | 产品与用户 | 参与席位：可提案、可质询 |
| `technology` | 技术与可行性 | 参与席位 |
| `evidence` | 证据与资源 | 参与席位 |
| `challenger` | 独立质疑者 | 参与席位 |
| `recorder` | 记录与整合 | 参与席位（不提案，负责归纳，可关闭 fact 异议） |
| `host` | 主持人 | 唯一可做价值裁决与签收的席位 |
| `observer` | 观察者 | 只读 |

### role 枚举（4 个）

| role | 展示名 | 说明 |
| --- | --- | --- |
| `participant` | 参与者 | 可提案、质询、关闭 fact 异议、读 |
| `host` | 主持人 | 全权（除只读以外都有） |
| `operator` | 值班操作员 | 可推进/暂停/恢复/重试，不能签收、不能裁决 |
| `observer` | 只读观察者 | 只能 `read` |

### 目录（`describe_actors()` 返回）

| id | name | seat | role |
| --- | --- | --- | --- |
| `u-host` | 主持人 | host | host |
| `u-product` | 产品与用户 | product | participant |
| `u-technology` | 技术与可行性 | technology | participant |
| `u-evidence` | 证据与资源 | evidence | participant |
| `u-challenger` | 独立质疑者 | challenger | participant |
| `u-recorder` | 记录与整合 | recorder | participant |
| `u-observer` | 观察者 | observer | observer |

`DEFAULT_ACTOR = {"id": "u-host", "name": "主持人", "seat": "host", "role": "host"}`

```bash
python -c "from workflow.permissions import describe_actors as d; a=d(); print(len(a), a[0]['id'])"
# → 7 u-host
```

---

## 2. 能力矩阵（照抄契约 §4）

| capability | 允许的 seat | 允许的 role | self_only |
| --- | --- | --- | --- |
| `submit_proposal` | product, technology, evidence, challenger | — | ✅ |
| `critique` | product, technology, evidence, challenger | — | ✅ |
| `resolve_fact` | — | participant, host | — |
| `resolve_tradeoff` | — | host | — |
| `resolve_value` | — | host | — |
| `approve_hitl1` | — | host | — |
| `approve_hitl2` | — | host | — |
| `signoff_hitl3` | — | host | — |
| `return` | — | host | — |
| `pause` | — | host, operator | — |
| `resume` | — | host, operator | — |
| `retry` | — | host, operator | — |
| `advance` | — | host, operator | — |
| `read` | — | participant, host, operator, observer | — |
| `approve_delivery` | — | host | — |

> 最后一条 `approve_delivery` 是**契约 §4 之外唯一新增**的能力：`DEV-A`「确认原型交付」是人工节点（`waiting.id == "DELIVERY"`），原表没有对应能力，不补就会让交付确认落进"无能力可用"。已写 `[REQ-TO-LEAD]` 请契约补登。

`self_only=True` 的含义：只能对自己的席位动手。`can(actor, "submit_proposal", state, target=其他席位)` 会返回 False。

```bash
python -c "from workflow.permissions import describe_permissions as d; [print(r) for r in d()]"
```

---

## 3. `allowed_commands` 推导表

`allowed_commands(state, actor=None, target=None) -> list[str]`

**顺序**：先算状态允许的动作集合，再按 `CAPABILITIES` 过滤，最后去重保序。

### 第一层：状态 × 节点 → 候选动作（与 `engine._allowed` 语义一致）

| status | 节点 | 候选动作 |
| --- | --- | --- |
| `completed` / `cancelled` | 任意 | `[]`（终态） |
| `running` | 任意 | `[]` |
| `replay=True` | 任意 | `[]`（只读） |
| `paused` | 任意 | `resume, cancel` |
| `failed` | 任意 | `retry, cancel` |
| `waiting_human` | 任意 | `approve, return, pause, cancel` |
| `blocked` | `N08` 且有 open 非 value 异议 | `resolve_objection, return, pause, cancel` |
| `blocked` | `N11` 且 `round < max_rounds` | `retry, return, pause, cancel` |
| `blocked` | 其它 | `return, pause, cancel` |
| `ready` | 任意 | `advance, pause, cancel` |

### 第二层：动作 → 所需能力

| 动作 | 所需能力 | 备注 |
| --- | --- | --- |
| `advance` | `advance` | host / operator |
| `retry` | `retry` | host / operator |
| `pause` | `pause` | host / operator |
| `resume` | `resume` | host / operator |
| `cancel` | `pause` | 复用，避免再造一个能力 |
| `return` | `return` | 仅 host |
| `approve` | 看 `waiting.id`：`HITL-1→approve_hitl1`、`HITL-2→approve_hitl2`、`HITL-3→signoff_hitl3`、`DELIVERY→approve_delivery` | 未知 `waiting.id` → 空能力 → 谁都做不了 |
| `resolve_objection` | 看异议 type：`fact→resolve_fact`、`tradeoff→resolve_tradeoff`、`value→resolve_value`；多个异议时为并集（任一即可） | 不按 type 判死的旧逻辑已废弃 |

### 实测

```
allowed_commands(u-host, ready)            → ['advance', 'pause', 'cancel']
allowed_commands(u-product, ready)         → []          # 参与席位不能推进流程
allowed_commands(u-host, completed)        → []          # 终态
allowed_commands(u-product, waiting_human) → []          # 不能签收
allowed_commands({'replay': True, ...})    → []          # 回放只读
allowed_commands(state, 'nobody')          → []          # 未知身份不降级
```

---

## 4. 越权码与 HTTP 映射

```python
FORBIDDEN = "forbidden"                    # 403
STALE_VERSION = "stale_version"            # 409
DUPLICATE_COMMAND = "duplicate_command"    # 409
REPLAY_READONLY = "replay_readonly"        # 403
TRANSITION_DENIED = "transition_denied"    # 409
BLOCKING_OBJECTION = "blocking_objection"  # 409
NOTE_REQUIRED = "note_required"            # 400
INVALID_OBJECTION = "invalid_objection"    # 400
NOT_FOUND = "not_found"                    # 404
INVALID_ACTION = "invalid_action"          # 400
```

| 码 | HTTP | 何时 |
| --- | --- | --- |
| `forbidden` | 403 | 身份不具备该能力 |
| `replay_readonly` | 403 | 历史回放模式下的任何写操作 |
| `stale_version` | 409 | `expected_version` 与当前快照版本不符 |
| `duplicate_command` | 409 | 同 `command_id` 已被不同 `action` 使用 |
| `transition_denied` | 409 | 动作不在当前 `allowed_commands` 里 |
| `blocking_objection` | 409 | 有 open+blocking 异议时尝试签收 |
| `note_required` | 400 | 裁决/退回缺理由 |
| `invalid_objection` | 400 | 指定了不存在或非"开放的非 value"异议 |
| `not_found` | 404 | 运行不存在 |
| `invalid_action` | 400 | 动作名非法 |

ORCH/LEAD **只许引用这些常量**，不许再写字面量字符串（已写 `[REQ-TO-ORCH]`）。

`Forbidden` 异常：

```python
class Forbidden(Exception):
    status = 403
    code = "forbidden"
```

ORCH 捕获后应转成 `WorkflowError(message, 403, "forbidden")`。

---

## 5. 默认单人本地模式的边界

- HTTP 请求**未带身份**时用 `DEFAULT_ACTOR`（主持人）。这是本地单机的默认便利，不是"谁都能是主持人"。
- 请求可用 `X-Actor` 头或 body 里的 `actor` 字段显式声明身份。
- **未知身份绝不降级为 host**：`normalize("nobody")` 直接抛 `Forbidden`；`can()` 返回 False；`allowed_commands()` 返回 `[]`。这三条是同一个立场的三处体现。
- `normalize` 也接受字符串简写：`"u-host"`、`"host"`、`"主持人"` 都能解析成同一个 Actor；未知字符串抛错。
- dict 形式的 Actor 缺 `role` 时**按 seat 推导**（`host→host`、`observer→observer`、其余→`participant`），不靠猜。

---

## 6. 越权演示（三条 curl）

起服务后（`python app.py --port 8788`），用参与席位 `u-product` 去签收需求基线，应被 403 拒绝：

```bash
RUN=<run_id>; V=<expected_version>

# ① 参与席位试图签收 → 403 forbidden
curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  http://127.0.0.1:8788/api/runs/$RUN/actions \
  -H "Content-Type: application/json" -H "X-Actor: u-product" \
  -d "{\"action\":\"approve\",\"expected_version\":$V}"

# ② 同一个人身份不可解析 → 403 forbidden（不降级成 host）
curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  http://127.0.0.1:8788/api/runs/$RUN/actions \
  -H "Content-Type: application/json" -H "X-Actor: somebody-else" \
  -d "{\"action\":\"advance\",\"expected_version\":$V}"

# ③ 主持人正常推进 → 200
curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  http://127.0.0.1:8788/api/runs/$RUN/actions \
  -H "Content-Type: application/json" -H "X-Actor: u-host" \
  -d "{\"action\":\"advance\",\"expected_version\":$V}"
```

期望 `403 / 403 / 200`。

> 若第 ① 条返回 200，说明 ORCH 还没把 `allowed_commands` / `require` 接进 `command()`，责任在 ORCH——已写 `[REQ-TO-ORCH]` 权限委托条。
> 若 `/api/actors` 返回 500，说明 `describe_actors` 被传了参数——本模块签名**零参数**，`app.py` 的 `describe_actors()` 直接可用。

---

## 7. 自检

```bash
python -c "from workflow.permissions import describe_actors as d; a=d(); print(len(a), a[0]['id'])"
# → 7 u-host

python -c "from workflow.permissions import allowed_commands as f; print(f({'status':'completed','node':'DEV-A'}, None))"
# → []

python -c "from workflow.permissions import allowed_commands as f; print(f({'status':'ready','node':'N01','replay':True}, None))"
# → []

python -c "from workflow.permissions import can; print(can({'id':'u-p','seat':'product','role':'participant'}, 'signoff_hitl3', {}))"
# → False

python -c "
from workflow.permissions import normalize, Forbidden, require
for raw in ('u-host', 'host', None):
    print(raw, '→', normalize(raw))
try:
    normalize('nobody')
except Forbidden as exc:
    print('nobody → Forbidden', exc.status, exc.code)
"
```

`permissions.py` 不含任何真实姓名 / 邮箱 / token / QQ 号；身份只有 `u-*` 假 id。

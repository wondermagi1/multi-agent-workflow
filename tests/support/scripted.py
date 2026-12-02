"""脚本化 provider：按 `(role, kind)` 注入成功 / 缺席 / 失败 / 超时。

契约见 `docs/agent-prompts/TEST.md` F1。这是全组唯一能验证 O4（重试不重跑已成功席位）
与 O1（席位缺席）的手段，所以它自己也被 `tests/support/test_support.py` 测。

脚本条目四种形态
---------------
1. `dict`                        正常返回，作为 `data`（可再套 `{"data","model","usage"}` 外壳）
2. `{"absent": True, "reason":…}` 原样作为 data 返回（provider 层缺席，由 ORCH 判定）
3. `Exception` 实例              直接 raise（`ProviderError` 可带 `error_class` / `usage`）
4. `callable(role, payload)`     动态生成，返回值按上面三种再解释

查找顺序：`(role, kind)` → `("*", kind)` → `default`。
列表按调用次数推进；用尽后**重复最后一个**，并在 `calls` 追加 `("*reused*", kind)`，
用来断言"引擎没有重跑已经成功的席位"。
"""

from __future__ import annotations

from copy import deepcopy
from threading import Lock

# 脚本里代表"任意 role"的通配键。
ANY_ROLE = "*"
# 列表用尽后的标记：出现在 `calls` 里即说明发生了重复消费。
REUSED = "*reused*"

# 默认 usage：字段与 `DemoProvider._usage` 对齐，否则 `engine._total_usage` 会因为
# 取不到 `total_tokens`/`estimated_cost_usd` 把整条运行标成 `partial=True`
# （那是夹具的锅，不是产品的锅）。
DEFAULT_USAGE = {
    "prompt_tokens": 120,
    "completion_tokens": 40,
    "total_tokens": 160,
    "estimated_cost_usd": 0.0,
    "source": "scripted",
    "billed": False,
}


def _kind_of(payload):
    return payload.get("kind") if isinstance(payload, dict) else None


def _as_script(script):
    """允许 dict 或 `[(key, value)]`；键统一成 `(role, kind)` 二元组。"""
    if script is None:
        return {}
    if isinstance(script, dict):
        items = script.items()
    else:
        items = script
    clean = {}
    for key, value in items:
        if isinstance(key, str):
            key = (ANY_ROLE, key)
        clean[(str(key[0]), str(key[1]))] = value
    return clean


class ScriptedProvider:
    """按脚本返回结果的 provider。线程安全，可重复调用得到不同结果。"""

    mode = "scripted"
    model_tiers = {
        "economy": "scripted-economy",
        "balanced": "scripted-balanced",
        "strong": "scripted-strong",
    }

    def __init__(self, script=None, *, default=None, record=True):
        self._script = _as_script(script)
        self._default = default
        self._record = record
        self._lock = Lock()
        self._calls = []
        self._consumed = {}

    # ------------------------------------------------------------ 供用例断言

    @property
    def calls(self):
        """`[(role, kind)]`，按调用顺序；用尽重复时插入 `("*reused*", kind)`。"""
        with self._lock:
            return list(self._calls)

    def count(self, role=None, kind=None):
        """按 role / kind 过滤计数（`*reused*` 不算一次真实调用）。"""
        with self._lock:
            calls = list(self._calls)
        return sum(
            1 for item in calls
            if item[0] != REUSED
            and (role is None or item[0] == role)
            and (kind is None or item[1] == kind)
        )

    def kinds(self):
        with self._lock:
            return [item[1] for item in self._calls if item[0] != REUSED]

    def reused_marks(self):
        with self._lock:
            return [item[1] for item in self._calls if item[0] == REUSED]

    def reset(self):
        with self._lock:
            self._calls.clear()
            self._consumed.clear()

    # ------------------------------------------------------------ Provider 协议

    def generate(self, role, instruction, payload, tier):
        kind = _kind_of(payload)
        with self._lock:
            entry, reused = self._take(role, kind)
            if self._record:
                self._calls.append((role, kind))
                if reused:
                    self._calls.append((REUSED, kind))
        if callable(entry) and not isinstance(entry, type):
            entry = entry(role, deepcopy(payload))
        return self._render(entry, role, kind, tier)

    # ------------------------------------------------------------ 内部

    def _take(self, role, kind):
        """取出一份脚本条目；返回 `(entry, 是否因用尽而重复了最后一个)`。"""
        key = None
        for candidate in ((role, kind), (ANY_ROLE, kind)):
            if candidate in self._script:
                key = candidate
                break
        if key is None:
            return self._default, False
        value = self._script[key]
        index = self._consumed.get(key, 0)
        self._consumed[key] = index + 1
        if isinstance(value, (list, tuple)):
            if not value:
                raise AssertionError(f"脚本 {key} 是空列表：没有可返回的条目")
            if index < len(value):
                return value[index], False
            return value[-1], True
        return value, False

    @staticmethod
    def _render(entry, role, kind, tier):
        """把脚本条目翻译成 `provider.generate()` 的返回结构。"""
        if isinstance(entry, BaseException):
            raise entry
        if entry is None:
            raise AssertionError(f"脚本没有为 {(role, kind)} 提供条目，也没有 default")
        if isinstance(entry, dict) and isinstance(entry.get("data"), dict):
            envelope = dict(entry)
            envelope.setdefault("model", f"scripted-{tier}")
            envelope.setdefault("usage", dict(DEFAULT_USAGE))
            return envelope
        return {
            "data": deepcopy(entry),
            "model": f"scripted-{tier}",
            "usage": dict(DEFAULT_USAGE),
        }


def absent(reason="席位未响应"):
    """缺席条目：原样作为 data 返回，由 ORCH 决定是否记为 `agent.absent`。"""
    return {"absent": True, "reason": reason}


def timeout(message="模型请求超时"):
    """超时条目：`ProviderError` 且 `error_class="timeout"`。"""
    from workflow.provider import ProviderError

    error = ProviderError(message, retryable=True)
    error.error_class = "timeout"
    return error


def provider_error(message="模型请求失败", *, error_class="provider_error", status=None, usage=None):
    """一般失败条目（可带计费 usage，用于验证"重试不重复计费"）。"""
    from workflow.provider import ProviderError

    error = ProviderError(message, status=status, retryable=error_class in ("timeout", "connection", "rate_limited"))
    error.error_class = error_class
    error.usage = usage
    return error

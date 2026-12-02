"""黑板对象字典：主键、关系、读写范围与修订历史（契约 §1，DATA-01）。

黑板就是 `state["artifacts"]` 这一份列表：工作流每完成一步就追加一个产物
（议题简报、提案、观点池、候选方向、方案、评价、规格、基线、交付……）。
本模块把"散在列表里的 dict"整理成**有主键、有类型约束、有关系、有版本**的对象字典，
供 TRACE 做证据追溯、UI 做对象详情、TEST 做引用完整性检查。

设计边界（别越界）：

* **只读 + 纯函数**：`Board` 不写 state、不碰数据库、不产生事件。要落库仍走
  `store.append()`。这样 `Board(state)` 可以在任何快照（含历史版本）上重建。
* **不猜版本**：`add()` 的 `version` 由调用方传 `state["version"] + 1`，与事件 seq
  对齐；拿不到就写 `None`，不写 0（契约 §0：unknown ≠ 0）。
* **不 import engine / store / rules**：本模块只依赖标准库，避免循环依赖。
"""

from copy import deepcopy

# 契约 §1 + 工程里实际用到的产物类型。新增类型要同时改这里和文档 §3。
KINDS = (
    "brief", "brief_baseline", "proposals", "claim_pool", "review_round", "challenge",
    "candidates", "plan", "evaluation", "specification", "baseline", "implementation",
    "implementation_test", "implementation_review", "delivery_acceptance",
    "conditional_result",
)

KIND_LABELS = {
    "brief": "议题简报",
    "brief_baseline": "已冻结的议题简报",
    "proposals": "四席独立提案",
    "claim_pool": "结构化观点池",
    "review_round": "一轮表态与分歧",
    "challenge": "独立质疑与反例",
    "candidates": "候选方向与取舍记录",
    "plan": "建设方案",
    "evaluation": "独立评价",
    "specification": "需求规格草案",
    "baseline": "已签收的需求基线",
    "implementation": "实现交接单",
    "implementation_test": "验收覆盖检查",
    "implementation_review": "交付评审",
    "delivery_acceptance": "交付确认",
    "conditional_result": "讨论上限与待决清单",
}

# 每种对象"引用了谁"——字段名 → 引用类型（A- 产物 / C- 观点 / P- 提案 / REQ- 需求 / O- 异议 / T- 尝试）
REFERENCE_FIELDS = {
    "brief": {},
    "brief_baseline": {"source_id": "A"},
    "proposals": {"brief_id": "A"},
    "claim_pool": {},
    "review_round": {},
    "challenge": {},
    "candidates": {},
    "plan": {},
    "evaluation": {"plan_id": "A"},
    "specification": {"plan_id": "A"},
    "baseline": {"source_id": "A"},
    "implementation": {"baseline_id": "A"},
    "implementation_test": {"implementation_id": "A"},
    "implementation_review": {"test_id": "A", "baseline_id": "A"},
    "delivery_acceptance": {"review_id": "A"},
    "conditional_result": {},
}

# 内容里"整段清单"引用别的对象的字段（如提案的 brief_id、观点的 source_ids）。
CONTENT_REFERENCE_KEYS = {
    "source_ids": "P",       # 观点 → 提案
    "source_id": "P",        # 需求 → 观点 / 方案
    "brief_id": "A",
    "plan_id": "A",
}

# 需求条目引用的是"观点或方案"，两种前缀都可能。
REQUIREMENT_SOURCE_PREFIXES = ("C", "A", "P")


class BoardError(Exception):
    """黑板对象不合格（类型未知、缺主键等），**不做静默修复**。"""

    code = "invalid_blackboard_object"


def _artifact_version(artifact):
    version = artifact.get("version") if isinstance(artifact, dict) else None
    return version if type(version) is int and version >= 1 else None


class Board:
    """在某个 state（可以是当前版，也可以是历史快照）上操作黑板。"""

    def __init__(self, state):
        if not isinstance(state, dict):
            raise BoardError("state 必须是 dict")
        self.state = state
        self.artifacts = state.get("artifacts") if isinstance(state.get("artifacts"), list) else []
        self._index = {}
        for artifact in self.artifacts:
            if isinstance(artifact, dict) and isinstance(artifact.get("id"), str):
                self._index[artifact["id"]] = artifact

    # ------------------------------------------------------------ 读

    def get(self, object_id):
        """按主键（`A-3`）取对象；不存在返回 `None`（不抛）。"""
        artifact = self._index.get(object_id)
        return deepcopy(artifact) if artifact else None

    def latest(self, kind):
        """该类型最新一个对象；没有返回 `None`。"""
        if kind not in KINDS:
            raise BoardError(f"未知对象类型 {kind!r}；可用类型见 KINDS")
        for artifact in reversed(self.artifacts):
            if isinstance(artifact, dict) and artifact.get("kind") == kind:
                return deepcopy(artifact)
        return None

    def all(self, kind):
        if kind not in KINDS:
            raise BoardError(f"未知对象类型 {kind!r}；可用类型见 KINDS")
        return [deepcopy(item) for item in self.artifacts
                if isinstance(item, dict) and item.get("kind") == kind]

    def history(self, kind):
        """同类型对象的修订历史（按 version 升序），就是一个对象被改写了几次。"""
        return sorted(self.all(kind), key=lambda item: (_artifact_version(item) or 0))

    def kinds(self):
        """当前黑板上实际出现过的类型与计数。"""
        counts = {}
        for artifact in self.artifacts:
            if isinstance(artifact, dict) and isinstance(artifact.get("kind"), str):
                counts[artifact["kind"]] = counts.get(artifact["kind"], 0) + 1
        return counts

    # ------------------------------------------------------------ 写（构造新对象，不改 state）

    def add(self, kind, content, *, node=None, source_ids=None, version=None):
        """构造一个新黑板对象 dict（**不写回 state**，由调用方 `state["artifacts"].append`）。

        主键规则与基线 `engine._artifact()` 完全一致：`A-{len(artifacts) + 1}`，
        所以两边产出的 id 不会打架。
        """
        if kind not in KINDS:
            raise BoardError(f"未知对象类型 {kind!r}；新增要同时改 KINDS 与 docs/state-event-dictionary.md")
        if content is not None and not isinstance(content, dict):
            raise BoardError("content 必须是 dict（结构化的产物内容）")
        if version is None:
            current = self.state.get("version")
            version = current + 1 if type(current) is int else None
        if version is not None and (type(version) is not int or version < 1):
            raise BoardError("version 必须是 >= 1 的整数或 None（未知不是 0）")
        sources = [] if source_ids is None else list(source_ids)
        artifact = {
            "id": f"A-{len(self.artifacts) + 1}",
            "kind": kind,
            "title": KIND_LABELS[kind],
            "content": dict(content or {}),
            "node": node or self.state.get("node"),
            "version": version,
            "created_at": self.state.get("updated_at"),
        }
        if sources:
            # 追溯关系写在 content 里会有两种形状，统一到对象顶层更利于 TRACE。
            artifact["source_ids"] = [str(item) for item in sources]
        return artifact

    # ------------------------------------------------------------ 关系与追溯

    def references(self, object_id):
        """该对象直接引用了哪些 id（顶层字段 + content 里的 source_ids/source_id 等）。

        工程里的引用有两种形状：顶层（`source_id`）和包在 `content` 里
        （`{"baseline_id": "A-8"}`）。两种都要认，否则追溯链会在第 2 跳断掉。
        """
        artifact = self._index.get(object_id)
        if artifact is None:
            return []
        found = []

        def collect(container, fields):
            """在一层容器里按 (字段名 → 允许的前缀) 找引用。"""
            if not isinstance(container, dict):
                return
            for key, prefix in fields.items():
                value = container.get(key)
                if isinstance(value, str) and value.startswith(prefix):
                    found.append(value)
                elif isinstance(value, list):
                    found.extend(item for item in value
                                 if isinstance(item, str) and item.startswith(prefix))

        # 该类型声明的引用字段（含 content 里的同名字段）+ 通用的 source_id(s)。
        declared = REFERENCE_FIELDS.get(artifact.get("kind"), {})
        fields = {**CONTENT_REFERENCE_KEYS, **declared}
        for field in declared:
            value = artifact.get(field)
            if isinstance(value, str):
                found.append(value)
            elif isinstance(value, dict) and isinstance(value.get("id"), str):
                found.append(value["id"])
        collect(artifact, fields)
        collect(artifact.get("content"), fields)
        # 有些对象的引用藏在清单条目里：观点池 content.items[].source_ids、
        # 提案清单等。往下探一层"条目列表"，不无限递归。
        content = artifact.get("content")
        if isinstance(content, dict):
            for key in ("items", "candidates", "tasks", "reviews"):
                entries = content.get(key)
                if isinstance(entries, list):
                    for entry in entries:
                        collect(entry, fields)
        content = artifact.get("content")
        if isinstance(content, dict):
            # 需求条目引用"观点或方案"，前缀是 C/A/P 三种。
            for item in content.get("requirements") or []:
                if isinstance(item, dict):
                    source = item.get("source_id")
                    if isinstance(source, str) and source.startswith(REQUIREMENT_SOURCE_PREFIXES):
                        found.append(source)
        found.extend(artifact.get("source_ids") or [])
        # 去重但保持出现顺序
        return list(dict.fromkeys(found))

    def chain(self, object_id, limit=32):
        """`source_id → …` 的追溯链，从该对象一路走到最上游。

        返回 `[{"id","kind","title","version"}, …]`，第一个是自身。
        环（理论上不该有）用 `seen` 截断，不会死循环。
        """
        chain, seen, cursor = [], set(), object_id
        while cursor and cursor not in seen and len(chain) < limit:
            artifact = self._index.get(cursor)
            if artifact is None:
                # 悬空引用：带一个"缺失"标记收尾，让 TRACE 能显示断点。
                chain.append({"id": cursor, "kind": None, "title": None, "version": None,
                              "missing": True})
                break
            seen.add(cursor)
            chain.append({
                "id": artifact.get("id"),
                "kind": artifact.get("kind"),
                "title": artifact.get("title"),
                "version": _artifact_version(artifact),
            })
            parents = self.references(cursor)
            cursor = parents[0] if parents else None
        return chain

    def reference_gaps(self):
        """所有指向不存在对象的引用：`[{"object_id": "REQ-2", "missing": "C-9"}]`。

        这是 TEST 的抓手：完整跑通的 run 上必须返回 `[]`。
        "存在"的判断只认**真的被定义出来的对象**（在 artifacts 里、或由 content
        的 `id` 字段显式登记），不把随便一个字符串当合法主键。
        """
        gaps = []
        known = set(self._index) | self._defined_ids()
        for artifact in self.artifacts:
            if not isinstance(artifact, dict):
                continue
            owner = artifact.get("id")
            seen_here = set()
            for reference in self.references(owner):
                if not reference or reference in known or reference in seen_here:
                    continue
                seen_here.add(reference)
                gaps.append({
                    "object_id": owner,
                    "missing": reference,
                    "kind": artifact.get("kind"),
                    "field": self._field_of(artifact, reference),
                })
        return gaps

    def _defined_ids(self):
        """由 content 显式定义出来的 id：观点 C-1、候选方向、需求 REQ-1……"""
        found = set()
        for artifact in self.artifacts:
            content = artifact.get("content") if isinstance(artifact, dict) else None
            if not isinstance(content, dict):
                continue
            for value in content.values():
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and isinstance(item.get("id"), str):
                            found.add(item["id"])
                elif isinstance(value, dict) and isinstance(value.get("id"), str):
                    found.add(value["id"])
        # 提案 / 观点 / 异议 / 决议挂在 state 顶层，不在 artifacts
        for key in ("proposals", "claims", "objections", "decisions"):
            for item in self.state.get(key) or []:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    found.add(item["id"])
        return found

    @staticmethod
    def _field_of(artifact, reference):
        for field in REFERENCE_FIELDS.get(artifact.get("kind"), {}):
            value = artifact.get(field)
            if value == reference or (isinstance(value, dict) and value.get("id") == reference):
                return field
        content = artifact.get("content")
        if isinstance(content, dict):
            for key, value in content.items():
                if value == reference:
                    return f"content.{key}"
                if isinstance(value, list) and reference in value:
                    return f"content.{key}"
        if reference in (artifact.get("source_ids") or []):
            return "source_ids"
        return None

    # ------------------------------------------------------------ 需求与交付

    def requirements(self):
        """从已签收基线（优先）或规格草案里取需求条目。"""
        for kind in ("baseline", "specification"):
            artifact = self.latest(kind)
            if not artifact:
                continue
            content = artifact.get("content") or {}
            items = content.get("requirements")
            if isinstance(items, list):
                return [self._requirement(item, artifact) for item in items if isinstance(item, dict)]
        return []

    def _requirement(self, item, artifact):
        source = item.get("source_id")
        return {
            "id": item.get("id"),
            "title": item.get("title"),
            "acceptance": item.get("acceptance"),
            "source_id": source,
            "source_known": None if not isinstance(source, str) else self._known(source),
            "owner_id": artifact.get("id"),
            "owner_kind": artifact.get("kind"),
            "owner_version": _artifact_version(artifact),
        }

    def _known(self, object_id):
        if object_id in self._index:
            return True
        return object_id in self._defined_ids()

    def delivery_trace(self):
        """交付 → 评审 → 测试 → 实现 → 基线：给 UI "从交付反查需求"用的一条链。"""
        order = ("delivery_acceptance", "implementation_review", "implementation_test",
                 "implementation", "baseline", "specification", "plan")
        trace = {}
        for kind in order:
            artifact = self.latest(kind)
            if artifact:
                trace[kind] = {
                    "id": artifact.get("id"),
                    "version": _artifact_version(artifact),
                    "references": self.references(artifact["id"]),
                }
        return trace

    # ------------------------------------------------------------ 修订历史

    def revisions(self, kind=None):
        """修订历史：按 version 升序给出每个对象的 (id, kind, version, 引用的上游)。

        与事件 seq 对齐（`add()` 的 version 取 `state["version"] + 1`），
        所以拿它就是"这个对象是哪一版、基于哪一版改的"。
        """
        artifacts = self.all(kind) if kind else [deepcopy(item) for item in self.artifacts
                                                 if isinstance(item, dict)]
        rows = []
        for artifact in artifacts:
            rows.append({
                "id": artifact.get("id"),
                "kind": artifact.get("kind"),
                "version": _artifact_version(artifact),
                "node": artifact.get("node"),
                "references": self.references(artifact.get("id")),
            })
        return sorted(rows, key=lambda row: (row["version"] or 0, row["id"] or ""))

    def scope_of(self, actor=None):
        """读写范围（契约 §4 的三种可见性）。

        黑板对象本身对 host / operator / observer 全可见，但 `content_visible=False`
        的对象（提案在公开前）只给 host。这里是"数据侧"的判定，
        权威判定仍在 `workflow/permissions.py`，本方法只做兜底。
        """
        seat = actor.get("seat") if isinstance(actor, dict) else (actor or "host")
        hidden = [item.get("id") for item in self.artifacts
                  if isinstance(item, dict) and item.get("content_visible") is False]
        if seat in ("host", "operator"):
            return {"can_read": True, "can_write": seat == "host", "hidden": hidden}
        if seat == "observer":
            return {"can_read": True, "can_write": False, "hidden": hidden}
        return {"can_read": True, "can_write": False, "hidden": hidden}

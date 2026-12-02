"""SQLite 事件存储：增量游标、独立检查点、缺口检测与命令去重（契约 §2 / §6）。

改造要点（对基线 `store.py` 的加法，不改老表结构）：

1. **事件带因果与校验**：`append()` 走 `workflow.events.build()`，产出契约 §2 的
   17 个字段 + checksum。`events` 表的列与语义不变（run_id / seq / event / snapshot）。
2. **检查点与快照分离**：新表 `checkpoints` 每 `CHECKPOINT_EVERY` 条一份全量快照，
   中间的每个事件只写 `delta`（变化的键）。`events.snapshot` 列保留，新写入时写
   空串 `""`，老数据照旧可读。
3. **缺口可检测**：`gaps()` / `contiguous_through()`，供 TRACE 的 `rebuild` 与
   `app.py` 早就探测着的 `/api/runs/{id}/gaps` 使用。
4. **命令去重幂等**：`receipt()` 返回 `Receipt`（`dict` 子类，`== "advance"` 仍成立，
   兼容 ORCH 现有写法），完整受理记录落在新表 `command_receipts`。

向后兼容的五个方法（`get` / `append` / `events` / `list_runs` / `receipt`）签名与
返回结构保持不变，`tests/test_engine.py` 与 `tests/test_http.py` 直接依赖它们。

`get(run_id, at=k)` 的读取顺序（契约 §6，也是老库兼容的关键）：

    checkpoints 命中 seq==k  →  最近检查点 + 逐个 delta 重放  →  events.snapshot 兜底
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3

from . import events as event_lib

LOGGER = logging.getLogger("workflow.store")

# 每多少个事件写一份全量检查点。seq=1 也会写（作为每个 run 的基准点）。
CHECKPOINT_EVERY = 20

# 单次 events() 最多返回多少条，超出靠 cursor() 分页（契约 §2 增量游标）。
MAX_EVENTS_PER_CALL = 500


def utcnow():
    """毫秒精度 + `+00:00`。TRACE 与前端都按这个格式解析，不要改。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class VersionConflict(Exception):
    """The requested base version is no longer current."""


class SequenceGap(Exception):
    """写入的 seq 与库里已有的最大 seq 不连续（契约 §2：不允许跳号）。"""

    code = "sequence_gap"

    def __init__(self, run_id, seq, expected):
        super().__init__(f"运行 {run_id} 的序号不连续：期望 {expected}，收到 {seq}")
        self.run_id = run_id
        self.seq = seq
        self.expected = expected


class DuplicateCommand(Exception):
    """同一 command_id 被用于不同操作，或重复写事件（契约 §2：幂等）。"""

    code = "duplicate_command"

    def __init__(self, run_id, command_id, action, existing=None):
        super().__init__(f"命令标识 {command_id} 已被使用（{existing or '未知'}），不能重复提交 {action}")
        self.run_id = run_id
        self.command_id = command_id
        self.action = action
        self.existing = existing


class Receipt(dict):
    """命令受理回执。

    基线 `receipt()` 返回的是**字符串** action，`engine.py` 用 `receipt == action`
    判断幂等。这里返回 dict 子类并覆写 `__eq__`，两种写法同时成立。
    `deprecated-after-ORCH`：ORCH 改成读 `r["action"]` 后可去掉这层兼容。
    """

    __hash__ = None

    def __eq__(self, other):
        if isinstance(other, str):
            return self.get("action") == other
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)


# ---------------------------------------------------------------- 快照 / 增量


def _diff_patch(previous, current):
    """把"上一状态 → 当前状态"压缩成最小差异。

    形状（文档写死在 `docs/state-event-dictionary.md` §4）：

        {"base": 20, "set": {键: 完整新值}, "append": {列表键: [新增元素]},
         "remove": [上一版有、这一版删掉的键]}

    纯追加的列表只存新增切片，避免 artifacts / attempts 越滚越大。
    """
    patch = {"set": {}, "append": {}, "remove": []}
    if not isinstance(previous, dict):
        # 没有上一版：整份都是新值，但这时调用方不会走 delta（会写检查点）。
        patch["set"] = dict(current)
        return patch
    for key, value in current.items():
        if key not in previous:
            patch["set"][key] = value
            continue
        before = previous[key]
        if before == value:
            continue
        if (isinstance(before, list) and isinstance(value, list)
                and len(value) > len(before) and value[:len(before)] == before):
            patch["append"][key] = value[len(before):]
        else:
            patch["set"][key] = value
    patch["remove"] = [key for key in previous if key not in current]
    return patch


def _apply_patch(state, patch):
    """重放一份 delta。`append` 的键在写 delta 时一定已存在于上一版。"""
    for key, value in (patch.get("set") or {}).items():
        state[key] = value
    for key, items in (patch.get("append") or {}).items():
        bucket = state.get(key)
        if isinstance(bucket, list):
            bucket.extend(items)
        else:
            # 上一版该键不是列表（或缺失）：退回完整值，不让数据静默丢。
            state[key] = list(items)
    for key in patch.get("remove") or []:
        state.pop(key, None)
    return state


def _decode(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        LOGGER.error("快照/增量内容不是合法 JSON，长度 %s", len(text or ""))
        return None


class RunStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            # 老表原样保留（runs / events / commands 的列与语义一个都没动）。
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    snapshot TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq),
                    FOREIGN KEY (run_id) REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS commands (
                    run_id TEXT NOT NULL,
                    command_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    PRIMARY KEY (run_id, command_id),
                    FOREIGN KEY (run_id) REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS checkpoints (
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    checksum TEXT NOT NULL,
                    object_version INTEGER,
                    snapshot TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq)
                );
                CREATE TABLE IF NOT EXISTS delta (
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    patch TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq)
                );
                CREATE TABLE IF NOT EXISTS command_receipts (
                    run_id TEXT NOT NULL,
                    command_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event_id TEXT NOT NULL,
                    accepted_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, command_id)
                );
                CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events (run_id, seq);
            """)

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------ 读取（兼容）

    def list_runs(self):
        with self._connection() as conn:
            rows = conn.execute("SELECT snapshot FROM runs ORDER BY updated_at DESC, id DESC")
            return [json.loads(row[0]) for row in rows]

    def get(self, run_id, at=None):
        """当前快照（`at=None`）或历史版本（`at=k`）。

        `at=k` 时按"检查点 → delta 重放 → 老 events.snapshot"的顺序取；
        任何一个环节缺失都退回兜底，取不到返回 `None`（**不抛异常**）。
        """
        with self._connection() as conn:
            if at is None:
                row = conn.execute("SELECT snapshot FROM runs WHERE id=?", (run_id,)).fetchone()
                return json.loads(row[0]) if row else None
            return self._snapshot_at(conn, run_id, at)

    def events(self, run_id, after=0, through=None):
        """`seq > after` 的事件，可选 `<= through`。单次最多 MAX_EVENTS_PER_CALL 条。"""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT event FROM events WHERE run_id=? AND seq>? AND (? IS NULL OR seq<=?)"
                " ORDER BY seq LIMIT ?",
                (run_id, after, through, through, MAX_EVENTS_PER_CALL),
            )
            return [json.loads(row[0]) for row in rows]

    def receipt(self, run_id, command_id):
        """命令受理回执；没有返回 `None`。

        返回 `Receipt`（`dict` 子类）：`receipt == "advance"` 与 `receipt is not None`
        在 ORCH 现有代码里都还成立。
        """
        with self._connection() as conn:
            row = conn.execute(
                "SELECT action, seq, event_id, accepted_at FROM command_receipts"
                " WHERE run_id=? AND command_id=?",
                (run_id, command_id),
            ).fetchone()
            if row:
                return Receipt(action=row[0], seq=row[1], event_id=row[2], accepted_at=row[3])
            legacy = conn.execute(
                "SELECT action FROM commands WHERE run_id=? AND command_id=?", (run_id, command_id)
            ).fetchone()
            if legacy:
                # 老库只有 action 一列：seq / event_id / accepted_at 是"未知"，写 None 不写 0。
                return Receipt(action=legacy[0], seq=None, event_id=None, accepted_at=None)
            return None

    # ------------------------------------------------------------ 缺口与游标

    def gaps(self, run_id):
        """缺失的 seq，升序；无缺口返回 `[]`。一条 SQL + Python 求差，不做 N+1。"""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT seq FROM events WHERE run_id=? ORDER BY seq", (run_id,)
            ).fetchall()
        if not rows:
            return []
        present = {row[0] for row in rows}
        highest = max(present)
        return [seq for seq in range(1, highest + 1) if seq not in present]

    def contiguous_through(self, run_id):
        """从 1 开始连续到哪个 seq；首条就缺则返回 0。"""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT seq FROM events WHERE run_id=? ORDER BY seq", (run_id,)
            ).fetchall()
        reach = 0
        for (seq,) in rows:
            if seq != reach + 1:
                break
            reach = seq
        return reach

    def cursor(self, run_id=None):
        """UI 断线重连用的游标：`{"last_seq": N, "server_time": "..."}`。"""
        with self._connection() as conn:
            if run_id is None:
                row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
            else:
                row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM events WHERE run_id=?", (run_id,)
                ).fetchone()
        return {"last_seq": row[0] if row else 0, "server_time": utcnow(), "run_id": run_id}

    # ------------------------------------------------------------ 检查点

    def checkpoints_after(self, run_id, seq):
        """`seq` 之后的全部检查点，升序。TRACE 的 rebuild 用它选重放起点。"""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT seq, checksum, snapshot FROM checkpoints"
                " WHERE run_id=? AND seq>? ORDER BY seq",
                (run_id, seq),
            ).fetchall()
        return [{"seq": row[0], "checksum": row[1], "snapshot": json.loads(row[2])} for row in rows]

    def checkpoint_count(self, run_id):
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM checkpoints WHERE run_id=?", (run_id,)
            ).fetchone()
        return row[0] if row else 0

    def checkpoint(self, run_id, seq=None):
        """强制为 `seq`（缺省为当前版本）写一份检查点。取不到快照返回 `None`。"""
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            target = seq if seq is not None else self._current_version(conn, run_id)
            if target is None:
                return None
            snapshot = self._snapshot_at(conn, run_id, target)
            if snapshot is None:
                return None
            event_checksum = self._event_checksum(conn, run_id, target) or event_lib.checksum(snapshot)
            conn.execute(
                "INSERT OR REPLACE INTO checkpoints(run_id, seq, checksum, object_version, snapshot)"
                " VALUES (?, ?, ?, ?, ?)",
                (run_id, target, event_checksum, _object_version(snapshot), _encode(snapshot)),
            )
        return {"run_id": run_id, "seq": target, "checksum": event_checksum}

    def verify(self, run_id):
        """逐事件校验 checksum。`{"ok": bool, "bad": [seq...]}`。

        基线老事件没有 checksum 字段，记为 `legacy` 跳过（老库必须能打开），
        不算不合格；checksum 存在但与内容对不上的才是 `bad`。
        """
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT seq, event FROM events WHERE run_id=? ORDER BY seq", (run_id,)
            ).fetchall()
        bad, legacy = [], 0
        for seq, raw in rows:
            event = _decode(raw)
            if not isinstance(event, dict):
                bad.append(seq)
                continue
            recorded = event.get("checksum")
            if not isinstance(recorded, str):
                legacy += 1
                continue
            if recorded != event_lib.checksum(event):
                bad.append(seq)
        return {
            "ok": not bad,
            "bad": bad,
            "run_id": run_id,
            "checked": len(rows) - legacy,
            "legacy": legacy,
            "gaps": self.gaps(run_id),
        }

    # ------------------------------------------------------------ 命令去重

    def remember(self, run_id, command_id, action, seq):
        """登记命令受理。新登记返回 True；同 action 已登记返回 False；换 action 抛 DuplicateCommand。"""
        with self._connection() as conn:
            return self._remember(conn, run_id, command_id, action, seq, None, None)

    @staticmethod
    def _remember(conn, run_id, command_id, action, seq, event_id, accepted_at):
        row = conn.execute(
            "SELECT action FROM commands WHERE run_id=? AND command_id=?", (run_id, command_id)
        ).fetchone()
        if row:
            if row[0] != action:
                raise DuplicateCommand(run_id, command_id, action, row[0])
            return False
        conn.execute(
            "INSERT INTO commands(run_id, command_id, action) VALUES (?, ?, ?)",
            (run_id, command_id, action),
        )
        if seq is not None:
            conn.execute(
                "INSERT OR REPLACE INTO command_receipts"
                "(run_id, command_id, action, seq, event_id, accepted_at) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, command_id, action, seq, event_id, accepted_at or utcnow()),
            )
        return True

    # ------------------------------------------------------------ 写入

    def append(self, state, event_type, title, details=None, command_id=None, action=None, *,
               parent_id=None, related_ids=None, object_id=None, object_version=None,
               input_snapshot_id=None, cause=None, content_visible=None):
        """写一条事件（+ 条件写检查点/增量），返回事件 dict。

        前 4 个位置参数与基线完全一致，`command_id` / `action` 仍按位置接住
        `**receipt`；新增的因果参数全是仅关键字、默认 `None`。
        """
        run_id = state["id"]
        previous = state["version"]
        seq = previous + 1
        now = utcnow()

        event = event_lib.build(
            seq, run_id, event_type, title,
            stage=state["stage"], node=state["node"], details=details,
            parent_id=parent_id, related_ids=related_ids, object_id=object_id,
            object_version=object_version, input_snapshot_id=input_snapshot_id,
            cause=cause, received_at=now, content_visible=content_visible,
        )
        snapshot = {**state, "version": seq, "updated_at": now}
        encoded_snapshot = _encode(snapshot)
        encoded_event = _encode(event)

        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 幂等：同一 command_id 已受理过就不再产生新事件（同 action 直接拒绝重复写）。
            if command_id is not None:
                existing = conn.execute(
                    "SELECT action FROM commands WHERE run_id=? AND command_id=?",
                    (run_id, command_id),
                ).fetchone()
                if existing is not None:
                    raise DuplicateCommand(run_id, command_id, action, existing[0])
            # 序号跳号：库里已有事件就必须紧接其后，绝不回填、绝不静默。
            highest = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM events WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            if highest and seq != highest + 1:
                raise SequenceGap(run_id, seq, highest + 1)

            # 上一版快照：`runs` 表里存的就是 current version 的权威全量快照，
            # 直接读它，既省一次 delta 重放，也天然兼容老库（老库的 runs.snapshot 一直有值）。
            previous_state = None
            if previous:
                previous_row = conn.execute(
                    "SELECT snapshot FROM runs WHERE id=?", (run_id,)
                ).fetchone()
                if previous_row:
                    previous_state = _decode(previous_row[0])

            if seq == 1:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO runs(id, version, updated_at, snapshot) VALUES (?, ?, ?, ?)",
                    (run_id, seq, now, encoded_snapshot),
                )
            else:
                cursor = conn.execute(
                    "UPDATE runs SET version=?, updated_at=?, snapshot=? WHERE id=? AND version=?",
                    (seq, now, encoded_snapshot, run_id, previous),
                )
            if cursor.rowcount != 1:
                raise VersionConflict()

            # events.snapshot 新写入一律留空串：快照改由 checkpoints + delta 提供。
            # 老库的行保持原值不动，所以老数据照旧可读（见 get() 的兜底顺序）。
            conn.execute(
                "INSERT INTO events(run_id, seq, event, snapshot) VALUES (?, ?, ?, ?)",
                (run_id, seq, encoded_event, ""),
            )

            self._write_checkpoint_or_delta(conn, run_id, seq, previous, previous_state, encoded_snapshot, event)

            if command_id is not None:
                self._remember(conn, run_id, command_id, action or event_type, seq, event["id"], now)

        state.update(version=seq, updated_at=now)
        return event

    def _write_checkpoint_or_delta(self, conn, run_id, seq, previous, previous_state, encoded_snapshot, event):
        """每 CHECKPOINT_EVERY 条（含首条）写全量检查点，其余写最小增量。

        老库升级后第一次用新代码写入时，先把 `previous` 那一版补成基准检查点，
        否则 delta 链没有可重放的起点。
        """
        has_checkpoint = conn.execute(
            "SELECT 1 FROM checkpoints WHERE run_id=? LIMIT 1", (run_id,)
        ).fetchone()
        if seq == 1 or seq % CHECKPOINT_EVERY == 0:
            conn.execute(
                "INSERT OR REPLACE INTO checkpoints(run_id, seq, checksum, object_version, snapshot)"
                " VALUES (?, ?, ?, ?, ?)",
                (run_id, seq, event["checksum"], _object_version(json.loads(encoded_snapshot)), encoded_snapshot),
            )
            conn.execute("DELETE FROM delta WHERE run_id=? AND seq=?", (run_id, seq))
            return
        if not has_checkpoint and previous and previous_state is not None:
            base_checksum = self._event_checksum(conn, run_id, previous) or event_lib.checksum(previous_state)
            conn.execute(
                "INSERT OR REPLACE INTO checkpoints(run_id, seq, checksum, object_version, snapshot)"
                " VALUES (?, ?, ?, ?, ?)",
                (run_id, previous, base_checksum, _object_version(previous_state), _encode(previous_state)),
            )
        if previous_state is None:
            # 算不出上一版就退化成整份快照，宁可多占空间也不能让历史版本取不回来。
            LOGGER.warning("运行 %s 的第 %s 条事件缺少上一版快照，降级写入全量检查点", run_id, seq)
            conn.execute(
                "INSERT OR REPLACE INTO checkpoints(run_id, seq, checksum, object_version, snapshot)"
                " VALUES (?, ?, ?, ?, ?)",
                (run_id, seq, event["checksum"], _object_version(json.loads(encoded_snapshot)), encoded_snapshot),
            )
            return
        patch = _diff_patch(previous_state, json.loads(encoded_snapshot))
        patch["base"] = previous
        conn.execute(
            "INSERT OR REPLACE INTO delta(run_id, seq, patch) VALUES (?, ?, ?)",
            (run_id, seq, _encode(patch)),
        )

    # ------------------------------------------------------------ 内部读取

    @staticmethod
    def _current_version(conn, run_id):
        row = conn.execute("SELECT version FROM runs WHERE id=?", (run_id,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _event_checksum(conn, run_id, seq):
        row = conn.execute(
            "SELECT event FROM events WHERE run_id=? AND seq=?", (run_id, seq)
        ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row[0]).get("checksum")
        except (TypeError, ValueError):
            return None

    def _snapshot_at(self, conn, run_id, target):
        """`at=k` 的唯一读取出口：检查点 → delta 重放 → 老 events.snapshot。

        先确认 `seq=k` 的事件行还在：事件被删就是这个版本"缺失"，即使
        checkpoints/delta 还能重放出内容，也一律返回 `None`——缺口语义要一致
        （DATA.md §7：删一条事件后 `get(at=该seq)` 必须是 None，不是"看起来正常"）。
        """
        exists = conn.execute(
            "SELECT 1 FROM events WHERE run_id=? AND seq=?", (run_id, target)
        ).fetchone()
        if not exists:
            return None

        row = conn.execute(
            "SELECT snapshot FROM checkpoints WHERE run_id=? AND seq=?", (run_id, target)
        ).fetchone()
        if row:
            return json.loads(row[0])

        base = conn.execute(
            "SELECT seq, snapshot FROM checkpoints WHERE run_id=? AND seq<? ORDER BY seq DESC LIMIT 1",
            (run_id, target),
        ).fetchone()
        if base:
            state = _decode(base[1])
            if state is not None:
                replayed = self._replay(conn, run_id, base[0], target, state)
                if replayed is not None:
                    return replayed

        legacy = conn.execute(
            "SELECT snapshot FROM events WHERE run_id=? AND seq=?", (run_id, target)
        ).fetchone()
        if legacy and legacy[0]:
            return _decode(legacy[0])
        return None

    @staticmethod
    def _replay(conn, run_id, start_seq, target, state):
        """从 `start_seq`（检查点）把 delta 逐条重放到 `target`。任何一条缺失返回 None。"""
        rows = conn.execute(
            "SELECT seq, patch FROM delta WHERE run_id=? AND seq>? AND seq<=? ORDER BY seq",
            (run_id, start_seq, target),
        ).fetchall()
        if len(rows) != target - start_seq:
            return None
        for _seq, raw in rows:
            patch = _decode(raw)
            if patch is None:
                return None
            _apply_patch(state, patch)
        return state


def _encode(payload):
    return json.dumps(payload, ensure_ascii=False)


def _object_version(snapshot):
    """`object_version` 未知就写 `None`，绝不写 0（契约 §0：unknown ≠ 0）。"""
    version = snapshot.get("version") if isinstance(snapshot, dict) else None
    return version if type(version) is int and version >= 1 else None


def digest(text):
    """给测试与调试用的短摘要，不参与事件校验和。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]

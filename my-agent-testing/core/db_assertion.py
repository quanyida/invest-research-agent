"""数据库断言：验证「记忆是否真的写进了 DB」以及「冲突后旧记忆是否失效」。

断言规则支持两种写法，都放在 YAML 的 assert_db 里：

1) 简单键值（只查 content，适合快速用例）
     assert_db:
       risk_preference: 激进型

2) 结构化（推荐，能覆盖失效语义）
     assert_db:
       kind: profile
       active_contains:   [科技]      # 必须在「有效」记忆里出现
       expired_contains:  [高股息]    # 必须存在，但已被标记失效（valid_until 非空）
       forbid_active:     [高股息]    # 有效记忆里不许出现
       min_count: 1
       max_count: 3
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg

from . import SETTINGS

STRUCTURED_KEYS = {
    "kind",
    "active_contains",
    "expired_contains",
    "forbid_active",
    "must_source",
    "min_count",
    "max_count",
}


@dataclass
class MemoryRow:
    id: str
    kind: str
    content: str
    source: str
    created_at: Any
    valid_until: Any
    metadata: dict

    @property
    def active(self) -> bool:
        return self.valid_until is None

    def brief(self) -> str:
        state = "active" if self.active else f"expired@{self.valid_until}"
        return f"[{self.kind}/{self.source}/{state}] {self.content[:90]}"


class MemoryDB:
    def __init__(self, dsn: str | None = None, *, tenant_id: str | None = None) -> None:
        self.dsn = dsn or SETTINGS.memory_dsn
        if not self.dsn:
            raise AssertionError("未配置 MEMORY_DB_DSN，无法做 DB 断言")
        self.user_column = SETTINGS.memory_user_column
        self.table = SETTINGS.memory_table
        self.tenant_id = tenant_id

    def _v3_scope(self, user_id: str) -> tuple[str, str]:
        if not self.tenant_id:
            raise AssertionError("V3 记忆断言需要租户 ID")
        return self.tenant_id, user_id

    # ---- 基础设施

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn, autocommit=True)

    def _has_table(self, conn: psycopg.Connection, name: str) -> bool:
        with conn.cursor() as cur:
            cur.execute("select to_regclass(%s) is not null", (f"public.{name}",))
            row = cur.fetchone()
        return bool(row and row[0])

    def _has_column(self, conn: psycopg.Connection, table: str, column: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(
                "select 1 from information_schema.columns where table_name=%s and column_name=%s",
                (table, column),
            )
            return cur.fetchone() is not None

    # ---- 读

    def fetch(self, user_id: str, kind: str | None = None) -> list[MemoryRow]:
        if self.table == "memory_items_v3":
            kinds = {"profile": ["user_profile", "investment_preference"],
                     "viewpoint": ["user_viewpoint"]}.get(kind, [kind] if kind else None)
            with self._connect() as conn:
                rows = conn.execute("""SELECT id::text,memory_type,content,source_kind,created_at,
                       CASE WHEN status='active' THEN NULL ELSE coalesce(valid_until,created_at) END
                    FROM memory_items_v3 WHERE tenant_id=%s AND user_id=%s
                      AND (%s::text[] IS NULL OR memory_type=ANY(%s::text[])) ORDER BY created_at,id""",
                    (*self._v3_scope(user_id), kinds, kinds)).fetchall()
            return [MemoryRow(*row, {}) for row in rows]
        with self._connect() as conn:
            has_valid = self._has_column(conn, self.table, "valid_until")
            has_meta = self._has_column(conn, self.table, "metadata")
            cols = ["id::text", "kind", "content", "source", "created_at"]
            cols.append("valid_until" if has_valid else "null as valid_until")
            cols.append("metadata" if has_meta else "null as metadata")
            sql = (
                f"select {', '.join(cols)} from {self.table} "
                f"where {self.user_column} = %(uid)s"
            )
            params: dict[str, Any] = {"uid": user_id}
            if kind:
                sql += " and kind = %(kind)s"
                params["kind"] = kind
            sql += " order by created_at"
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [
            MemoryRow(
                id=r[0],
                kind=str(r[1] or ""),
                content=str(r[2] or ""),
                source=str(r[3] or ""),
                created_at=r[4],
                valid_until=r[5],
                metadata=r[6] if isinstance(r[6], dict) else {},
            )
            for r in rows
        ]

    # ---- 写（仅清理）

    def clear_user(self, user_id: str) -> int:
        """清空该用户的全部记忆产物。

        v2 是四层结构，只删 `memories` 会留下来自上一次跑批的 L1 轮次索引，
        下一次 probe 轮就可能从"上一轮的原文"里答对，用例会假通过。
        """
        deleted = 0
        if self.table == "memory_items_v3":
            from psycopg import sql

            scope = self._v3_scope(user_id)
            with self._connect() as conn, conn.transaction():
                for table in ("knowledge_nodes_v3", "memory_events_v3", "memory_items_v3",
                              "memory_jobs_v3", "transcript_turns_v3", "dreaming_cursors_v3"):
                    deleted += conn.execute(
                        sql.SQL("DELETE FROM {} WHERE tenant_id=%s AND user_id=%s").format(sql.Identifier(table)),
                        scope,
                    ).rowcount
            return deleted
        with self._connect() as conn:
            with conn.cursor() as cur:
                # 页先删事件：事件表靠 FK cascade，但显式删便于计数
                if self._has_table(conn, "memory_pages") and self._has_column(conn, "memory_pages", "user_id"):
                    cur.execute(
                        "delete from memory_page_events where page_id in "
                        "(select id from memory_pages where user_id = %(uid)s)",
                        {"uid": user_id},
                    )
                    deleted += cur.rowcount or 0
                    cur.execute("delete from memory_pages where user_id = %(uid)s", {"uid": user_id})
                    deleted += cur.rowcount or 0
                for table in ("mem_turns", "memories", "dream_state"):
                    if self._has_table(conn, table) and self._has_column(conn, table, "user_id"):
                        cur.execute(f"delete from {table} where user_id = %(uid)s", {"uid": user_id})
                        deleted += cur.rowcount or 0
                # 作业表没有 user_id，载荷里带
                if self._has_table(conn, "pending_jobs"):
                    cur.execute(
                        "delete from pending_jobs where payload->>'user_id' = %(uid)s",
                        {"uid": user_id},
                    )
                    deleted += cur.rowcount or 0
                # v1 遗留，表若还在也一并清
                if self._has_table(conn, "session_blocks") and self._has_column(conn, "session_blocks", "user_id"):
                    cur.execute("delete from session_blocks where user_id = %(uid)s", {"uid": user_id})
                    deleted += cur.rowcount or 0
        return deleted

    def turn_count(self, user_id: str) -> int:
        """L1 索引条数，用来验证"每轮都落了 turn"，与 memories 条数不是一回事。"""
        with self._connect() as conn:
            if self.table == "memory_items_v3":
                return conn.execute(
                    "SELECT count(*) FROM transcript_turns_v3 WHERE tenant_id=%s AND user_id=%s",
                    self._v3_scope(user_id),
                ).fetchone()[0]
            if not self._has_table(conn, "mem_turns"):
                return 0
            with conn.cursor() as cur:
                cur.execute(
                    "select count(*) from mem_turns where user_id = %(uid)s", {"uid": user_id}
                )
                row = cur.fetchone()
        return int(row[0]) if row else 0

    def pending_jobs(self, user_id: str) -> bool:
        if self.table != "memory_items_v3":
            return False
        with self._connect() as conn:
            return conn.execute("""SELECT EXISTS (
                SELECT 1 FROM memory_jobs_v3 WHERE tenant_id=%s AND user_id=%s
                   AND job_type IN ('memory_extract','turn_index') AND status IN ('pending','running')
            )""", self._v3_scope(user_id)).fetchone()[0]

    # ---- 断言

    def assert_state(self, rules: dict[str, Any], user_id: str) -> dict[str, Any]:
        structured = set(rules) & STRUCTURED_KEYS
        if structured:
            return self._assert_structured(rules, user_id)
        return self._assert_kv(rules, user_id)

    def _assert_kv(self, rules: dict[str, Any], user_id: str) -> dict[str, Any]:
        rows = self.fetch(user_id)
        problems: list[str] = []
        for key, expected in rules.items():
            needle = str(expected)
            hit = [r for r in rows if needle in r.content]
            if not hit:
                problems.append(f"期望记忆里出现「{key}={needle}」，实际没有")
        if problems:
            self._fail(problems, rows, user_id)
        return {"matched": len(rows), "mode": "kv"}

    def _assert_structured(self, rules: dict[str, Any], user_id: str) -> dict[str, Any]:
        kind = rules.get("kind")
        rows = self.fetch(user_id, kind=kind)
        active = [r for r in rows if r.active]
        expired = [r for r in rows if not r.active]
        problems: list[str] = []

        for word in rules.get("active_contains") or []:
            if not any(str(word) in r.content for r in active):
                problems.append(f"有效记忆里必须含「{word}」，实际没有")

        for word in rules.get("expired_contains") or []:
            if not any(str(word) in r.content for r in expired):
                problems.append(f"「{word}」应作为废弃记忆存在（valid_until 非空），实际没有")

        for word in rules.get("forbid_active") or []:
            bad = [r for r in active if str(word) in r.content]
            if bad:
                problems.append(f"有效记忆里不该再出现「{word}」，实际 {len(bad)} 条: {bad[0].content[:60]}")

        must_source = rules.get("must_source")
        if must_source and not any(r.source == must_source for r in rows):
            problems.append(f"记忆 source 应为「{must_source}」，实际: {sorted({r.source for r in rows})}")

        if "min_count" in rules and len(rows) < int(rules["min_count"]):
            problems.append(f"记忆条数应 ≥ {rules['min_count']}，实际 {len(rows)}")
        if "max_count" in rules and len(rows) > int(rules["max_count"]):
            problems.append(f"记忆条数应 ≤ {rules['max_count']}，实际 {len(rows)}")

        if problems:
            self._fail(problems, rows, user_id, kind=kind)
        return {"matched": len(rows), "active": len(active), "expired": len(expired), "mode": "structured"}

    def _fail(self, problems: list[str], rows: list[MemoryRow], user_id: str = "", kind: str | None = None) -> None:
        detail = "\n".join(f"  - {p}" for p in problems)
        scope = f"（kind={kind} 过滤后）" if kind else ""
        listed = "\n".join(f"  {r.brief()}" for r in rows)
        if not listed:
            listed = f"  <没有匹配条件的记忆{scope}>"
        raise AssertionError(
            f"DB 断言失败：\n{detail}\n实际记忆（{len(rows)} 条{scope}，user_id={user_id}）:\n{listed}"
        )


def assert_db_rules(rules: dict[str, Any], user_id: str, db: MemoryDB | None = None) -> dict[str, Any]:
    """对外的唯一入口，pytest 里直接调它。"""
    if not rules:
        return {}
    return (db or MemoryDB()).assert_state(rules, user_id)


def dumps(rows: list[MemoryRow]) -> str:
    return json.dumps(
        [
            {
                "kind": r.kind,
                "source": r.source,
                "content": r.content,
                "valid_until": None if r.valid_until is None else str(r.valid_until),
            }
            for r in rows
        ],
        ensure_ascii=False,
        indent=2,
        default=lambda o: o.isoformat() if isinstance(o, datetime) else str(o),
    )

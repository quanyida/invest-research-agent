"""把单库时代的 ``invest`` 数据拆到 api_db / agent_db。

用法::

    python scripts/migrate_split_db.py --dry-run
    python scripts/migrate_split_db.py --source-url postgresql://invest_admin:...@127.0.0.1:55432/invest

设计约束：

* 源库只读、``repeatable read`` 快照读取，迁移中途不会看到半新半旧的数据。
* 目标库由各自服务账号写入；写入前在同一事务里临时 ``no force`` RLS，
  提交前恢复 ``force``，失败整体回滚，不会留下未受保护的表。
* 所有插入 ``on conflict do nothing``，脚本可以重复执行。
* 目标库为空时也能跑；源库缺失的表（例如从未升级到 014 的旧库）会跳过并给出提示。
* 源库存在 FORCE RLS 表而连接账号不能 BYPASSRLS 时直接中止，避免静默漏行。

脚本只搬运数据，不删除源库任何表，也不修改源库。
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg
from psycopg.types.json import Json, Jsonb
from sqlalchemy.engine import make_url

from _env import agent_settings, api_settings

# ---------------------------------------------------------------------------
# 表清单
# ---------------------------------------------------------------------------

API_TABLES: list[tuple[str, list[str], str]] = [
    ("tenants", ["id", "name", "plan", "status", "created_at"], "id"),
    ("users", ["id", "tenant_id", "email", "password_hash", "role", "created_at"], "id"),
    (
        "sessions",
        ["id", "token_hash", "user_id", "tenant_id", "created_at", "expires_at", "revoked_at", "last_seen_at"],
        "id",
    ),
    (
        "conversations",
        [
            "id", "tenant_id", "user_id", "title", "created_at", "updated_at",
            "last_message_preview", "message_count",
            "agent_state", "agent_state_version", "agent_state_updated_at",
        ],
        "id",
    ),
    (
        "messages",
        [
            "id", "tenant_id", "user_id", "conversation_id", "request_id",
            "client_request_id", "role", "content", "status", "meta",
            "created_at", "updated_at",
        ],
        "id",
    ),
    ("feedback", ["id", "tenant_id", "user_id", "message_id", "rating", "comment", "created_at"], "id"),
    (
        "usage_daily",
        [
            "tenant_id", "user_id", "day", "questions", "tool_calls", "llm_calls",
            "failed", "prompt_tokens", "completion_tokens", "total_latency_ms",
        ],
        "tenant_id, user_id, day",
    ),
]

AGENT_TABLES: list[tuple[str, list[str], str]] = [
    (
        "chat_runs",
        [
            "id", "tenant_id", "user_id", "conversation_id", "message_id", "request_id",
            "status", "attempt", "worker_id", "lease_until", "error_code", "error_message",
            "created_at", "started_at", "finished_at",
            "run_type", "priority", "question", "turn",
        ],
        "id",
    ),
    (
        "session_events",
        [
            "id", "tenant_id", "user_id", "conversation_id", "message_id", "run_id",
            "event", "data", "created_at", "expires_at",
        ],
        "id",
    ),
    (
        "evidence",
        [
            "id", "tenant_id", "user_id", "message_id", "seq", "tool", "server",
            "upstream_tool", "args", "args_hash", "query_text", "period_end", "data_as_of",
            "as_of_label", "fetched_at", "payload", "facts", "raw_excerpt", "truncated",
            "parse_quality", "parser_version", "tool_schema_hash", "source_title",
            "source_url", "source_publisher", "source_published_at", "channel",
        ],
        "id",
    ),
    (
        "tool_calls",
        [
            "id", "tenant_id", "user_id", "message_id", "conversation_id", "request_id",
            "parent_id", "step", "tool", "server", "upstream_tool", "args", "args_hash",
            "query_text", "status", "cached", "latency_ms", "error_code", "created_at",
        ],
        "id",
    ),
    (
        "llm_calls",
        [
            "id", "tenant_id", "user_id", "message_id", "request_id", "purpose", "model",
            "prompt_version", "temperature", "max_tokens", "prompt_tokens",
            "completion_tokens", "reasoning_tokens", "finish_reason", "latency_ms",
            "status", "created_at",
        ],
        "id",
    ),
]

OPTIONAL_AGENT_TABLES: list[tuple[str, list[str], str]] = [
    (
        "conversation_memories",
        [
            "conversation_id", "tenant_id", "user_id", "agent_state", "agent_state_version",
            "agent_state_updated_at", "last_processed_message_id", "created_at", "updated_at",
        ],
        "conversation_id",
    ),
    (
        "run_results",
        [
            "run_id", "tenant_id", "user_id", "conversation_id", "message_id", "run_type",
            "status", "answer", "usage", "meta", "turn", "artifact_id", "error_code",
            "error_message", "created_at", "updated_at",
        ],
        "run_id",
    ),
    (
        "conversation_summary_segments",
        [
            "id", "tenant_id", "user_id", "conversation_id", "segment_index",
            "start_turn", "end_turn", "summary", "summary_version", "status",
            "source_message_ids", "source_run_ids", "created_at", "updated_at",
        ],
        "conversation_id, segment_index",
    ),
    (
        "conversation_topic_summaries",
        [
            "id", "tenant_id", "user_id", "conversation_id", "topic_index",
            "start_segment", "end_segment", "start_turn", "end_turn", "summary",
            "summary_version", "status", "source_segment_indexes",
            "source_segment_versions", "needs_rebuild", "rebuild_reason",
            "created_at", "updated_at",
        ],
        "conversation_id, topic_index",
    ),
]

FORCE_RLS_GUARD = {
    "sessions", "conversations", "messages", "feedback", "usage_daily",
    "session_events", "evidence", "tool_calls", "llm_calls",
    "conversation_memories", "run_results", "conversation_summary_segments",
    "conversation_topic_summaries",
}

# ---------------------------------------------------------------------------
# 连接工具
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    name: str
    url: object

def _conninfo(url) -> dict:
    return {
        "host": url.host or "127.0.0.1",
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "dbname": url.database,
    }

def _connect(url, *, autocommit: bool = False):
    info = _conninfo(url)
    if not info["dbname"]:
        raise SystemExit("连接串缺少数据库名：" + str(url))
    return psycopg.connect(**info, connect_timeout=10, autocommit=autocommit)

def _table_columns(conn, table: str) -> set[str]:
    rows = conn.execute(
        "select column_name from information_schema.columns "
        "where table_schema = 'public' and table_name = %s",
        (table,),
    ).fetchall()
    return {row[0] for row in rows}

def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        "select 1 from information_schema.tables "
        "where table_schema = 'public' and table_name = %s",
        (table,),
    ).fetchone()
    return row is not None

def _can_bypass_rls(conn) -> bool:
    row = conn.execute(
        "select current_setting('is_superuser'), "
        "(select rolbypassrls from pg_roles where rolname = current_user)"
    ).fetchone()
    return str(row[0]).lower() in {"on", "true", "1"} or bool(row[1])

def _forced_tables(conn, tables: Sequence[str]) -> list[str]:
    rows = conn.execute(
        "select relname from pg_class c "
        "join pg_namespace n on n.oid = c.relnamespace "
        "where n.nspname = 'public' and c.relforcerowsecurity "
        "and c.relname = any(%s)",
        (list(tables),),
    ).fetchall()
    return [row[0] for row in rows]

# ---------------------------------------------------------------------------
# 迁移工具
# ---------------------------------------------------------------------------

def _json_columns(conn, table: str) -> dict[str, str]:
    """目标表的 json/jsonb 列。psycopg 读出来是 dict/list，写回要显式包装。"""
    rows = conn.execute(
        "select column_name, data_type from information_schema.columns "
        "where table_schema = 'public' and table_name = %s",
        (table,),
    ).fetchall()
    return {
        name: data_type
        for name, data_type in rows
        if data_type in ('json', 'jsonb')
    }

def _wrap_json(value, data_type: str | None):
    if not isinstance(value, (dict, list)):
        return value
    if data_type == 'jsonb':
        return Jsonb(value)
    if data_type == 'json':
        return Json(value)
    return value
def _stream_insert(
    src,
    dst,
    *,
    table: str,
    columns: Sequence[str],
    select_sql: str,
    batch_size: int,
    dry_run: bool,
) -> int:
    placeholders = ", ".join(["%s"] * len(columns))
    insert_sql = (
        "insert into " + table + " (" + ", ".join(columns) + ") "
        "values (" + placeholders + ") on conflict do nothing"
    )
    read = 0
    inserted = 0
    cur = src.cursor(name="mig_" + table)
    cur.itersize = batch_size
    write = None if dry_run else dst.cursor()
    json_cols = {} if dry_run else _json_columns(dst, table)
    try:
        cur.execute(select_sql)
        batch: list[tuple] = []
        for row in cur:
            read += 1
            if dry_run:
                continue
            batch.append(
                tuple(
                    _wrap_json(value, json_cols.get(name))
                    for name, value in zip(columns, row)
                )
            )
            if len(batch) >= batch_size:
                write.executemany(insert_sql, batch)
                inserted += max(0, write.rowcount)
                batch.clear()
        if batch:
            write.executemany(insert_sql, batch)
            inserted += max(0, write.rowcount)
    finally:
        cur.close()
        if write is not None:
            write.close()
    return read if dry_run else inserted
def _copy_table(src, dst, table: str, wanted: Sequence[str], order: str, batch_size: int, dry_run: bool) -> int:
    src_cols = _table_columns(src, table)
    common = [col for col in wanted if col in src_cols]
    if not common:
        return 0
    select_sql = (
        "select " + ", ".join(common) + " from " + table + " order by " + order
    )
    return _stream_insert(
        src,
        dst,
        table=table,
        columns=common,
        select_sql=select_sql,
        batch_size=batch_size,
        dry_run=dry_run,
    )

def _derived_memory_rows_sql(has_created: bool, has_updated: bool) -> str:
    created = "coalesce(c.created_at, now())" if has_created else "now()"
    updated = "coalesce(c.updated_at, now())" if has_updated else "now()"
    return (
        "select c.id, c.tenant_id, c.user_id, c.agent_state,"
        "       coalesce(c.agent_state_version, 0),"
        "       coalesce(c.agent_state_updated_at, " + updated + "),"
        "       null::uuid, " + created + ", " + updated +
        "  from conversations c"
        " where c.agent_state is not null"
        "   and c.agent_state::text not in ('{}', 'null')"
    )

def _derived_run_results_sql(chat_cols: set[str], has_meta: bool) -> str:
    run_type = "coalesce(r.run_type, 'research')" if "run_type" in chat_cols else "'research'"
    turn = "r.turn" if "turn" in chat_cols else "null::integer"
    meta = "coalesce(m.meta, '{}'::jsonb)" if has_meta else "'{}'::jsonb"
    return (
        "select r.id, r.tenant_id, r.user_id, r.conversation_id, r.message_id, "
        + run_type + ", "
        "case when m.status in ('done', 'degraded') then m.status else r.status end, "
        "coalesce(m.content, ''), '{}'::jsonb, " + meta + ", " + turn + ", "
        "null::uuid, r.error_code, r.error_message, "
        "coalesce(r.finished_at, now()), now()"
        "  from chat_runs r"
        "  left join messages m"
        "    on m.id = r.message_id and m.tenant_id = r.tenant_id"
        " where r.status in ('done', 'failed', 'cancelled')"
    )

def _question_turn_rows(src) -> list[tuple[str, str | None, int | None]]:
    rows = src.execute(
        "with assistant as ("
        "  select id, conversation_id, created_at,"
        "         row_number() over ("
        "           partition by conversation_id order by created_at, id"
        "         ) as turn"
        "    from messages"
        "   where role = 'assistant'"
        ")"
        "select a.id,"
        "       (select mu.content from messages mu"
        "         where mu.conversation_id = a.conversation_id"
        "           and mu.role = 'user'"
        "           and (mu.created_at, mu.id) <= (a.created_at, a.id)"
        "         order by mu.created_at desc, mu.id desc"
        "         limit 1),"
        "       a.turn"
        "  from assistant a"
    ).fetchall()
    return [(str(row[0]), row[1], int(row[2]) if row[2] is not None else None) for row in rows]

def _backfill_run_context(dst, rows: Sequence[tuple[str, str | None, int | None]], batch_size: int) -> None:
    if not rows:
        return
    sql = (
        "update chat_runs"
        "   set question = coalesce(question, %s),"
        "       turn = coalesce(turn, %s)"
        " where id = %s"
    )
    payload = [(question, turn, run_id) for run_id, question, turn in rows]
    with dst.cursor() as write:
        for start in range(0, len(payload), batch_size):
            write.executemany(sql, payload[start : start + batch_size])

def _set_session_event_sequence(dst) -> None:
    row = dst.execute(
        "select pg_get_serial_sequence('session_events', 'id')"
    ).fetchone()
    if not row or not row[0]:
        return
    seq = row[0]
    has_rows = dst.execute("select exists(select 1 from session_events)").fetchone()[0]
    dst.execute(
        "select setval(%s, coalesce((select max(id) from session_events), 1), %s)",
        (seq, bool(has_rows)),
    )

def _disable_force_rls(dst, tables: Sequence[str], enabled: bool) -> None:
    verb = "force" if enabled else "no force"
    for table in tables:
        if not _table_exists(dst, table):
            continue
        dst.execute("alter table " + table + " " + verb + " row level security")

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def _validate_agent_state(src) -> None:
    if not _table_exists(src, "conversations"):
        return
    cols = _table_columns(src, "conversations")
    if "agent_state" not in cols:
        return
    from agentscope.state import AgentState

    rows = src.execute(
        "select id, agent_state from conversations"
        " where agent_state is not null"
        "   and agent_state::text not in ('{}', 'null')"
    ).fetchall()
    bad: list[str] = []
    for conversation_id, raw in rows:
        try:
            AgentState.model_validate(raw)
        except Exception as exc:  # noqa: BLE001 - 迁移脚本需要汇总所有坏行
            bad.append(str(conversation_id) + ": " + type(exc).__name__ + " " + str(exc))
    if bad:
        raise SystemExit(
            "conversations.agent_state 存在无法反序列化的数据，已中止（目标库未改动）：\n  "
            + "\n  ".join(bad[:10])
        )

def _preflight(src, source_tables: Sequence[str]) -> None:
    missing = [table for table in source_tables if not _table_exists(src, table)]
    if missing:
        raise SystemExit(
            "源库缺少表：" + repr(sorted(missing))
            + "。请先把旧单库升级到最新迁移（infra/sql/legacy）。"
        )
    forced = _forced_tables(src, [t for t in source_tables if t in FORCE_RLS_GUARD])
    if forced and not _can_bypass_rls(src):
        raise SystemExit(
            "源库这些表启用了 FORCE RLS，而当前连接账号不能 BYPASSRLS："
            + repr(sorted(forced))
            + "。请用管理员账号（--source-url 或 PG_ADMIN_URL）执行迁移，"
            "否则会静默漏掉其他租户的数据。"
        )

def _copy_api(src, dst, tables, batch_size: int, dry_run: bool) -> dict[str, int]:
    stats: dict[str, int] = {}
    for table, columns, order in tables:
        stats[table] = _copy_table(src, dst, table, columns, order, batch_size, dry_run)
    return stats

def _copy_agent(src, dst, batch_size: int, dry_run: bool) -> dict[str, int]:
    stats: dict[str, int] = {}
    for table, columns, order in AGENT_TABLES:
        stats[table] = _copy_table(src, dst, table, columns, order, batch_size, dry_run)

    for table, columns, order in OPTIONAL_AGENT_TABLES:
        if not _table_exists(src, table):
            stats[table] = 0
            continue
        stats[table] = _copy_table(src, dst, table, columns, order, batch_size, dry_run)

    # 旧库若还没有 conversation_memories / run_results，就从 conversations / messages 推导。
    conv_cols = _table_columns(src, "conversations") if _table_exists(src, "conversations") else set()
    if "agent_state" in conv_cols:
        stats["conversation_memories(derived)"] = _stream_insert(
            src,
            dst,
            table="conversation_memories",
            columns=[
                "conversation_id", "tenant_id", "user_id", "agent_state",
                "agent_state_version", "agent_state_updated_at",
                "last_processed_message_id", "created_at", "updated_at",
            ],
            select_sql=_derived_memory_rows_sql(
                "created_at" in conv_cols, "updated_at" in conv_cols
            ),
            batch_size=batch_size,
            dry_run=dry_run,
        )

    chat_cols = _table_columns(src, "chat_runs")
    msg_cols = _table_columns(src, "messages")
    if msg_cols:
        stats["run_results(derived)"] = _stream_insert(
            src,
            dst,
            table="run_results",
            columns=[
                "run_id", "tenant_id", "user_id", "conversation_id", "message_id",
                "run_type", "status", "answer", "usage", "meta", "turn", "artifact_id",
                "error_code", "error_message", "created_at", "updated_at",
            ],
            select_sql=_derived_run_results_sql(chat_cols, "meta" in msg_cols),
            batch_size=batch_size,
            dry_run=dry_run,
        )

    if not dry_run:
        _backfill_run_context(dst, _question_turn_rows(src), batch_size)
        _set_session_event_sequence(dst)
    return stats

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把单库数据拆到 api_db / agent_db")
    parser.add_argument(
        "--source-url",
        default=os.getenv("DATABASE_URL", ""),
        help="旧单库连接串；默认 DATABASE_URL（仅迁移用，两个服务不再读取）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计源库行数，不写目标库")
    parser.add_argument("--batch-size", type=int, default=500)
    args = parser.parse_args(argv)
    batch_size = max(1, int(args.batch_size))

    source_url = make_url(args.source_url)
    api_target = Target("api", make_url(api_settings().api_database_url))
    agent_target = Target("agent", make_url(agent_settings().agent_database_url))
    if source_url.database in {None, "", "postgres"}:
        raise SystemExit("源库连接串无效：" + args.source_url)

    print("源库   :", source_url.render_as_string(hide_password=True))
    print("API 库 :", api_target.url.render_as_string(hide_password=True))
    print("Agent 库:", agent_target.url.render_as_string(hide_password=True))
    print("模式   :", "dry-run" if args.dry_run else "write")

    src = _connect(source_url, autocommit=False)
    try:
        src.execute("set transaction isolation level repeatable read read only")
        _preflight(src, [table for table, _, _ in API_TABLES] + [table for table, _, _ in AGENT_TABLES])
        print("校验 conversations.agent_state 反序列化 …")
        _validate_agent_state(src)

        if args.dry_run:
            print("\n源库行数：")
            for table, _, _ in API_TABLES + AGENT_TABLES:
                count = src.execute("select count(*) from " + table).fetchone()[0]
                print("  {:<22} {:>10}".format(table, count))
            src.rollback()
            return 0

        api_conn = _connect(api_target.url)
        agent_conn = _connect(agent_target.url)
        try:
            api_tables = [table for table, _, _ in API_TABLES if _table_exists(api_conn, table)]
            agent_tables = [
                table for table, _, _ in AGENT_TABLES + OPTIONAL_AGENT_TABLES
                if _table_exists(agent_conn, table)
            ]
            # 写目标库前临时关闭 FORCE RLS，提交前恢复；DDL 与数据在同一事务里，
            # 失败回滚会把 RLS 一起还原。
            _disable_force_rls(api_conn, api_tables, False)
            _disable_force_rls(agent_conn, agent_tables, False)
            try:
                print("\n迁移 API 库 …")
                api_stats = _copy_api(src, api_conn, API_TABLES, batch_size, False)
                print("迁移 Agent 库 …")
                agent_stats = _copy_agent(src, agent_conn, batch_size, False)
            finally:
                _disable_force_rls(api_conn, api_tables, True)
                _disable_force_rls(agent_conn, agent_tables, True)
            api_conn.commit()
            agent_conn.commit()
        except Exception:
            api_conn.rollback()
            agent_conn.rollback()
            raise
        finally:
            api_conn.close()
            agent_conn.close()
        src.rollback()

        print("\n写入行数：")
        for name, count in {**api_stats, **agent_stats}.items():
            print("  {:<28} {:>10}".format(name, count))
        print("\n完成。源库未改动；目标库可重复执行本脚本补齐。")
        return 0
    finally:
        src.close()

if __name__ == "__main__":
    raise SystemExit(main())
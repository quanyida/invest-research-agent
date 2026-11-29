# -*- coding: utf-8 -*-
"""运维脚本的真库 bug 回归测试。

这些用例来自一次真实 PostgreSQL 16 上执行 bootstrap / 迁移时暴露的问题：
`Connection.executemany` 不存在、JSONB 参数未适配、撤销角色成员用了 `to`、
PG15+ 的 public schema 不再默认授予 CREATE。全部用假连接覆盖，不需要数据库。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

bootstrap_db = _load("bootstrap_db")
migrate_split_db = _load("migrate_split_db")

def _sql_text(node) -> str:
    """把 psycopg 的 Composable 拆成可断言的 SQL 文本。"""
    if isinstance(node, sql.Composed):
        return "".join(_sql_text(part) for part in node._obj)
    if isinstance(node, sql.Identifier):
        return '"' + node._obj[0] + '"'
    if isinstance(node, sql.SQL):
        return node._obj
    return str(node)

class _SinkCursor:
    def __init__(self, sink: list):
        self.sink = sink

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, params=None):
        self.sink.append(statement)

class _Admin:
    def __init__(self):
        self.statements: list = []

    def cursor(self):
        return _SinkCursor(self.statements)

def _service(name: str, role: str):
    url = make_url(
        "postgresql+psycopg://" + role + ":pw@127.0.0.1:55432/invest_" + name
    )
    return bootstrap_db.ServiceDB(name, role, url, ROOT / "infra" / "sql" / name)

def test_revoke_membership_uses_from_not_to():
    admin = _Admin()
    bootstrap_db._set_auth_membership(admin, _service("api", "invest_api"), False)
    assert _sql_text(admin.statements[0]) == 'revoke "invest_auth" from "invest_api"'

def test_grant_membership_uses_to():
    admin = _Admin()
    bootstrap_db._set_auth_membership(admin, _service("api", "invest_api"), True)
    assert _sql_text(admin.statements[0]) == 'grant "invest_auth" to "invest_api"'

def test_agent_service_is_not_touched_by_membership_window():
    admin = _Admin()
    bootstrap_db._set_auth_membership(admin, _service("agent", "invest_agent"), True)
    assert admin.statements == []

class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)

class _MigrationConnection:
    def __init__(self, applied, table_exists=True):
        self.applied = applied
        self.table_exists = table_exists

    def execute(self, statement):
        if "to_regclass" in statement:
            return _Result([("schema_migrations",)] if self.table_exists else [(None,)])
        return _Result([(name,) for name in self.applied])

def test_bootstrap_detects_incremental_migrations_on_complete_schema():
    service = _service("api", "invest_api")
    applied = {path.name for path in bootstrap_db._migration_files(service)}
    applied.remove("009_submission_recovery.sql")

    assert bootstrap_db._migrations_pending(_MigrationConnection(applied), service)

def test_bootstrap_skips_admin_window_when_all_migrations_applied():
    service = _service("api", "invest_api")
    applied = {path.name for path in bootstrap_db._migration_files(service)}

    assert not bootstrap_db._migrations_pending(_MigrationConnection(applied), service)

def test_bootstrap_requires_admin_window_without_migration_table():
    service = _service("api", "invest_api")

    assert bootstrap_db._migrations_pending(_MigrationConnection(set(), False), service)

def test_connect_privileges_are_tightened_per_database():
    admin = _Admin()
    services = [_service("api", "invest_api"), _service("agent", "invest_agent")]
    bootstrap_db._ensure_connect_privileges(admin, services)
    statements = [_sql_text(item) for item in admin.statements]
    assert statements == [
        'revoke connect on database "invest_api" from public',
        'grant connect on database "invest_api" to "invest_api"',
        'revoke connect on database "invest_agent" from public',
        'grant connect on database "invest_agent" to "invest_agent"',
    ]

def test_auth_owner_migration_grants_create_on_public():
    text = (
        ROOT / "infra" / "sql" / "api" / "004_auth_owner.sql"
    ).read_text(encoding="utf-8")
    grant_at = text.index("grant usage, create on schema public to invest_auth")
    alter_at = text.index("alter function %s owner to invest_auth")
    assert grant_at < alter_at, "必须先授予 CREATE，否则 ALTER FUNCTION 会 permission denied"

class _RowCursor:
    def __init__(self, rows):
        self._rows = rows
        self.itersize = 0
        self.closed = False

    def execute(self, statement):
        self.statement = statement

    def __iter__(self):
        return iter(self._rows)

    def close(self):
        self.closed = True

class _Writer:
    def __init__(self, sink: list):
        self.sink = sink
        self.rowcount = 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def executemany(self, statement, batch):
        self.sink.append((statement, list(batch)))

    def close(self):
        pass

class _Source:
    def __init__(self, rows):
        self._rows = rows
        self._cursor = None

    def cursor(self, name=None):
        self._cursor = _RowCursor(self._rows)
        return self._cursor

class _Destination:
    """刻意不实现 executemany：psycopg 的 Connection 本来就没有这个方法。"""

    def __init__(self):
        self.batches: list = []
        self.writers = 0

    def cursor(self):
        self.writers += 1
        return _Writer(self.batches)

def test_stream_insert_writes_through_cursor(monkeypatch):
    monkeypatch.setattr(
        migrate_split_db, "_json_columns", lambda conn, table: {"meta": "jsonb"}
    )
    src = _Source([("m1", {"k": 1})])
    dst = _Destination()
    inserted = migrate_split_db._stream_insert(
        src,
        dst,
        table="messages",
        columns=["id", "meta"],
        select_sql="select id, meta from messages",
        batch_size=10,
        dry_run=False,
    )
    assert inserted == 1
    statement, batch = dst.batches[0]
    assert statement.startswith("insert into messages")
    assert batch[0][0] == "m1"
    assert isinstance(batch[0][1], Jsonb)

def test_stream_insert_dry_run_writes_nothing(monkeypatch):
    monkeypatch.setattr(migrate_split_db, "_json_columns", lambda conn, table: {})
    src = _Source([("m1", None)])
    dst = _Destination()
    read = migrate_split_db._stream_insert(
        src,
        dst,
        table="messages",
        columns=["id", "meta"],
        select_sql="select id, meta from messages",
        batch_size=10,
        dry_run=True,
    )
    assert read == 1
    assert dst.batches == []
    assert dst.writers == 0

def test_backfill_run_context_writes_through_cursor():
    dst = _Destination()
    migrate_split_db._backfill_run_context(
        dst, [("run-1", "问题", 3)], batch_size=10
    )
    statement, batch = dst.batches[0]
    assert "update chat_runs" in statement
    assert batch == [("问题", 3, "run-1")]

def test_reconcile_grant_follows_owner_transfer():
    text = (
        ROOT / "infra" / "sql" / "api" / "007_reconcile.sql"
    ).read_text(encoding="utf-8")
    alter_at = text.index("alter function pending_reconcile_messages(integer) owner to invest_auth")
    grant_at = text.index(
        "grant execute on function pending_reconcile_messages(integer) to invest_api"
    )
    assert alter_at < grant_at, (
        "ALTER FUNCTION ... OWNER TO 会撤销旧 owner 的显式授权，"
        "grant 必须放在转交 owner 之后"
    )

def test_reconcile_execute_repair_migration_grants_api():
    text = (
        ROOT / "infra" / "sql" / "api" / "008_reconcile_execute_grant.sql"
    ).read_text(encoding="utf-8")
    assert (
        "grant execute on function pending_reconcile_messages(integer) to invest_api"
        in text
    )

def test_bootstrap_membership_window_covers_all_migrations():
    source = (SCRIPTS / "bootstrap_db.py").read_text(encoding="utf-8")
    main_at = source.index("def main() -> int:")
    body = source[main_at:]
    grant_at = body.index("_set_auth_membership(admin, service, True)")
    apply_at = body.index("_apply_service(service)")
    revoke_at = body.index("_set_auth_membership(admin, service, False)")
    assert grant_at < apply_at < revoke_at, (
        "增量迁移同样需要 auth 授权窗口；grant 必须在所有 _apply_service 之前，"
        "revoke 必须在 finally 中覆盖全部迁移"
    )
    assert "finally:" in body[grant_at:revoke_at]
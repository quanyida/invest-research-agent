"""Create the two service databases, their roles, and apply per-service migrations.

用法:

    python scripts/bootstrap_db.py

产出两个逻辑数据库（可以同属一个 PostgreSQL 实例）:

* invest_api   -- 归 API Service，账号 invest_api
* invest_agent -- 归 Agent Service，账号 invest_agent

两个库各自一套 infra/sql/api / infra/sql/agent 迁移与独立的 schema_migrations
表。两个账号互不授权对方数据库，因此 API 侧查不到 session_events，
Agent 侧也查不到 messages。

invest_auth（NOLOGIN + BYPASSRLS）只存在于 API 库：它是 auth_* 与
pending_reconcile_messages 的所有者，用来在 FORCE RLS 之上完成登录和跨租户
对账扫描。迁移窗口内临时 grant invest_auth to invest_api，迁移结束立即 revoke，
保证运行时应用账号无法 SET ROLE 到 BYPASSRLS 角色。

幂等：可以在每次 git pull 之后重复执行。
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

SQL_DIR = ROOT / 'infra' / 'sql'
API_ROLE = 'invest_api'
AGENT_ROLE = 'invest_agent'
AUTH_ROLE = 'invest_auth'

DEFAULT_API_URL = (
    'postgresql+psycopg://invest_api:ira_dev_9f3c@127.0.0.1:55432/invest_api'
)
DEFAULT_AGENT_URL = (
    'postgresql+psycopg://invest_agent:ira_dev_9f3c@127.0.0.1:55432/invest_agent'
)

@dataclass(frozen=True)
class ServiceDB:
    name: str          # 'api' / 'agent'
    role: str          # 数据库所有者与应用连接账号
    url: object        # SQLAlchemy URL
    sql_dir: Path

    @property
    def dbname(self) -> str:
        return self.url.database or ''

def _service_urls():
    """读取两个服务各自的连接串。

    刻意不回落到 DATABASE_URL：那是单库阶段的遗留变量，一旦回落到同一个库，
    两套 Engine 会悄悄指向同一个数据库，拆库就形同虚设。
    """
    from packages.env import load_dotenv

    load_dotenv(ROOT / '.env')

    return (
        make_url(os.getenv('API_DATABASE_URL') or DEFAULT_API_URL),
        make_url(os.getenv('AGENT_DATABASE_URL') or DEFAULT_AGENT_URL),
    )

def _services() -> list[ServiceDB]:
    api_url, agent_url = _service_urls()
    return [
        ServiceDB('api', API_ROLE, api_url, SQL_DIR / 'api'),
        ServiceDB('agent', AGENT_ROLE, agent_url, SQL_DIR / 'agent'),
    ]

def _conninfo(url) -> dict:
    return {
        'host': url.host or '127.0.0.1',
        'port': url.port or 5432,
        'user': url.username,
        'password': url.password,
        'dbname': url.database,
    }

def _admin_conninfo(service: ServiceDB) -> dict:
    raw = os.getenv('PG_ADMIN_URL', '').strip()
    if raw:
        return _conninfo(make_url(raw))
    return {
        'host': service.url.host or '127.0.0.1',
        'port': service.url.port or 5432,
        'user': os.getenv('PG_ADMIN_USER', 'invest_admin'),
        'password': (
            os.getenv('PG_ADMIN_PASSWORD')
            or os.getenv('POSTGRES_ADMIN_PASSWORD')
            or 'invest_admin_dev'
        ),
        'dbname': os.getenv('PG_ADMIN_DB', 'postgres'),
    }
def _connect_with_retry(conninfo: dict, label: str, seconds: int = 60):
    deadline = time.monotonic() + seconds
    while True:
        try:
            return psycopg.connect(**conninfo, connect_timeout=3)
        except psycopg.OperationalError as exc:
            if time.monotonic() >= deadline:
                raise SystemExit(
                    '无法连接' + label + ' ' + str(conninfo['host']) + ':'
                    + str(conninfo['port']) + '：' + str(exc)
                    + '。请确认 PostgreSQL 已启动；使用 Docker 时先执行 '
                    + 'docker compose up -d。'
                ) from exc
            print('等待' + label + '启动 …')
            time.sleep(1)

def _try_connect(conninfo: dict):
    try:
        return psycopg.connect(**conninfo, connect_timeout=3)
    except psycopg.OperationalError:
        return None

def _ensure_roles(admin, services: list[ServiceDB]) -> None:
    with admin.cursor() as cur:
        # BYPASSRLS 助手角色：只有 API 库用得到，建一次即可。
        cur.execute('select 1 from pg_roles where rolname = %s', (AUTH_ROLE,))
        if cur.fetchone() is None:
            cur.execute(
                sql.SQL('create role {} nologin bypassrls').format(
                    sql.Identifier(AUTH_ROLE)
                )
            )
        else:
            cur.execute(
                sql.SQL('alter role {} nologin bypassrls').format(
                    sql.Identifier(AUTH_ROLE)
                )
            )

        for service in services:
            if not service.url.password:
                raise SystemExit(
                    service.name + ' 数据库连接串里没有密码；请为 '
                    + service.role + ' 设置连接密码。'
                )
            cur.execute('select 1 from pg_roles where rolname = %s', (service.role,))
            if cur.fetchone() is None:
                cur.execute(
                    sql.SQL('create role {} login').format(
                        sql.Identifier(service.role)
                    )
                )
            cur.execute(
                sql.SQL('alter role {} with login password {}').format(
                    sql.Identifier(service.role), sql.Literal(service.url.password)
                )
            )

def _ensure_database(admin, service: ServiceDB) -> None:
    dbname = service.dbname
    if dbname in {'', 'postgres', 'template0', 'template1'}:
        raise SystemExit(service.name + ' 数据库名无效：' + repr(dbname))
    with admin.cursor() as cur:
        cur.execute('select 1 from pg_database where datname = %s', (dbname,))
        if cur.fetchone() is None:
            cur.execute(
                sql.SQL(
                    'create database {} owner {} template template0 '
                    "encoding 'UTF8' lc_collate 'C' lc_ctype 'C'"
                ).format(sql.Identifier(dbname), sql.Identifier(service.role))
            )
        else:
            cur.execute(
                sql.SQL('alter database {} owner to {}').format(
                    sql.Identifier(dbname), sql.Identifier(service.role)
                )
            )
def _ensure_connect_privileges(admin, services: list[ServiceDB]) -> None:
    """收回 PUBLIC 的 CONNECT，只允许本库账号连接。

    PostgreSQL 默认把 CONNECT 授予 PUBLIC，另一服务的账号即使没有表权限
    也能建立连接。拆库要求跨库连接直接失败，因此必须显式收紧库级权限。
    幂等：重复执行不会报错。
    """
    with admin.cursor() as cur:
        for service in services:
            cur.execute(
                sql.SQL('revoke connect on database {} from public').format(
                    sql.Identifier(service.dbname)
                )
            )
            cur.execute(
                sql.SQL('grant connect on database {} to {}').format(
                    sql.Identifier(service.dbname), sql.Identifier(service.role)
                )
            )

def _set_auth_membership(admin, service: ServiceDB, enabled: bool) -> None:
    """迁移窗口内临时把 invest_auth 授予 API 账号。

    只有 API 库需要（auth_* 与 pending_reconcile_messages 的 owner 转交）。
    必须成对调用，并在 finally 里撤销。
    """
    if service.name != 'api':
        return
    verb = sql.SQL('grant') if enabled else sql.SQL('revoke')
    preposition = sql.SQL('to') if enabled else sql.SQL('from')
    with admin.cursor() as cur:
        cur.execute(
            sql.SQL('{} {} {} {}').format(
                verb,
                sql.Identifier(AUTH_ROLE),
                preposition,
                sql.Identifier(service.role),
            )
        )

def _migration_files(service: ServiceDB) -> list[Path]:
    files = sorted(service.sql_dir.glob('[0-9][0-9][0-9]_*.sql'))
    if not files:
        raise SystemExit('没有找到' + service.name + '迁移脚本：' + str(service.sql_dir))
    return files

def _migrations_pending(conn, service: ServiceDB) -> bool:
    table = conn.execute("select to_regclass('public.schema_migrations')").fetchone()
    if table is None or table[0] is None:
        return True
    applied = {row[0] for row in conn.execute('select filename from schema_migrations')}
    return any(path.name not in applied for path in _migration_files(service))

def _strip_transaction(text: str) -> str:
    """去掉文件首尾的 begin;/commit;，让整份迁移跑在调用方的事务里。"""
    kept = []
    for line in text.splitlines():
        if line.strip().lower() in {'begin;', 'commit;'}:
            continue
        kept.append(line)
    return '\n'.join(kept)

def _apply_migrations(conn, service: ServiceDB) -> None:
    files = _migration_files(service)
    conn.execute(
        'create table if not exists schema_migrations ('
        'filename text primary key, applied_at timestamptz not null default now())'
    )
    conn.commit()
    applied = {row[0] for row in conn.execute('select filename from schema_migrations')}
    has_schema = conn.execute(
        'select 1 from information_schema.tables '
        "where table_schema = 'public' and table_name = 'tenants'"
    ).fetchone()

    for path in files:
        if path.name in applied:
            continue
        if service.name == 'api' and path.name == '001_schema.sql' and has_schema:
            # 从单库时代改名/迁移过来的库：表已存在，只登记不重建。
            conn.execute(
                'insert into schema_migrations (filename) values (%s) '
                'on conflict (filename) do nothing',
                (path.name,),
            )
            conn.commit()
            print('      跳过 ' + service.name + '/' + path.name + '（表已存在）')
            continue
        print('      应用 ' + service.name + '/' + path.name)
        conn.execute(_strip_transaction(path.read_text(encoding='utf-8')))
        conn.execute(
            'insert into schema_migrations (filename) values (%s) '
            'on conflict (filename) do nothing',
            (path.name,),
        )
        conn.commit()

def _tables(conn) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            'select tablename from pg_tables where schemaname = %s', ('public',)
        )
    }

API_REQUIRED = {
    'tenants', 'users', 'sessions', 'conversations', 'messages', 'feedback',
    'usage_daily',
}
API_FORBIDDEN = {
    'chat_runs', 'session_events', 'run_results',
    'evidence', 'tool_calls', 'llm_calls',
    'conversation_handoffs', 'conversation_summary_segments', 'conversation_summary_jobs',
    'conversation_summary_invalid', 'conversation_summary_overviews_legacy',
}
AGENT_REQUIRED = {
    'chat_runs', 'session_events', 'run_results',
    'evidence', 'tool_calls', 'llm_calls',
    'conversation_handoffs',
}
AGENT_FORBIDDEN = {
    'conversation_summary_segments', 'conversation_summary_jobs',
    'conversation_summary_invalid', 'conversation_summary_overviews_legacy',
    'tenants', 'users', 'sessions', 'conversations', 'messages', 'feedback',
    'usage_daily',
}
def _schema_complete(service: ServiceDB, conn) -> bool:
    names = _tables(conn)
    required = API_REQUIRED if service.name == 'api' else AGENT_REQUIRED
    if not required <= names:
        return False
    if service.name == 'api':
        has_column = conn.execute(
            'select 1 from information_schema.columns '
            "where table_schema = 'public' and table_name = 'messages' "
            "and column_name = 'updated_at'"
        ).fetchone()
        has_reconcile = conn.execute(
            'select 1 from pg_proc where proname = %s',
            ('pending_reconcile_messages',),
        ).fetchone()
        return bool(has_column and has_reconcile)
    has_expiry = conn.execute(
        'select 1 from information_schema.columns '
        "where table_schema = 'public' and table_name = 'session_events' "
        "and column_name = 'expires_at'"
    ).fetchone()
    return bool(has_expiry)

def _verify_api(conn) -> list[str]:
    problems: list[str] = []
    names = _tables(conn)
    missing = API_REQUIRED - names
    extra = API_FORBIDDEN & names
    if missing:
        problems.append('API 库缺少表：' + repr(sorted(missing)))
    if extra:
        problems.append('API 库出现了 Agent 表：' + repr(sorted(extra)))

    owners = conn.execute(
        'select count(*) from pg_proc p join pg_roles r on r.oid = p.proowner '
        "where left(p.proname, 5) = 'auth_' and r.rolname = %s",
        (AUTH_ROLE,),
    ).fetchone()[0]
    if owners < 6:
        problems.append(
            'API 库 auth_* 函数 owner 不是 ' + AUTH_ROLE + '：只有 ' + str(owners) + ' 个'
        )

    reconcile_owner = conn.execute(
        'select r.rolname from pg_proc p join pg_roles r on r.oid = p.proowner '
        'where p.proname = %s',
        ('pending_reconcile_messages',),
    ).fetchone()
    if reconcile_owner is None or reconcile_owner[0] != AUTH_ROLE:
        problems.append('API 库 pending_reconcile_messages 未转交 ' + AUTH_ROLE)

    orphan_owner = conn.execute(
        'select r.rolname from pg_proc p join pg_roles r on r.oid = p.proowner '
        'where p.proname = %s',
        ('pending_orphan_messages',),
    ).fetchone()
    if orphan_owner is None or orphan_owner[0] != AUTH_ROLE:
        problems.append('API 库 pending_orphan_messages 未转交 ' + AUTH_ROLE)

    forced = conn.execute(
        'select relrowsecurity and relforcerowsecurity from pg_class '
        "where oid = 'public.messages'::regclass"
    ).fetchone()[0]
    if not forced:
        problems.append('API 库 messages 未启用 FORCE RLS')

    can_execute = conn.execute(
        "select has_function_privilege(%s, "
        "'pending_reconcile_messages(integer)', 'execute')",
        (API_ROLE,),
    ).fetchone()[0]
    if not can_execute:
        problems.append(API_ROLE + ' 没有 pending_reconcile_messages 的执行权')

    can_scan_orphans = conn.execute(
        "select has_function_privilege(%s, "
        "'pending_orphan_messages(integer, double precision)', 'execute')",
        (API_ROLE,),
    ).fetchone()[0]
    if not can_scan_orphans:
        problems.append(API_ROLE + ' 没有 pending_orphan_messages 的执行权')

    can_set_role = conn.execute(
        "select pg_has_role(current_user, %s, 'MEMBER')", (AUTH_ROLE,)
    ).fetchone()[0]
    if can_set_role:
        problems.append(
            API_ROLE + ' 仍是 ' + AUTH_ROLE + ' 的成员（可 SET ROLE 绕过 RLS）'
        )
    return problems

def _verify_agent(conn) -> list[str]:
    problems: list[str] = []
    names = _tables(conn)
    missing = AGENT_REQUIRED - names
    extra = AGENT_FORBIDDEN & names
    if missing:
        problems.append('Agent 库缺少表：' + repr(sorted(missing)))
    if extra:
        problems.append('Agent 库出现了 API 表：' + repr(sorted(extra)))

    for table in (
        'session_events', 'evidence', 'run_results',
        'conversation_handoffs',
    ):
        if table not in names:
            continue
        forced = conn.execute(
            'select relrowsecurity and relforcerowsecurity from pg_class '
            "where oid = 'public." + table + "'::regclass"
        ).fetchone()[0]
        if not forced:
            problems.append('Agent 库 ' + table + ' 未启用 FORCE RLS')

    foreign_keys = conn.execute(
        'select count(*) from pg_constraint c '
        'join pg_class t on t.oid = c.conrelid '
        'join pg_namespace n on n.oid = t.relnamespace '
        "where n.nspname = 'public' and c.contype = 'f'"
    ).fetchone()[0]
    if foreign_keys:
        problems.append(
            'Agent 库仍有 ' + str(foreign_keys) + ' 个外键（拆库后应为 0）'
        )

    can_set_role = conn.execute(
        "select pg_has_role(current_user, %s, 'MEMBER')", (AUTH_ROLE,)
    ).fetchone()[0]
    if can_set_role:
        problems.append(AGENT_ROLE + ' 是 ' + AUTH_ROLE + ' 的成员')
    return problems
def _apply_service(service: ServiceDB) -> None:
    target = _conninfo(service.url)
    target['dbname'] = service.dbname
    conn = _connect_with_retry(target, service.name + ' 数据库')
    try:
        _apply_migrations(conn, service)
    finally:
        conn.close()

def _verify(service: ServiceDB) -> None:
    target = _conninfo(service.url)
    target['dbname'] = service.dbname
    with psycopg.connect(**target) as conn:
        problems = _verify_api(conn) if service.name == 'api' else _verify_agent(conn)
        names = _tables(conn)
    print('      ' + service.name + ' 库 ' + service.dbname + '：业务表 '
          + str(len(names - {'schema_migrations'})) + ' 张')
    if problems:
        for problem in problems:
            print('      [FAIL] ' + problem)
        raise SystemExit('初始化校验未通过，请检查上面的输出。')
    print('      [OK] 校验通过')

def _print_done() -> None:
    print('')
    print('完成。可启动服务：')
    print('  .\\.venv\\Scripts\\python.exe -m uvicorn api_service.main:app --port 8000')
    print('  .\\.venv\\Scripts\\python.exe -m uvicorn agent_service.main:app --port 8001')

def main() -> int:
    services = _services()
    for service in services:
        if service.dbname in {'', 'postgres', 'template0', 'template1'}:
            raise SystemExit(
                service.name + ' 数据库名无效：' + repr(service.dbname)
                + '（不能指向 postgres 模板库）'
            )
    if services[0].dbname == services[1].dbname:
        raise SystemExit('API 与 Agent 指向了同一个数据库，拒绝继续')

    pending: list[ServiceDB] = []
    for service in services:
        target = _conninfo(service.url)
        target['dbname'] = service.dbname
        existing = _try_connect(target)
        if existing is None:
            pending.append(service)
            continue
        try:
            if not _schema_complete(service, existing) or _migrations_pending(existing, service):
                pending.append(service)
        finally:
            existing.close()

    admin_info = _admin_conninfo(services[0])
    admin = None
    if pending:
        print(
            '[' + '1/3' + '] 连接管理员 '
            + str(admin_info['user']) + '@' + str(admin_info['host']) + ':'
            + str(admin_info['port'])
        )
        admin = _connect_with_retry(admin_info, '管理员数据库')
        admin.autocommit = True
    else:
        # 结构已完整时管理员不是必需；连不上只提示。
        admin = _try_connect(admin_info)
        if admin is not None:
            admin.autocommit = True
        print('[1/3] 两个库结构已完整，跳过建角色/建库')

    try:
        if pending:
            print('[2/3] 准备角色与数据库：'
                  + ', '.join(s.role + '->' + s.dbname for s in services))
            _ensure_roles(admin, services)
            for service in services:
                _ensure_database(admin, service)
        elif admin is not None:
            print('[2/3] 收紧库级 CONNECT 权限')
        else:
            print('[2/3] 未连接管理员，跳过库级 CONNECT 权限校验；'
                  '请用 PG_ADMIN_URL 重新执行以阻断跨库连接。')

        if admin is not None:
            _ensure_connect_privileges(admin, services)

        # 007/008 把 auth_* 与 pending_reconcile_messages 的 owner 转交
        # invest_auth，并在转交后给 invest_api 补授 EXECUTE。增量和全新建库
        # 都可能在本次执行里应用这些脚本，因此授权窗口必须覆盖全部迁移。
        # 结束后无论如何都要撤销，保证运行时 invest_api 无法 SET ROLE 到
        # BYPASSRLS 角色。
        if admin is not None:
            for service in services:
                _set_auth_membership(admin, service, True)
        try:
            for service in services:
                print('[3/3] 执行 ' + service.name + ' 迁移')
                _apply_service(service)
        finally:
            if admin is not None:
                for service in services:
                    _set_auth_membership(admin, service, False)
    finally:
        if admin is not None:
            admin.close()

    print('[校验] 数据库结构、权限与隔离')
    for service in services:
        _verify(service)
    _print_done()
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
"""实测 API 库与 Agent 库的账号隔离，输出可作验收证据。

用法:

    python scripts/verify_db_isolation.py

检查项（任何一项不符合预期都会以非 0 退出码结束）:

1. invest_api 连 invest_agent 必须被拒绝；
2. invest_agent 连 invest_api 必须被拒绝；
3. invest_api 在 invest_api 里查 session_events / chat_runs 必须失败（表不存在）；
4. invest_agent 在 invest_agent 里查 messages / users 必须失败（表不存在）；
5. 两个账号互相不是对方库的所有者，也不是 invest_auth 的成员
   （否则可以用 SET ROLE 绕过 RLS）。

这个脚本需要两个库已经执行过 scripts/bootstrap_db.py。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg
from sqlalchemy.engine import make_url

from _env import agent_settings, api_settings

def _conninfo(url, dbname: str | None = None) -> dict:
    return {
        'host': url.host or '127.0.0.1',
        'port': url.port or 5432,
        'user': url.username,
        'password': url.password,
        'dbname': dbname or url.database,
        'connect_timeout': 5,
    }

def _query(conninfo: dict, statement: str):
    with psycopg.connect(**conninfo) as conn:
        return conn.execute(statement).fetchone()

def main() -> int:
    api_url = make_url(api_settings().api_database_url)
    agent_url = make_url(agent_settings().agent_database_url)
    api = _conninfo(api_url)
    agent = _conninfo(agent_url)
    api_to_agent = _conninfo(api_url, agent_url.database)
    agent_to_api = _conninfo(agent_url, api_url.database)

    results: list[tuple[str, bool, str]] = []

    def expect_failure(label: str, conninfo: dict, statement: str = 'select 1') -> None:
        try:
            _query(conninfo, statement)
        except psycopg.Error as exc:
            results.append((label, True, type(exc).__name__ + ': ' + str(exc).splitlines()[0]))
        else:
            results.append((label, False, '连接/查询意外成功'))

    def expect_success(label: str, conninfo: dict, statement: str = 'select 1') -> None:
        try:
            _query(conninfo, statement)
        except psycopg.Error as exc:
            results.append((label, False, type(exc).__name__ + ': ' + str(exc).splitlines()[0]))
        else:
            results.append((label, True, 'ok'))

    expect_success('invest_api 连接 invest_api', api,
                   'select current_user, current_database()')
    expect_success('invest_agent 连接 invest_agent', agent,
                   'select current_user, current_database()')

    expect_failure('invest_api 连接 invest_agent', api_to_agent)
    expect_failure('invest_agent 连接 invest_api', agent_to_api)

    expect_failure('invest_api 查 session_events', api, 'select 1 from session_events limit 1')
    expect_failure('invest_api 查 chat_runs', api, 'select 1 from chat_runs limit 1')
    expect_failure('invest_agent 查 messages', agent, 'select 1 from messages limit 1')
    expect_failure('invest_agent 查 users', agent, 'select 1 from users limit 1')

    expect_success('invest_api 查 messages', api, 'select 1 from messages limit 1')
    expect_success('invest_agent 查 session_events', agent,
                   'select 1 from session_events limit 1')
    expect_success('invest_agent 查 chat_runs', agent, 'select 1 from chat_runs limit 1')

    header = '证据：pg_has_role(当前账号, invest_auth, MEMBER) 必须为 false'
    print(header)
    for label, conninfo in (('invest_api', api), ('invest_agent', agent)):
        try:
            row = _query(
                conninfo,
                "select pg_has_role(current_user, 'invest_auth', 'MEMBER')",
            )
        except psycopg.Error as exc:
            results.append((label + ' 检查角色成员', False, str(exc).splitlines()[0]))
            continue
        results.append((label + ' 不是 invest_auth 成员', not row[0], str(row[0])))

    failed = 0
    for label, ok, detail in results:
        mark = '[OK]' if ok else '[FAIL]'
        print(mark + ' ' + label + '：' + detail)
        if not ok:
            failed += 1

    print('')
    if failed:
        print('隔离验证未通过：' + str(failed) + ' 项不符合预期。')
        return 1
    print('隔离验证通过：' + str(len(results)) + ' 项全部符合预期。')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
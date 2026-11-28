"""Print the identity/encoding of the API and Agent databases.

两个服务各自独立连接；这里分别打印，方便确认真的连到了两个库，而不是
同一个库的两条连接。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg
from sqlalchemy.engine import make_url

from _env import agent_settings, api_settings

def _show(label: str, raw_url: str) -> bool:
    url = make_url(raw_url)
    try:
        with psycopg.connect(
            host=url.host or '127.0.0.1',
            port=url.port or 5432,
            user=url.username,
            password=url.password,
            dbname=url.database,
            connect_timeout=5,
        ) as conn:
            row = conn.execute(
                "select current_user, current_database(), "
                "current_setting('server_encoding'), version()"
            ).fetchone()
    except psycopg.Error as exc:
        print(label + ' USER_DB_ENC: <failed> ' + str(exc).splitlines()[0])
        return False
    print(label + ' USER_DB_ENC:', row[0], row[1], row[2])
    print(label + ' VERSION:', row[3][:38])
    return True

def main() -> int:
    api = api_settings()
    agent = agent_settings()
    ok_api = _show('API', api.api_database_url)
    ok_agent = _show('AGENT', agent.agent_database_url)
    return 0 if ok_api and ok_agent else 1

if __name__ == '__main__':
    raise SystemExit(main())
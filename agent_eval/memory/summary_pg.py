"""Eval-only database bootstrap. Never accepts a caller-supplied DSN."""
from contextlib import contextmanager
from pathlib import Path
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

from .paths import ROOT


@contextmanager
def disposable_db(pg_bin=None):
    def binary(name):
        candidate = (Path(pg_bin).resolve() / (name + (".exe" if os.name == "nt" else ""))) if pg_bin else shutil.which(name)
        if not candidate or not Path(candidate).is_file():
            raise RuntimeError(f"PostgreSQL {name} not found; provide --pg-bin")
        return str(candidate)

    initdb, ctl = binary("initdb"), binary("pg_ctl")
    with tempfile.TemporaryDirectory(prefix="mem-eval-") as directory:
        sandbox = Path(directory)
        admin_pw = secrets.token_hex(20)
        pwfile = sandbox / "fixture-pw"
        pwfile.write_text(admin_pw + "\n", encoding="ascii")
        base = sandbox / "pg"
        subprocess.run([initdb, "-D", str(base), "-U", "fixture_admin", "-A", "scram-sha-256",
                        "--pwfile", str(pwfile), "-E", "UTF8", "--locale=C"],
                       check=True, stdout=subprocess.DEVNULL)
        pwfile.unlink()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        def dsn(role, password, db):
            return f"postgresql+psycopg://{role}:{password}@127.0.0.1:{port}/{db}"
        settings = dict(
            API_DATABASE_URL=dsn("invest_api", secrets.token_hex(20), "invest_api"),
            AGENT_DATABASE_URL=dsn("invest_agent", secrets.token_hex(20), "invest_agent"),
            PG_ADMIN_URL=dsn("fixture_admin", admin_pw, "postgres"),
            AGENT_INTERNAL_TOKEN=secrets.token_hex(20),
            # Explicitly skip application fallback to an existing .env or other database.
            CONVERSATION_SUMMARY_ENABLED="1",
        )
        env = os.environ | settings
        command = [ctl, "-D", str(base), "-w"]
        init = [*command, "-l", str(sandbox / "pg.log"), "-o", f"-h 127.0.0.1 -p {port} -k ''", "start"]
        if os.name == "nt":
            init[-2] = f"-h 127.0.0.1 -p {port}"
        subprocess.run(init, check=True, stdout=subprocess.DEVNULL)
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts/bootstrap_db.py")], check=True,
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
            with patch.dict(os.environ, settings):
                yield
        finally:
            subprocess.run([*command, "-m", "fast", "stop"], check=True, stdout=subprocess.DEVNULL)

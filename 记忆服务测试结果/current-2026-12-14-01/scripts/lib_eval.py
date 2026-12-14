"""当前记忆服务验收公共库（只读配置，不落密钥）。

所有脚本从仓库 .env / services/memory-service/.env 读取真实部署配置；
交付物只记录模型、维度、开关等非敏感字段。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
import psycopg
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
ROOT = HERE.parents[2]
NS = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

ALIASES = {
    "600519": ["600519", "贵州茅台", "茅台"],
    "300750": ["300750", "宁德时代"],
    "300308": ["300308", "中际旭创"],
    "300502": ["300502", "新易盛"],
    "002594": ["002594", "比亚迪"],
    "00700": ["00700", "00700.HK", "腾讯"],
    "NVDA": ["NVDA", "英伟达"],
    "000001": ["000001"],
    "AI算力": ["AI算力", "算力"],
    "CPO": ["CPO"],
    "腾讯概念": ["腾讯概念"],
    "光伏": ["光伏"],
}

STANCE_WORDS = {
    "bullish": ["bullish", "看多", "看好", "乐观", "买入", "加仓"],
    "bearish": ["bearish", "看空", "看跌", "不买", "不碰", "减半", "减仓", "谨慎"],
    "neutral": ["neutral", "中性", "中立", "合理"],
}

DIM_WORDS = {
    "fundamental": ["fundamental", "基本面", "业绩", "增长", "盈利"],
    "valuation": ["valuation", "估值", "PE", "市盈率", "贵"],
    "buy_intent": ["buy_intent", "买入", "买", "仓位", "加仓", "减仓", "不买"],
    "horizon": ["horizon", "长期", "短期", "时间"],
    "risk": ["risk", "风险", "贵"],
    "style": ["style", "风格"],
    "sector": ["sector", "行业", "板块"],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
            v = v[1:-1]
        out[k.strip()] = v
    return out


def config() -> dict[str, Any]:
    mem = load_env(ROOT / "services/memory-service/.env")
    root = load_env(ROOT / ".env")
    api = load_env(ROOT / ".env.example")
    api_dsn = api.get("API_DATABASE_URL") or os.environ.get("API_DATABASE_URL", "")
    if not api_dsn:
        raise RuntimeError("API_DATABASE_URL 未配置：请在 .env.example 或环境变量中提供，避免把口令写入评测脚本")
    return {
        "memory_base": "http://127.0.0.1:8765",
        "mcp_url": "http://127.0.0.1:8766/mcp",
        "api_base": "http://127.0.0.1:8000",
        "memory_dsn": mem["MEMSVC_DATABASE_URL"],
        "api_dsn": api_dsn.replace("postgresql+psycopg://", "postgresql://"),
        "internal_token": mem["MEMSVC_API_INTERNAL_TOKEN"],
        "embedding_model": mem.get("MEMSVC_EMBEDDING_MODEL", ""),
        "embedding_dim": mem.get("MEMSVC_EMBEDDING_DIM", ""),
        "llm_model": mem.get("MEMSVC_LLM_MODEL", ""),
        "api_version": "1.0.0",
        "dream_enabled": mem.get("MEMSVC_DREAM_ENABLED", ""),
        "dream_idle_seconds": mem.get("MEMSVC_DREAM_IDLE_HOURS", ""),
        "dream_min_notes": mem.get("MEMSVC_DREAM_MIN_NOTES", ""),
        "root_model": root.get("LLM_MODEL", ""),
    }


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def uid_for(name: str) -> str:
    return str(uuid.uuid5(NS, "current-eval/user/" + name))


def rid_for(cid: str, prefix: str) -> str:
    return str(uuid.uuid5(NS, prefix + "/" + cid))


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, autocommit=True)


def scope_cur(cur, tenant_id: str, user_id: str) -> None:
    cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
    cur.execute("SELECT set_config('app.user_id', %s, false)", (str(user_id),))


def fetchall(dsn: str, sql: str, params: tuple = (), scope: tuple[str, str] | None = None) -> list[dict[str, Any]]:
    with connect(dsn) as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        if scope:
            scope_cur(cur, *scope)
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def fetchone(dsn: str, sql: str, params: tuple = (), scope: tuple[str, str] | None = None) -> dict[str, Any] | None:
    rows = fetchall(dsn, sql, params, scope)
    return rows[0] if rows else None


def execute(dsn: str, statements: list[tuple[str, tuple]], scope: tuple[str, str] | None = None) -> None:
    with connect(dsn) as conn, conn.cursor() as cur:
        if scope:
            scope_cur(cur, *scope)
        for sql, params in statements:
            cur.execute(sql, params)


def http_json(method: str, url: str, *, payload: Any = None, headers: dict[str, str] | None = None,
              params: dict[str, Any] | None = None, timeout: float = 30.0, retries: int = 2) -> tuple[int, Any]:
    last = None
    for i in range(retries + 1):
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as c:
                r = c.request(method, url, json=payload, headers=headers, params=params)
                try:
                    body = r.json()
                except Exception:
                    body = {"text": r.text[:500]}
                return r.status_code, body
        except Exception as exc:  # noqa: BLE001
            last = exc
            if i < retries:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"HTTP {method} {url} 失败: {type(last).__name__}: {last}")


def internal_headers(cfg: dict[str, Any], tenant_id: str, user_id: str) -> dict[str, str]:
    return {
        "x-internal-token": cfg["internal_token"],
        "x-tenant-id": tenant_id,
        "x-user-id": user_id,
    }


async def mcp_call(url: str, headers: dict[str, str], tool: str, args: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(headers=headers, timeout=30.0, trust_env=False) as hc:
        async with streamable_http_client(url, http_client=hc) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, args)
    sc = getattr(result, "structured_content", None)
    if not isinstance(sc, dict):
        sc = {}
    text = "\n".join(getattr(i, "text", "") for i in (getattr(result, "content", []) or []))
    return {
        "is_error": bool(getattr(result, "is_error", False)),
        "structured": sc,
        "text": text,
    }


def run_mcp(url: str, headers: dict[str, str], tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return asyncio.run(mcp_call(url, headers, tool, args))


def job_ids_for_request(dsn: str, request_id: str, tenant_id: str, user_id: str) -> list[str]:
    rows = fetchall(dsn, """
        SELECT id::text AS id FROM memory_jobs_v3
        WHERE tenant_id=%s AND user_id=%s AND payload->>'request_id'=%s ORDER BY id
    """, (tenant_id, user_id, request_id))
    return [r["id"] for r in rows]


def wait_jobs(cfg: dict[str, Any], job_ids: list[str], tenant_id: str, user_id: str,
              timeout_s: float = 240.0) -> list[dict[str, Any]]:
    deadline = time.time() + timeout_s
    out: dict[str, dict[str, Any]] = {}
    while time.time() < deadline:
        pending = []
        for jid in job_ids:
            status, body = http_json("GET", f"{cfg['memory_base']}/v3/jobs/{jid}",
                                     params={"user_id": user_id, "tenant_id": tenant_id})
            if status == 200:
                out[jid] = body
                if body.get("status") in ("pending", "running"):
                    pending.append(jid)
            else:
                out[jid] = {"status": "http_error", "http": status, "body": body}
        if not pending:
            break
        time.sleep(1.5)
    for jid in job_ids:
        out.setdefault(jid, {"status": "timeout"})
    return [out[j] for j in job_ids]


def norm(s: Any) -> str:
    s = str(s or "").lower()
    return re.sub(r"[\s,，。；;：:、（）()\[\]]+", "", s)


def has_all(text: Any, terms: list[str] | None, *, require_norm: bool = True) -> bool:
    t = norm(text) if require_norm else str(text or "")
    for term in terms or []:
        needle = norm(term) if require_norm else str(term)
        if needle and needle not in t:
            return False
    return True


def subject_ok(expected: str | None, text: str) -> bool:
    if not expected:
        return True
    aliases = ALIASES.get(expected, [expected])
    t = norm(text)
    return any(norm(a) in t for a in aliases)


def stance_ok(expected: str | None, text: str) -> bool:
    if not expected:
        return True
    words = STANCE_WORDS.get(expected, [expected])
    t = norm(text)
    return any(norm(w) in t for w in words)


def dim_ok(expected: str | None, actual: str | None, text: str) -> bool:
    if not expected:
        return True
    t = norm(actual or "") + "|" + norm(text)
    words = DIM_WORDS.get(expected, [expected])
    return any(norm(w) in t for w in words)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class Tracer:
    def __init__(self, path: Path):
        self.path = path
        self.path.write_text("", encoding="utf-8")

    def add(self, phase: str, **kw: Any) -> None:
        rec = {"ts": now_iso(), "phase": phase}
        rec.update(kw)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "<redacted>")
    return text

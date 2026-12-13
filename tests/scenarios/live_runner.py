"""测试执行器（Agent Loop，B 方案）。

按剧本逐轮发问 -> 等回答 -> 判回答与 DB -> 过则下一轮，不过则停。

设计见 docs/记忆服务-会话历史与多源召回方案-v1.md 第 17 节。

用法：
    python tests/scenarios/live_runner.py --scenario s02
    python tests/scenarios/live_runner.py --scenario s02 --dry-run      # 只打印问题，不烧 token
    python tests/scenarios/live_runner.py --scenario s02 --max-turns 3  # 只跑到第 3 轮
    python tests/scenarios/live_runner.py --scenario s02 --skip-judge   # 只跑不判
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(__file__).resolve().parent / ".state"

BASE = "http://127.0.0.1:8000"
PASSWORD = "live_pass_123"
TENANT_NAME = "live test"

MEM_DSN = "postgresql://invest_agent:jjzbV2YS41hubdXvT1Fa77Ck@127.0.0.1:55433/invest_agent"
API_DSN = "postgresql://invest_api:ira_dev_9f3c@127.0.0.1:55432/invest_api"
AGENT_DSN = "postgresql://invest_agent:ira_dev_9f3c@127.0.0.1:55432/invest_agent"

MEMORY_TOOLS = {"memory_search", "conversation_search", "conversation_read", "session_overview"}


# ---------------------------------------------------------------- 配置 / 身份


def load_env() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


def load_scenario(name: str) -> dict:
    hits = glob.glob(str(Path(__file__).resolve().parent / f"{name}*.json"))
    if not hits:
        raise SystemExit(f"找不到剧本: {name}")
    return json.loads(Path(hits[0]).read_text(encoding="utf-8"))


def questions_of(scenario: dict) -> list[str]:
    if "sessions" in scenario:
        raise SystemExit("跨会话剧本（sessions 结构）暂不支持逐轮执行，先跑单会话剧本")
    return [str(t.get("content") or "").strip() for t in scenario.get("turns") or []]


# ---------------------------------------------------------------- 工具层：HTTP


def bootstrap(client: httpx.Client) -> dict:
    email = f"live_{uuid.uuid4().hex[:10]}@local.test"
    r = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "tenant_name": TENANT_NAME},
    )
    if r.status_code not in (200, 201):
        raise SystemExit(f"register failed {r.status_code}: {r.text[:300]}")

    r = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    if r.status_code != 200:
        raise SystemExit(f"login failed {r.status_code}: {r.text[:300]}")
    principal = r.json()
    user = principal.get("user") or {}
    tenant = principal.get("tenant") or {}
    tenant_id = str(tenant.get("id") or principal.get("tenant_id") or "")
    user_id = str(user.get("id") or principal.get("user_id") or "")
    if not tenant_id or not user_id:
        raise SystemExit(f"登录返回缺 tenant_id/user_id: {r.text[:300]}")

    r = client.post("/api/v1/conversations", json={"title": "live runner"})
    if r.status_code not in (200, 201):
        raise SystemExit(f"create conversation failed {r.status_code}: {r.text[:300]}")
    conv_id = str(r.json().get("id") or "")

    print(f"[bootstrap] tenant={tenant_id} user={user_id} conv={conv_id}")
    return {"tenant_id": tenant_id, "user_id": user_id, "conversation_id": conv_id, "email": email}


def parse_sse(body: str) -> dict:
    """解析 SSE：返回 answer / meta / usage / tools / error。

    delta_reset 表示前面的 delta 作废（工具调用前会先 reset），必须清空。
    """
    answer: list[str] = []
    meta: dict = {}
    usage: dict = {}
    tools: list[str] = []
    error = None
    for block in body.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event = None
        data_line = None
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_line = line[5:].strip()
        if data_line is None:
            continue
        try:
            data = json.loads(data_line)
        except json.JSONDecodeError:
            continue
        if event == "delta":
            answer.append(str(data.get("text") or data.get("content") or ""))
        elif event == "delta_reset":
            answer.clear()
        elif event == "meta":
            meta = data
        elif event == "usage":
            usage = data
        elif event == "tool_start":
            name = str(data.get("tool") or "")
            if name:
                tools.append(name)
        elif event in {"error", "failed"}:
            error = json.dumps(data, ensure_ascii=False)[:400]
    return {
        "answer": "".join(answer),
        "meta": meta,
        "usage": usage,
        "tools": tools,
        "error": error,
    }


def wait_turn_ready(ident: dict, max_seconds: float = 75.0) -> bool:
    """等上一条 assistant 消息真正落成 done。

    SSE 的 done 事件早于消息状态更新（实测 turn1 差约 19 秒），这段时间里
    chat.py 的 busy 检查会命中 status in ('queued','running')，直接 409。
    """
    deadline = time.monotonic() + max_seconds
    waited_at = None
    while time.monotonic() < deadline:
        rows = _rows(
            API_DSN,
            "select status, created_at from messages where conversation_id = %(conv)s"
            " and role = 'assistant' order by created_at desc limit 1",
            {"conv": ident["conversation_id"]},
            rls=(ident["tenant_id"], ident["user_id"]),
        )
        if not rows:
            return True
        # 黑名单更稳：done 之外还有 degraded（降级完成）、failed、cancelled 都算已结束
        if str(rows[0]["status"]) not in {"queued", "running", "pending", "streaming"}:
            if waited_at is not None:
                print(f"[ready] 上一轮落库完成，等了 {time.monotonic() - waited_at:.1f}s")
            return True
        if waited_at is None:
            waited_at = time.monotonic()
        time.sleep(1.0)
    return False


def ask(client: httpx.Client, ident: dict, question: str, sse_path: Path, retries: int = 3) -> dict:
    payload = {
        "message": question,
        "conversation_id": ident["conversation_id"],
        "client_request_id": str(uuid.uuid4()),
    }
    for attempt in range(retries):
        started = time.monotonic()
        try:
            with client.stream("POST", "/api/v1/chat", json=payload, timeout=600.0) as resp:
                if resp.status_code != 200:
                    body = resp.read().decode("utf-8", "ignore")[:500]
                    # 409 = 上一个 run 还没释放，等一会儿重试
                    if resp.status_code in (409, 503) and attempt < retries - 1:
                        print(f"[ask] {resp.status_code} busy, retry {attempt + 1}/{retries}")
                        time.sleep(5.0 * (attempt + 1))
                        continue
                    return {"ok": False, "status": resp.status_code, "error": body, "seconds": 0}
                body = "".join(resp.iter_text())
        except httpx.HTTPError as exc:
            if attempt < retries - 1:
                print(f"[ask] http error {exc}, retry {attempt + 1}/{retries}")
                time.sleep(5.0)
                continue
            return {"ok": False, "status": -1, "error": repr(exc), "seconds": 0}

        sse_path.write_text(body, encoding="utf-8")
        parsed = parse_sse(body)
        return {
            "ok": bool(parsed["answer"]) and parsed["error"] is None,
            "answer": parsed["answer"],
            "meta": parsed["meta"],
            "usage": parsed["usage"],
            "tools": parsed["tools"],
            "error": parsed["error"],
            "seconds": round(time.monotonic() - started, 2),
        }
    return {"ok": False, "status": 409, "error": "busy after retries", "seconds": 0}


# ---------------------------------------------------------------- 工具层：DB


def _rows(dsn: str, sql: str, params: dict, rls: tuple[str, str] | None = None) -> list[dict]:
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            if rls:
                conn.execute(
                    "select set_config('app.tenant_id', %s, false),"
                    " set_config('app.user_id', %s, false)",
                    rls,
                )
            with conn.cursor() as cur:
                cur.execute(sql, params)
                if cur.description:
                    cols = [d[0] for d in cur.description]
                    return [dict(zip(cols, row)) for row in cur.fetchall()]
                return []
    except Exception as exc:  # noqa: BLE001 - 观测失败不阻断执行
        print(f"[db] 查询失败（继续跑）: {exc}")
        return []


def memories_since(ts: datetime) -> list[dict]:
    return _rows(
        MEM_DSN,
        "select id::text id, kind, source, content, episode_id::text episode_id,"
        " session_id, created_at from memories where created_at >= %(ts)s order by created_at",
        {"ts": ts},
    )


def blocks_since(ts: datetime) -> list[dict]:
    return _rows(
        MEM_DSN,
        "select id, conversation_id, array_length(message_ids,1) n_msg, topics,"
        " summary, embedding is not null has_vec, created_at"
        " from session_blocks where created_at >= %(ts)s order by created_at",
        {"ts": ts},
    )


def messages_since(ts: datetime, ident: dict) -> list[dict]:
    return _rows(
        API_DSN,
        "select id::text, role, left(content,120) head, meta->>'turn' turn, status"
        " from messages where conversation_id = %(conv)s and created_at >= %(ts)s"
        " order by created_at",
        {"conv": ident["conversation_id"], "ts": ts},
        rls=(ident["tenant_id"], ident["user_id"]),
    )


def run_state(ident: dict) -> dict:
    rows = _rows(
        AGENT_DSN,
        "select status, error_code, turn, created_at, finished_at from chat_runs"
        " where conversation_id = %(conv)s order by created_at desc limit 1",
        {"conv": ident["conversation_id"]},
        rls=(ident["tenant_id"], ident["user_id"]),
    )
    return rows[0] if rows else {}


def mcp_log_since(ts: datetime) -> list[dict]:
    """表未建时返回空，L2 溯源不可用。"""
    return _rows(
        MEM_DSN,
        "select tool, args, result_count, result_ids, latency_ms, error_code"
        " from mcp_call_log where created_at >= %(ts)s order by created_at",
        {"ts": ts},
    )


def wait_until_stable(ts: datetime, seconds: float = 8.0) -> tuple[list[dict], list[dict]]:
    """写入是异步的（on_reply 里 create_task），轮询到条数不再变化。"""
    deadline = time.monotonic() + seconds
    last = (-1, -1)
    mems: list[dict] = []
    blocks: list[dict] = []
    while time.monotonic() < deadline:
        mems = memories_since(ts)
        blocks = blocks_since(ts)
        now = (len(mems), len(blocks))
        if now == last:
            break
        last = now
        time.sleep(1.0)
    return mems, blocks


# ---------------------------------------------------------------- 判断层


JUDGE_SYSTEM = """你是记忆系统的验收员。给你一轮对话的问题、回答、本轮新写入的记忆与块，
判断两件事，只输出 JSON。

【answer_ok】回答是否切题、给出实质内容、没有明显错误。
  若给了期望：还须满足 must_say_any 中至少一条命中、must_not_say 中一条都不出现。

【memory_ok】写入记忆的 content 是否都能在本轮问答里找到依据。
  出现原文没有的限定条件、具体数值、工具调用描述，即为污染。
  本轮没有写入时，memory_ok = true。

输出：
{"answer_ok":true/false,"memory_ok":true/false,"pass":true/false,
 "missing":[],"banned":[],"polluted":[],"reason":"不超过60字"}

pass = answer_ok 且 memory_ok。"""


def judge(
    question: str,
    answer: str,
    mems: list[dict],
    blocks: list[dict],
    expect: dict | None,
    meta: dict,
) -> dict:
    import dataclasses

    from agent_service.infrastructure.llm.client import LlmClient

    body = {
        "question": question,
        "answer": answer[:3000],
        "expect": expect or {"note": "垫轮：只要求切题、不空、不报错"},
        "new_memories": [
            {"kind": m.get("kind"), "source": m.get("source"), "content": str(m.get("content"))[:240]}
            for m in mems
        ],
        "new_blocks": [
            {"topics": b.get("topics"), "summary": str(b.get("summary"))[:240]} for b in blocks
        ],
        "meta": {
            "route": (meta or {}).get("route"),
            "route_reason": (meta or {}).get("route_reason"),
            "needs_recall": (meta or {}).get("needs_recall"),
            "window": (meta or {}).get("window"),
            "history_turns": (meta or {}).get("history_turns"),
            "history_complete": (meta or {}).get("history_complete"),
            "memory_hits": (meta or {}).get("memory_hits"),
            "memory_tools": (meta or {}).get("memory_tools"),
            "llm_calls": (meta or {}).get("llm_calls"),
        },
    }
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": json.dumps(body, ensure_ascii=False)},
    ]
    try:
        client = LlmClient()
        # 判分是语义活，全局 .env 关了思考会把判据退化成模式匹配，这里单独开
        client.settings = dataclasses.replace(client.settings, llm_enable_thinking=True)
        resp = client.complete(
            messages,
            purpose="scenario_judge",
            max_tokens=800,
            temperature=0.0,
            timeout=45.0,
            max_attempts=1,
        )
        text = str(resp.content or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            data = json.loads(text[start : end + 1])
            data.setdefault("pass", bool(data.get("answer_ok")) and bool(data.get("memory_ok")))
            return data
        return {"pass": False, "answer_ok": False, "memory_ok": False, "reason": f"判分解析失败: {text[:80]}"}
    except Exception as exc:  # noqa: BLE001
        return {"pass": False, "answer_ok": False, "memory_ok": False, "reason": f"判分调用失败: {exc}"}


# ---------------------------------------------------------------- 主循环


def tools_in(names: list[str]) -> set[str]:
    """从 tool_start 事件名里取记忆类工具（mcp__memory__xxx / xxx）。"""
    out = set()
    for raw in names or []:
        n = str(raw).replace("mcp__memory__", "").replace("mcp__", "")
        if n in MEMORY_TOOLS:
            out.add(n)
    return out


def run(scenario_path: str, max_turns: int, dry_run: bool, skip_judge: bool, base: str) -> int:
    scenario = load_scenario(scenario_path)
    questions = questions_of(scenario)
    stem = scenario.get("id") or "scenario"
    probe_turn = int(scenario.get("probe_turn") or len(questions))
    expect = scenario.get("expect")

    print(f"[scenario] {stem} | {scenario.get('name')} | 问题 {len(questions)} 条 | probe @ {probe_turn}")

    if dry_run:
        for i, q in enumerate(questions, 1):
            mark = " <probe>" if i == probe_turn else ""
            print(f"  {i:2d}{mark} {q}")
        return 0

    STATE.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []

    with httpx.Client(base_url=base, follow_redirects=True, timeout=60.0) as client:
        ident = bootstrap(client)
        for i, question in enumerate(questions, 1):
            if max_turns and i > max_turns:
                break
            print(f"\n--- turn {i}/{len(questions)} {'(probe)' if i == probe_turn else ''} {question[:60]}", flush=True)

            sse_path = STATE / f"{stem}.t{i}.sse"
            if not wait_turn_ready(ident):
                print(f"[turn {i}] 上一轮 {75}s 内未落库，停止")
                records.append({"turn": i, "question": question, "ok": False, "error": "previous turn not settled"})
                break
            mark = datetime.now(timezone.utc)
            a = ask(client, ident, question, sse_path)
            if not a.get("ok"):
                rec = {
                    "turn": i,
                    "question": question,
                    "ok": False,
                    "error": a.get("error"),
                    "status": a.get("status"),
                    "sse": str(sse_path),
                }
                records.append(rec)
                print(f"[turn {i}] 失败: {a.get('error')}")
                break

            mems, blocks = wait_until_stable(mark)
            meta = a.get("meta") or {}
            usage = a.get("usage") or {}
            context = meta.get("context") or {}
            route = meta.get("route") or {}
            planner = meta.get("planner") or {}
            memory_tools = sorted(tools_in(a.get("tools") or []))
            obs = {
                "route": route.get("kind") or route.get("route"),
                "route_reason": route.get("reason"),
                "planner_reason": planner.get("reason"),
                "needs_recall": planner.get("needs_recall"),
                "window": context.get("window"),
                "history_turns": context.get("history_turns"),
                "history_complete": context.get("history_complete"),
                "memory_hits": context.get("memory_hits"),
                "tools": a.get("tools") or [],
                "memory_tools": memory_tools,
                "llm_calls": usage.get("llm_calls"),
                "total_tokens": usage.get("total_tokens"),
            }
            rec = {
                "turn": i,
                "question": question,
                "answer": a["answer"],
                "seconds": a["seconds"],
                "meta": obs,
                "memories": [
                    {"kind": m.get("kind"), "source": m.get("source"), "content": m.get("content"), "id": m.get("id")}
                    for m in mems
                ],
                "blocks": [
                    {"topics": b.get("topics"), "summary": b.get("summary"), "n_msg": b.get("n_msg"), "has_vec": b.get("has_vec")}
                    for b in blocks
                ],
                "sse": str(sse_path),
            }

            if i == probe_turn and memory_tools:
                rec["l3_ok"] = True

            if not skip_judge:
                verdict = judge(question, a["answer"], mems, blocks, expect if i == probe_turn else None, obs)
                rec["verdict"] = verdict
                print(
                    f"[turn {i}] pass={verdict.get('pass')} answer={verdict.get('answer_ok')} "
                    f"memory={verdict.get('memory_ok')} mems={len(mems)} blocks={len(blocks)} "
                    f"memory_tools={memory_tools or '无'} {verdict.get('reason')}"
                )
                records.append(rec)
                if not verdict.get("pass"):
                    print(f"[STOP] 第 {i} 轮不通过，停止推进。")
                    break
            else:
                print(f"[turn {i}] answer {len(a['answer'])} 字, mems={len(mems)}, blocks={len(blocks)}")
                records.append(rec)

    live = STATE / f"{stem}.live.json"
    live.write_text(
        json.dumps(
            {"scenario": stem, "probe_turn": probe_turn, "expect": expect, "records": records},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    report = render(records, stem, probe_turn, expect)
    (STATE / f"{stem}.report.md").write_text(report, encoding="utf-8")
    print(f"\n[out] {live}")
    print(f"[out] {STATE / f'{stem}.report.md'}")

    failed = [r for r in records if r.get("verdict") and not r["verdict"].get("pass")]
    return 1 if failed or not records else 0


def render(records: list[dict], stem: str, probe_turn: int, expect: dict | None) -> str:
    lines = [f"# {stem} 执行报告", ""]
    lines.append("| 轮 | 路由 | history_turns | 记忆工具 | 写入记忆 | 块 | pass | 说明 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in records:
        if not r.get("ok", True):
            lines.append(f"| {r['turn']} | — | — | — | — | — | ❌ 链路失败 | {str(r.get('error'))[:40]} |")
            continue
        m = r.get("meta") or {}
        v = r.get("verdict") or {}
        mark = "★" if r["turn"] == probe_turn else ""
        lines.append(
            f"| {r['turn']}{mark} | {m.get('route')} | {m.get('history_turns')} | "
            f"{','.join(m.get('memory_tools') or []) or '—'} | {len(r.get('memories') or [])} | "
            f"{len(r.get('blocks') or [])} | {'✅' if v.get('pass') else '❌'} | {v.get('reason', '')} |"
        )
    write_turns = sum(1 for r in records if r.get("memories"))
    lines += [
        "",
        f"写入覆盖率：{write_turns}/{len(records)}（阈值 ≥ 70%）",
        "",
    ]
    if expect:
        lines.append(f"probe 期望：`{json.dumps(expect, ensure_ascii=False)[:600]}`")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="s02", help="剧本前缀，如 s02")
    ap.add_argument("--max-turns", type=int, default=0, help="只跑到第 N 轮")
    ap.add_argument("--dry-run", action="store_true", help="只打印问题，不调接口")
    ap.add_argument("--skip-judge", action="store_true", help="不调判分模型，只跑链路")
    ap.add_argument("--base", default=BASE)
    args = ap.parse_args()

    load_env()
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "services" / "agent-service"))
    return run(args.scenario, args.max_turns, args.dry_run, args.skip_judge, args.base)


if __name__ == "__main__":
    sys.exit(main())

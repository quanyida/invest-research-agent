"""端到端聊天冒烟 / 时延测量。

走真实链路：api-service(8000) -> agent-service(8001) -> worker -> LLM + HTTP Skills。
注册一个临时 dev 账号，逐条发问题，记录首个事件时间和终态时间。

用法：
    python scripts/e2e_chat_bench.py --repeat 3
    python scripts/e2e_chat_bench.py --questions "宁德时代最新毛利率" "贵州茅台市盈率"
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"

DEFAULT_QUESTIONS = [
    "PE 和 PB 分别是什么意思，投资里怎么用",
    "宁德时代最近一期的毛利率是多少",
    "贵州茅台现在的市盈率大概是多少",
    "中芯国际的主营业务构成是什么",
    "解释一下什么是戴维斯双击",
]

TERMINAL = {"done", "completed", "answer", "error", "run_detached", "finished", "end"}
TEXT_EVENTS = {"delta", "answer", "answer_delta", "final"}
TOOL_EVENTS = {"tool_start", "tool_end", "tool", "tool_call", "observation", "step", "tool_result"}


def register(client: httpx.Client) -> None:
    email = f"bench_{uuid.uuid4().hex[:10]}@local.test"
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "bench_pass_123", "tenant_name": "bench"},
    )
    if resp.status_code not in (200, 201):
        raise SystemExit(f"register failed: {resp.status_code} {resp.text[:300]}")
    print(f"registered {email}")


def resume_until_done(
    client: httpx.Client,
    message_id: str,
    after_seq: int,
    deadline: float,
) -> tuple[str | None, int, int]:
    """断流后接回放流，直到 done/error 或超时。

    返回 (终态事件名, 最终 seq, 续读到的 delta 字符数)。
    """
    seq = after_seq
    chars = 0
    last = None
    while time.monotonic() < deadline:
        try:
            with client.stream(
                "GET",
                f"/api/v1/messages/{message_id}/events",
                params={"after": seq},
                timeout=httpx.Timeout(10.0, read=90.0),
            ) as resp:
                if resp.status_code != 200:
                    time.sleep(0.5)
                    continue
                event_name = None
                for line in resp.iter_lines():
                    line = line.rstrip("\r")
                    if not line:
                        event_name = None
                        continue
                    if line.startswith("id:"):
                        head = line.split(":", 1)[1].strip()
                        if head.isdigit():
                            seq = int(head)
                    elif line.startswith("event:"):
                        event_name = line.split(":", 1)[1].strip()
                        last = event_name
                    elif line.startswith("data:") and event_name == "delta":
                        try:
                            obj = json.loads(line.split(":", 1)[1].strip())
                        except json.JSONDecodeError:
                            continue
                        chars += len(str(obj.get("text") or obj.get("content") or ""))
                    if event_name in {"done", "error", "completed", "end"}:
                        return event_name, seq, chars
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return last, seq, chars


def one_question(client: httpx.Client, question: str, raw_path: Path) -> dict:
    started = time.monotonic()
    first_event = None
    last_event = None
    events: list[tuple[str, float]] = []
    answer_chars = 0
    tool_events = 0
    code = None
    message = None
    message_id = None
    last_seq = 0
    detached = False

    payload = {"message": question}
    with client.stream("POST", "/api/v1/chat", json=payload, timeout=600.0) as resp:
        if resp.status_code != 200:
            body = resp.read().decode("utf-8", "ignore")[:400]
            return {
                "question": question,
                "ok": False,
                "http": resp.status_code,
                "error": body,
                "seconds": round(time.monotonic() - started, 2),
            }
        event_name = None
        for line in resp.iter_lines():
            now = time.monotonic() - started
            line = line.rstrip("\r")
            if not line:
                event_name = None
                continue
            if line.startswith("id:"):
                head = line.split(":", 1)[1].strip()
                if head.isdigit():
                    last_seq = int(head)
            elif line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
                if first_event is None:
                    first_event = now
                events.append((event_name, round(now, 2)))
                last_event = event_name
                with raw_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"q": question, "t": round(now, 2), "event": event_name}, ensure_ascii=False) + "\n")
            elif line.startswith("data:"):
                data = line.split(":", 1)[1].strip()
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if obj.get("message_id"):
                    message_id = str(obj["message_id"])
                if event_name in TEXT_EVENTS:
                    answer_chars += len(str(obj.get("text") or obj.get("content") or ""))
                if event_name in TOOL_EVENTS:
                    tool_events += 1
                if event_name == "error":
                    code = obj.get("code")
                    message = obj.get("message")
                if event_name == "run_detached":
                    detached = True
                    last_seq = int(obj.get("last_seq") or last_seq)
                    break
                if event_name in TERMINAL:
                    break

    detached_seconds = round(time.monotonic() - started, 2)
    if detached and message_id:
        final, seq, more = resume_until_done(
            client, message_id, last_seq, time.monotonic() + 420.0
        )
        last_event = final or last_event
        answer_chars += more
        events.append((f"resume->{final}", round(time.monotonic() - started, 2)))

    total = round(time.monotonic() - started, 2)
    return {
        "question": question,
        "ok": code is None and last_event == "done",
        "seconds": total,
        "detached_at": detached_seconds if detached else None,
        "first_event": round(first_event, 2) if first_event else None,
        "last_event": last_event,
        "events": len(events),
        "answer_chars": answer_chars,
        "tool_events": tool_events,
        "error_code": code,
        "error": message,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1, help="每个问题重复次数")
    parser.add_argument("--questions", nargs="*", default=None)
    parser.add_argument("--base", default=BASE)
    args = parser.parse_args()

    questions = args.questions or DEFAULT_QUESTIONS
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = Path(__file__).resolve().parent.parent / "reports"
    reports.mkdir(exist_ok=True)
    raw_path = reports / f"e2e_events_{stamp}.jsonl"

    results: list[dict] = []
    with httpx.Client(base_url=args.base, follow_redirects=True) as client:
        register(client)
        for question in questions:
            for attempt in range(args.repeat):
                print(f"\n>>> [{len(results) + 1}] {question}", flush=True)
                item = one_question(client, question, raw_path)
                results.append(item)
                print(json.dumps(item, ensure_ascii=False), flush=True)
                time.sleep(1.0)

    out = reports / f"e2e_result_{stamp}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = [r for r in results if r.get("ok")]
    print("\n" + "=" * 60)
    print(f"total {len(results)}  ok {len(ok)}  failed {len(results) - len(ok)}")
    if ok:
        secs = [r["seconds"] for r in ok]
        print(
            f"latency avg {statistics.mean(secs):.1f}s  "
            f"median {statistics.median(secs):.1f}s  "
            f"min {min(secs):.1f}s  max {max(secs):.1f}s"
        )
    for r in results:
        if not r.get("ok"):
            print(f"FAIL {r['question']} -> {r.get('error_code')} {r.get('error')}")
    print(f"result json: {out}")
    return 0 if len(ok) == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
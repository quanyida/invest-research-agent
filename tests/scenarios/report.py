# -*- coding: utf-8 -*-
"""三层判分并出报告。

- 工具层（机械）：must_call / must_not_call
- 召回层（机械）：工具返回里有没有 must_recall_any 的词
- 回答层（模型）：must_say_any 命中率 + must_not_say + rubric 交给独立 LLM 判

用法::

    python tests/scenarios/report.py --scenario s01 --user test-s01
    python tests/scenarios/report.py --all          # 汇总所有 .result.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / ".state"
ROOT = Path(__file__).resolve().parents[2]
MEM_TOOLS = ("memory_search", "conversation_search", "session_overview", "conversation_read")


def _core(name: str) -> str:
    text = str(name)
    return text.split("__")[-1] if text.startswith("mcp__") else text


def _results(items) -> list[dict]:
    if items:
        return items
    out = []
    for path in sorted(STATE_DIR.glob("*.result.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    return out


def _judge_llm(record: dict) -> dict:
    """第③层：独立 LLM 按 rubric 判。判分模型与主模型同款（qwen3.6-flash）。"""
    expect = record.get("expect") or {}
    base = os.getenv("LLM_BASE_URL", "").rstrip("/")
    key = os.getenv("LLM_API_KEY", "")
    model = os.getenv("LLM_MODEL", "qwen3.6-flash")
    if not base or not key:
        return {"pass": None, "reason": "未配置 LLM_BASE_URL / LLM_API_KEY，跳过模型判分"}

    prompt = f"""你是记忆回归测试的判分员。只判「回答层」，不要因为工具调用情况改判。

用户这一轮的问题：
{record['probe']}

判分要点（rubric）：
{expect.get('rubric', '（无）')}

回答里必须出现（任意命中即可视为提到了）：
{expect.get('must_say_any') or []}

回答里绝对不能出现（编造的历史个股等）：
{expect.get('must_not_say') or []}

模型这轮的回答：
{record['answer']}

要求：
1. 严格按 rubric 判，不因为回答流畅、结构漂亮而放宽。
2. 如果 rubric 要求说清具体条件，而回答只含糊地说"符合你的逻辑"，判不通过。
3. 你只看得到回答正文，看不到工具调用。**不要评价"有没有调用工具"**，那由另一层机械判分负责。
4. 只输出一个 JSON 对象，不要解释、不要 Markdown 代码块：
{{"pass": true 或 false, "missing": ["缺失项"], "reason": "一句话理由"}}"""

    try:
        resp = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 400,
                "extra_body": {"enable_thinking": False},
            },
            timeout=60.0,
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"].strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("{"):]
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1])
    except Exception as exc:  # noqa: BLE001
        return {"pass": None, "reason": f"判分调用失败: {type(exc).__name__}: {exc}"}


def judge(record: dict, use_llm: bool = True) -> dict:
    expect = record.get("expect") or {}
    calls = [_core(c) for c in record.get("tool_calls") or []]
    must_call = [_core(c) for c in expect.get("must_call") or []]
    must_not = [_core(c) for c in expect.get("must_not_call") or []]

    missed = [c for c in must_call if c not in calls]
    violated = [c for c in must_not if c in calls]
    tool_pass = not missed and not violated

    recall_words = expect.get("must_recall_any") or []
    blob = "\n".join(
        (r.get("output") if isinstance(r, dict) else str(r))
        for r in (record.get("tool_results") or [])
    )
    recalled = [w for w in recall_words if w in blob]
    recall_pass = (not recall_words) or bool(recalled)
    recall_ratio = f"{len(recalled)}/{len(recall_words)}" if recall_words else "-"

    say_words = expect.get("must_say_any") or []
    answer = record.get("answer") or ""
    said = [w for w in say_words if w in answer]
    banned = [w for w in (expect.get("must_not_say") or []) if w in answer]
    say_ratio = f"{len(said)}/{len(say_words)}" if say_words else "-"

    llm = _judge_llm(record) if use_llm else {"pass": None, "reason": "跳过"}

    overall = bool(tool_pass and recall_pass and not banned)
    if llm.get("pass") is False:
        overall = False
    return {
        "tool_pass": tool_pass,
        "tool_missed": missed,
        "tool_violated": violated,
        "calls": calls,
        "recall_pass": recall_pass,
        "recall_ratio": recall_ratio,
        "recall_hits": recalled,
        "say_ratio": say_ratio,
        "say_hits": said,
        "banned_hits": banned,
        "llm": llm,
        "overall": overall,
    }


def render(record: dict, verdict: dict) -> str:
    llm = verdict["llm"]
    line = lambda ok: "✅" if ok else "❌"  # noqa: E731
    rows = [
        f"## {record['scenario_id']}  探针第 {record['probe_turn']} 轮",
        "",
        f"- 问题：{record['probe']}",
        f"- 工具调用：{verdict['calls'] or '（无）'}",
        f"- 耗时：{record['elapsed_seconds']}s  窗口内历史：{record.get('history_window_messages')} 条",
        "",
        "| 层 | 结果 | 依据 |",
        "|---|---|---|",
        f"| 工具层 | {line(verdict['tool_pass'])} | 缺 {verdict['tool_missed'] or '无'}／越界 {verdict['tool_violated'] or '无'} |",
        f"| 召回层 | {line(verdict['recall_pass'])} | {verdict['recall_ratio']}  命中 {verdict['recall_hits'] or '无'} |",
        f"| 回答层·关键词 | {'—'} | must_say {verdict['say_ratio']}  命中 {verdict['say_hits'] or '无'}｜违禁 {verdict['banned_hits'] or '无'} |",
        f"| 回答层·模型 | {line(bool(llm.get('pass')))} | {llm.get('reason')} |",
        "",
        f"**总体：{line(verdict['overall'])} {'通过' if verdict['overall'] else '不通过'}**",
        "",
        "回答摘录：",
        "",
        (record.get("answer") or "")[:500].strip() or "（空）",
        "",
    ]
    return "\n".join(rows)


def _load_env() -> None:
    """复用 agent-service 的 .env 加载路径（它内部就 load_dotenv(ROOT/.env)）。"""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def main() -> None:
    _load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="")
    parser.add_argument("--user", default="test-s01")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--no-llm", action="store_true", help="只跑机械判分，不调模型")
    args = parser.parse_args()

    records = _results(None)
    if not args.all:
        records = [
            r for r in records
            if r["scenario_id"].lower() == args.scenario.lower()
            and r.get("user") == args.user
        ]
    if not records:
        raise SystemExit("没有可判分的 .result.json，先跑 probe.py")

    chunks = []
    for record in records:
        verdict = judge(record, use_llm=not args.no_llm)
        chunks.append(render(record, verdict))

    text = "\n".join(chunks)
    out = STATE_DIR / ("report_all.md" if args.all else
                       f"{records[0]['scenario_id']}_{args.user}.report.md")
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"→ {out}")


if __name__ == "__main__":
    main()
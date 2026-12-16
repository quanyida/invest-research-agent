"""离线回放：把 runs/*.traces.json 还原成 TurnTrace，重跑全部断言。

为什么要有这个：真实链路一次跑 15 轮要 8 分钟、几十万 token。
失败之后想复核"到底是哪一层挂了"，绝不该再烧一遍。

用法：
    python -m core.replay runs/memory_conflict_001.traces.json cases/memory_conflict.yaml
    python -m core.replay runs/memory_conflict_001.traces.json cases/memory_conflict.yaml --no-judge

--no-judge 会跳过裁判，只跑 DB / Payload / 链路三层，零 token。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import TurnTrace
from .db_assertion import MemoryDB, assert_db_rules
from .llm_judge import assert_judged, judge
from .payload_assertion import assert_payload_rules
from .runner import load_case


def load_run(path: str | Path) -> tuple[str, str, list[TurnTrace]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    traces: list[TurnTrace] = []
    for item in data["turns"]:
        trace = TurnTrace(
            turn=int(item["turn"]),
            question=item["question"],
            answer=item.get("answer") or "",
            seconds=float(item.get("seconds") or 0.0),
            conversation_id=data["conversation_id"],
            error=item.get("error"),
        )
        trace.tools = item.get("tools") or []
        trace.usage = item.get("usage") or {}
        trace.meta = {
            "_label": item.get("label"),
            "history_turns": item.get("history_turns"),
            "history_complete": item.get("history_complete"),
            "context": item.get("context") or {},
        }
        if item.get("memory_hits_reported"):
            trace.meta["memory_hits"] = item.get("memory_hits")
        traces.append(trace)
    return data["user_id"], data["conversation_id"], traces


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    run_path, case_path = sys.argv[1], sys.argv[2]
    with_judge = "--no-judge" not in sys.argv

    case = load_case(case_path)
    user_id, _conv, traces = load_run(run_path)
    final = traces[-1]

    print(f"[replay] case={case.case_id} user={user_id} turns={len(traces)}")
    for t in traces:
        flag = "✅" if t.ok else "❌"
        print(
            f"  t{t.turn:02d} {flag} win={t.history_turns} ans={len(t.answer)}字 "
            f"mem={t.memory_tools or '-'} tools={len(t.tools)}"
        )

    problems: list[str] = []
    if not final.ok:
        problems.append("最后一轮链路失败")

    for t in traces:
        label = t.meta.get("_label")
        if not label:
            continue
        spec = next(x for x in case.turns if x.label == label)
        if spec.expect_recall and not (t.memory_tools or t.memory_hits > 0):
            problems.append(f"[{label}] 要求召回，但本轮没有调用记忆工具")

    run_meta = json.loads(Path(run_path).read_text(encoding="utf-8"))
    db = MemoryDB(tenant_id=run_meta.get("tenant_id"))
    try:
        print("[DB] ", assert_db_rules(case.assert_db or {}, user_id, db=db))
    except AssertionError as exc:
        problems.append(f"[DB] {exc}")

    try:
        print("[Payload] ", assert_payload_rules(final, case.assert_payload or {}, db=db, user_id=user_id))
    except AssertionError as exc:
        problems.append(f"[Payload] {exc}")

    if case.judge_llm and with_judge:
        result = judge(final.answer, case.judge_llm.instruction, question=final.question)
        print("[Judge] ", json.dumps(result, ensure_ascii=False))
        try:
            assert_judged(result, final.answer)
        except AssertionError as exc:
            problems.append(str(exc))

    print(f"\n[replay] {len(problems)} 处不通过")
    for p in problems:
        print("-" * 60)
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""从已完成的 probes.csv 与 traces_main.jsonl 重算主测汇总，不重跑真实测试。"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path

import run_main_eval as R

OUT = R.OUT


def main() -> None:
    rows = list(csv.DictReader((OUT / "probes.csv").open(encoding="utf-8-sig")))
    trace_rows = [json.loads(l) for l in (OUT / "traces_main.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    turn_summary = next((r["summary"] for r in trace_rows if r["phase"] == "turn_phase_done"), {})
    dream_summary = next((r["summary"] for r in trace_rows if r["phase"] == "dream_phase_done"), {})

    memories = {uid: R.get_memories(uid) for uid in R.USER_IDS}
    pages = {uid: R.get_pages(uid) for uid in R.USER_IDS}
    l2 = R.score_l2(memories)
    lifecycle = R.score_lifecycle(memories)
    l3 = R.score_l3(pages)

    pos_cases = {(c["case_id"], p["probe_index"]) for c in R.FROZEN["cases"] for p in c["probes"] if p["must_have"]}
    neg_cases = {(c["case_id"], p["probe_index"]) for c in R.FROZEN["cases"] for p in c["probes"] if p["must_absent"] and not p["must_have"]}

    def key(r: dict) -> tuple[str, int]:
        return (r["case_id"], int(r["probe_index"]))

    pos_rows = [r for r in rows if key(r) in pos_cases]
    neg_rows = [r for r in rows if key(r) in neg_cases]
    pos_pass = sum(1 for r in pos_rows if r["l1_source_rank"] and r["l4_injected"] == "1" and r["verdict"] == "通过")
    neg_pass = sum(1 for r in neg_rows if r["verdict"] == "通过")

    traces = {f"{r['case_id']}:{r['probe_index']}": r for r in trace_rows if r["phase"] == "probe"}
    traceable = 0
    for r in pos_rows:
        tr = traces.get(r["trace_id"], {})
        ctx = tr.get("context") or {}
        if "[历史记忆" in (ctx.get("text") or "") or ctx.get("provenance"):
            traceable += 1
    trace_rate = round(traceable / len(pos_rows), 4) if pos_rows else 0.0

    probe_ms = sorted(float(r.get("elapsed_ms") or 0) for r in trace_rows if r["phase"] == "probe")
    latency = {
        "probe_total": {"n": len(probe_ms),
                        "p50_ms": round(statistics.median(probe_ms), 1) if probe_ms else 0,
                        "p95_ms": round(probe_ms[min(len(probe_ms) - 1, int(len(probe_ms) * 0.95))], 1) if probe_ms else 0},
        "note": "作业等待与模型调用次数见 traces_main.jsonl；服务未暴露独立模型调用计数。",
    }
    fail_rows = [r for r in rows if r["verdict"] != "通过"]
    result = {
        "rescored_from_existing_evidence": True,
        "finished_at": R.now_iso(),
        "turns": turn_summary,
        "dream": dream_summary,
        "layers": {
            "L1": {"positive": len(pos_rows), "top5_hit": pos_pass, "threshold": 21,
                   "readback_checked": "每个 top5 命中 request_id 均调用 conversation_read"},
            "L2_write": l2,
            "L2_lifecycle": lifecycle,
            "L3": l3,
            "L4_effective": {"positive": len(pos_rows), "passed": pos_pass, "threshold": 23, "traceable_rate": trace_rate},
            "L4_exclusion": {"negative": len(neg_rows), "passed": neg_pass, "threshold": 22,
                             "s7_failed": [f"{r['case_id']}:{r['probe_index']}" for r in fail_rows if r["case_id"].startswith("s7")]},
        },
        "latency": latency,
        "model_call_proxy": {"extraction_jobs": turn_summary.get("jobs", 0) // 2,
                             "dream_jobs": "见 traces_main.jsonl dream_phase_done",
                             "note": "服务未暴露独立模型调用计数，按作业数代理统计"},
        "failures": fail_rows,
    }
    (OUT / "main_results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "probes": len(rows), "L1": pos_pass, "L2_precision": l2["precision"], "L2_recall": l2["recall"],
        "L2_lifecycle": f"{lifecycle['passed']}/{lifecycle['total']}", "L3": f"{l3['passed']}/{l3['total']}",
        "L4_pos": pos_pass, "L4_neg": neg_pass, "failed": len(fail_rows),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

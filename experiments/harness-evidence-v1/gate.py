
"""Pre-registered offline release gate for the frozen capability-48 experiment."""
import argparse
import json
import math
from pathlib import Path
import random
from statistics import mean

MODEL = "deepseek/deepseek-v4.1-flash-1214"
IDS = tuple(f"IC-{group}{n:02}" for group in "ABC" for n in range(1, 17))
TOOLS = ("verified_same_registry", "standard_product_vs_tavily_only")


def jsonfile(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def score_pairs(ledger):
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8-sig").splitlines() if line]
    if [r["id"] for r in rows] != list(IDS):
        raise ValueError(f"unexpected case identity/order in {ledger}")
    missing, deltas = [], []
    for r in rows:
        pair = [r[arm]["score"] for arm in ("agent", "baseline")]
        if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 100 for v in pair):
            missing.append(r["id"])
        else:
            deltas.append(pair[0]-pair[1])
    return missing, deltas


def interval(deltas):
    if len(deltas) != 48:
        return None
    rng = random.Random(21)
    draws = sorted(mean(rng.choices(deltas, k=48)) for _ in range(10_000))
    return [draws[249], draws[9749]]


def gate(records):
    checks = []
    manifests = []
    for ledger, protocol in records:
        m = jsonfile(protocol)
        manifests.append(m)
        if (m.get("locked", {}).get("LLM_MODEL") != MODEL
                or m.get("collection_kind") != "real_live"
                or m.get("tool_comparison") not in TOOLS
                or m.get("question_count") != 48
                or m.get("live_collection_complete") is not True
                or not m.get("tools_observation_sha256")
                or set(m.get("live_observation_sha256", {})) != {"agent", "baseline"}
                or m.get("external_operations") != {"agent": {"web_search":"tavily"},
                                                     "baseline": {"web_search":"tavily"}}):
            raise ValueError(f"invalid or non-live comparison protocol: {protocol}")
        if m.get("shared_calc") is True and (
                not m.get("baseline_tools_observation_sha256") or set(m.get("shared_operation_sha256", {}))
                != {"web_search", "calculate_financial_metrics"}):
            raise ValueError(f"missing matched calculator exposure proof: {protocol}")
        missing, deltas = score_pairs(ledger)
        metric = mean(deltas) if deltas else None
        ci = interval(deltas)
        checks.append(dict(run_id=m.get("experiment_run"), paired=len(deltas), missing=missing,
                           delta=metric, ci95=ci, wol=[sum(d>0 for d in deltas),
                           sum(d==0 for d in deltas),sum(d<0 for d in deltas)],
                           pass_gate=ci is not None and metric >= 1.0 and ci[0] > 0.0))
    fingerprints = ("revision", "gold_sha256", "rubric_sha256", "locked", "provider_host",
                    "model_timeouts", "context_window", "compression_threshold", "shards",
                    "tool_comparison", "web_service", "memory", "shared_calc", "shared_operation_sha256")
    same_protocol = len(manifests) >= 2 and all(all(m.get(k) == manifests[0].get(k)
                                                     for k in fingerprints) for m in manifests[1:])
    independent = (len(checks) >= 2 and all(r["run_id"] for r in checks)
                   and len({r["run_id"] for r in checks}) == len(checks)
                   and all(len({m["live_observation_sha256"][a] for m in manifests}) == len(checks)
                           for a in ("agent","baseline")))
    passed = independent and same_protocol and all(c["pass_gate"] for c in checks)
    claim = ("same-tool comparison" if manifests and manifests[0]["tool_comparison"] == TOOLS[0]
             else "end-to-end product comparison; does not isolate harness/tool effect")
    return dict(passed=passed, independent=independent, same_protocol=same_protocol,
                claim_scope=claim, runs=checks)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", action="append", nargs=2, metavar=("PAIR_LEDGER", "PROTOCOL"), required=True)
    opt = ap.parse_args()
    result = gate([(Path(ledger), Path(protocol)) for ledger, protocol in opt.run])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

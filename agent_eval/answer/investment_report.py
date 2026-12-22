"""Aggregate native V2 reports without mixing V1, retries or partial cohorts."""
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from statistics import mean
import sys

from ..core.assessment import summarize_cases
from ..__main__ import digest, read, save
from .investment import DIMS, ROOT, RUBRIC


def summarize(full, final, *, legacy_quality=False):
    cases, observations, checks, scenes = [], [], [], {}
    failures, hard = [], Counter()
    for path in sorted((ROOT / "cases/investment_research_v2").glob("*.jsonl")):
        scene = path.stem
        raw = full / scene
        folder = final / scene
        directory = "answer_eval" if (folder / "answer_eval").is_dir() else "score"
        report, = read(folder / directory / "report.json")
        origin, = read(raw / "run.json")
        if (origin["source"] != "api" or report["rubric"] != json.loads(RUBRIC.read_text(encoding="utf8"))
                or read(path) != read(folder / "run/cases.jsonl")):
            raise ValueError("inconsistent cohort: " + scene)
        rows = read(raw / "observations.jsonl")
        if (digest(raw / "observations.jsonl") != origin["files"]["observations.jsonl"]
                or rows != read(folder / "run/observations.jsonl")):
            raise ValueError("observation mismatch")
        group = report["cases"]
        if [c["id"] for c in group] != [c["id"] for c in read(path)]:
            raise ValueError("case mismatch")
        observations.extend(rows)
        cases.extend(group)
        last = {r["case"]: r for r in rows}
        scenes[scene] = dict(total=len(group), score=report["score"], passed=report["passed"],
                             unknown=report["unknown"])
        if legacy_quality:
            scenes[scene]["degraded"] = sum(r["status"] == "degraded" for r in last.values())
        else:
            scenes[scene]["answer_quality"] = Counter(
                r.get("answer_quality") or "unknown" for r in last.values())
        for case in group:
            check, = case["steps"][-1]["checks"]
            checks.append(check)
            hard.update(check.get("hard", []))
            if case["status"] != "pass":
                row = last[case["id"]]
                reason = check["reason"]
                if row["status"] != "done":
                    reason += " " + (row.get("answer") or row["research"].get("error_code", ""))
                failures.append(dict(id=case["id"], status=case["status"], score=case["score"],
                                     hard=check.get("hard", []), reason=reason))
    if len({c["id"] for c in cases}) != len(cases) or len(cases) != 100:
        raise ValueError("expected 100 unique cases")
    rated = [c for c in checks if c["score"] is not None]
    starts = [datetime.fromisoformat(r["research"]["started_at"]) for r in observations]
    end = max(t + timedelta(milliseconds=r["wall_ms"]) for t, r in zip(starts, observations))
    counts, totals = summarize_cases(cases)
    return dict(total=len(cases), score=totals["score"], pass_rate=totals["pass_rate"],
                counts=counts, coverage=totals["coverage"], scenes=scenes,
                dimensions={k: mean(c["dimensions"][k] for c in rated) if rated else None for k in DIMS},
                hard_cases=sum(bool(c.get("hard")) for c in checks), hard=hard,
                statuses=Counter(r["status"] for r in observations),
                agent_tokens=sum((r.get("usage") or {}).get("total_tokens") or 0 for r in observations),
                missing_usage=sum((r.get("usage") or {}).get("total_tokens") is None for r in observations),
                judge_tokens=sum(c.get("tokens", 0) for c in checks),
                judge_models=Counter(c["model"] for c in checks if "model" in c),
                judge_seconds=sum(c.get("seconds", 0) for c in checks),
                elapsed_seconds=(end-min(starts)).total_seconds(),
                step_seconds=sum(r["wall_ms"] for r in observations)/1000,
                failures=failures)


if __name__ == "__main__":
    full, final = map(Path, sys.argv[1:])
    summary = summarize(full, final)
    save(final / "summary.json", summary)
    save(final / "failures.jsonl", *summary["failures"])
    print({k: v for k, v in summary.items() if k != "failures"})

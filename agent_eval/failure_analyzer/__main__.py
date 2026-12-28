"""python -m agent_eval.failure_analyzer --cases ... --observations ... --report ... --out ..."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .pipeline import analyze
from .report import render_cases, render_clusters


def _snapshot(path):
    data = path.read_bytes()
    return data, dict(name=path.name, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))


def _rows(content):
    out = []
    for number, line in enumerate(content.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise ValueError("expected one JSON object per line")
        out.append((number, obj))
    return out


def run(cases, observations, report, out, *, origin="unspecified", answer_audit=None, hypotheses=None):
    files = {"cases": cases, "observations": observations, "report": report}
    if answer_audit:
        files["answer_audit"] = answer_audit
    if hypotheses:
        files["hypotheses"] = hypotheses
    snaps = {key: _snapshot(path) for key, path in files.items()}
    bodies = {key: part[0] for key, part in snaps.items()}
    meta = {key: part[1] for key, part in snaps.items()}
    draft = json.loads(bodies["hypotheses"]) if hypotheses else []
    if not isinstance(draft, list):
        raise ValueError("expected a list of hypothesis drafts")
    result = analyze(_rows(bodies["cases"]), _rows(bodies["observations"]), json.loads(bodies["report"]),
                     manifest={"origin": origin, "files": meta}, hypotheses=draft,
                     answer_audit=_rows(bodies["answer_audit"]) if answer_audit else [])
    for key, path in files.items():
        if _snapshot(path)[1] != meta[key]:
            raise ValueError("frozen input changed during analysis: " + key)
    out.mkdir(parents=True, exist_ok=False)
    for name, data in (
        ("analysis.json", json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"),
        ("case-report.md", render_cases(result)), ("cluster-report.md", render_clusters(result)),
    ):
        (out / name).write_text(data, encoding="utf-8", newline="\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cases", "observations", "report", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--origin", choices=("live-frozen", "synthetic", "mixed", "unspecified"), default="unspecified")
    parser.add_argument("--answer-audit", type=Path, help="optional existing investment_audit exported audit.jsonl")
    parser.add_argument("--hypotheses", type=Path, help="optional JSON drafts matching hypotheses.schema.json")
    args = parser.parse_args()
    report = run(args.cases, args.observations, args.report, args.out, origin=args.origin,
                 answer_audit=args.answer_audit, hypotheses=args.hypotheses)
    print(json.dumps(dict(coverage=report["coverage"], distribution=report["distribution"],
                          clusters=len(report["clusters"]), improvements=len(report["improvements"])),
                     ensure_ascii=True))


if __name__ == "__main__":
    main()

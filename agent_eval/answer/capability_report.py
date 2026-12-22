"""Export paired Answer Eval results without publishing answers or web excerpts."""
import argparse
from hashlib import sha256
from pathlib import Path
from statistics import mean
from urllib.parse import urlsplit

from ..__main__ import digest, index, read, save
from .capability import CASES
from .capability_review import RULE, grade

ARMS = ("agent", "baseline")


def public_url(url):
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return None  # Redacted authorities can contain invalid bracketed hosts.
    if parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc:
        return f"{parts.scheme}://{parts.hostname}{parts.path}"


def records(run, scores):
    report, = read(scores / "answer_eval/report.json")
    manifest, = read(run / "run.json")
    if (report["run"] != manifest or report.get("eval") != "answer"
            or digest(run / "cases.jsonl") != manifest["files"]["cases.jsonl"]
            or report["rubric"]["criteria"] != [RULE] or read(run / "cases.jsonl") != read(CASES)
            or digest(run / "observations.jsonl") != manifest["files"]["observations.jsonl"]):
        raise ValueError("report and collection mismatch")
    rows = index(read(run / "observations.jsonl"), "case")
    results = index(report["cases"], "id")
    if rows.keys() != results.keys() or rows.keys() != {c["id"] for c in read(CASES)}:
        raise ValueError("incomplete results")
    output = {}
    for cid, row in rows.items():
        check, = results[cid]["steps"][0]["checks"]
        details = {k: check.get(k) for k in ("score", "reason", "source", "support", "fixed",
                   "dimensions", "verdict", "attempts", "tokens", "seconds", "errors", "model")}
        tools = [{k: call.get(k) for k in ("tool", "status", "cached", "latency_ms")}
                 for call in row.get("tool_calls", [])]
        output[cid] = dict(details, started=row["research"]["started_at"], status=row["status"],
                           error=row.get("error"), wall_ms=row["wall_ms"], tools=tools,
                           sources=[public_url(e.get("source_url")) for e in row["research"].get("evidence", [])],
                           answer_sha256=sha256((row.get("answer") or "").encode()).hexdigest(),
                           llm_calls=len(row.get("llm_calls", [])),
                           answer_tokens=(row.get("usage") or {}).get("total_tokens"))
    return output


def export(live, scores, path):
    arms = {arm: records(live / arm, scores / arm) for arm in ARMS}
    save(path, *(dict(id=case["id"], **{arm: rows[case["id"]] for arm, rows in arms.items()})
                 for case in read(CASES)))


def verify(rows):
    by_id = index(rows, "id")
    cases = read(CASES)
    if by_id.keys() != {c["id"] for c in cases}:
        raise ValueError("incomplete pairs")
    for case in cases:
        row = by_id[case["id"]]
        expected = case["steps"][0]["expectations"]["answer"]["capability"]
        for arm in ARMS:
            item = row[arm]
            if item["dimensions"] is None and item["score"] is None and (
                    item["status"] != "done" or item["errors"]):
                continue
            if item["source"] not in {"fixed", "returned", "not_searched", "unexpected_search",
                                      "empty", "search_error", "missing_trace"}:
                raise ValueError("invalid retrieval state")
            replay = grade(expected, dict(item, scores=item["dimensions"]), item["source"])
            if any(replay[k] != item[k] for k in ("score", "dimensions", "support")):
                raise ValueError("score mismatch: " + case["id"] + " " + arm)


def paired(rows, metric=None):
    def value(item):
        if item["score"] is None:
            return None
        return item["score"] if metric is None else item["dimensions"].get(metric)

    pairs = [(value(row["agent"]), value(row["baseline"])) for row in rows]
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    if not pairs:
        return dict(n=0)
    a, b = zip(*pairs)
    return dict(n=len(pairs), agent=mean(a), baseline=mean(b), delta=mean(a)-mean(b),
                wins=sum(x > y for x, y in pairs), ties=sum(x == y for x, y in pairs))


def audit_calculations(rows, live, notes):
    """Validate review anchors in delivered C answers. Never rescore the judge."""
    pairs, reviews = index(rows, "id"), index(notes, "id")
    ids = [c["id"] for c in read(CASES) if c["metadata"]["group"] == "C"]
    if reviews.keys() != set(ids):
        raise ValueError("incomplete calculation reviews")
    report = {}
    for arm in ARMS:
        answers = index(read(live / arm / "observations.jsonl"), "case")
        stats = dict(correct=0, with_evidence=0, judge_only=[], review_only=[])
        for cid in ids:
            row, item, note = answers[cid], pairs[cid][arm], reviews[cid][arm]
            answer = row["answer"]
            fingerprint = sha256(answer.encode()).hexdigest()
            if (row["status"] != "done" or answer != row["research"]["answer"]
                    or fingerprint != item["answer_sha256"] or fingerprint != note["answer_sha256"]):
                raise ValueError(f"answer mismatch: {cid} {arm}")
            quotes = note["quotes"]
            if not isinstance(quotes, list) or not quotes or any(
                    not isinstance(q, str) or not q.strip() or q not in answer for q in quotes):
                raise ValueError(f"invalid final quote: {cid} {arm}")
            if note["result"] not in {"correct", "missing", "wrong", "conflict"}:
                raise ValueError(f"invalid review: {cid} {arm}")
            correct = note["result"] == "correct"
            stats["correct"] += correct
            stats["with_evidence"] += correct and item["source"] == "returned"
            if item["fixed"] is not None and item["fixed"] != correct:
                stats["review_only" if correct else "judge_only"].append(cid)
        report[arm] = stats
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--export", nargs=2, type=Path, metavar=("LIVE", "SCORES"))
    parser.add_argument("--audit", nargs=2, type=Path, metavar=("LIVE", "NOTES"))
    args = parser.parse_args()
    if args.export:
        export(*args.export, args.ledger)
    rows = read(args.ledger)
    verify(rows)
    print("全部", paired(rows))
    for group in "ABC":
        print(group, paired([r for r in rows if r["id"].startswith("IC-" + group)]))
    for metric in RULE["dimensions"]:
        print(metric, paired(rows, metric))
    if args.audit:
        print("题设交付复核", audit_calculations(rows, args.audit[0], read(args.audit[1])))

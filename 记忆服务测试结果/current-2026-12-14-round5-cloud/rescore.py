"""Recompute frozen L2 one-to-one scores for the recorded synthetic traces."""
import argparse
import json
from pathlib import Path
import re
import sys

REPORT = Path(__file__).resolve().parent
ROOT = REPORT.parents[1]
sys.path.insert(0, str(ROOT / "services" / "memory-service"))
from memsvc.v3.semantics import canonical


def normalize(value):
    return re.sub(r"\s", "", value).lower()


def agrees(expected, row, request_id):
    memory_types = {
        "viewpoint": {"user_viewpoint"},
        "profile": {"user_profile", "investment_preference"},
        "tracking": {"episode", "user_profile", "investment_preference"},
    }
    kind = expected["kind"]
    subject = expected.get("ticker") or expected.get("theme")
    if row["source_request"] != request_id or row["source_kind"] != expected.get("source_kind", "user_explicit"):
        return False
    if row["memory_type"] not in memory_types.get(kind, {kind}):
        return False
    if subject and canonical(normalize(row["subject"]).upper()) != canonical(normalize(subject).upper()):
        return False
    for expect_key, write_key in (("dimension", "dimension"), ("sentiment", "stance")):
        if expected.get(expect_key) and expected[expect_key] != row[write_key]:
            return False
    if expected.get("report_period") and expected["report_period"] not in row["content"]:
        return False
    content = row["content"].replace("增持", "加").replace("加仓", "加").replace("减持", "减")
    return all(normalize(part) in normalize(content) for part in expected.get("must_have", []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal", action="store_true", help="Score against the unapproved annotation proposal.")
    options = parser.parse_args()
    manifest = json.loads((REPORT / "manifest.json").read_text())
    frozen_path = next(ROOT / name for name in manifest["reference_sha256"] if name.endswith("frozen_expectations.json"))
    cases = json.loads(frozen_path.read_text())["cases"]
    rows = {r["case"]: r for r in map(json.loads, (REPORT / "traces.jsonl").read_text().splitlines())}
    assert len(rows) == len(cases)
    changes = json.loads((REPORT / "label-proposal.json").read_text())["changes"] if options.proposal else {}
    expected_count = actual_count = matches = 0
    for case in cases:
        trace = rows[case["case_id"]]
        remaining = list(trace["writes"])
        actual_count += len(remaining)
        change = changes.get(case["case_id"], {})
        replaces = change.get("replace", {})
        expected_writes = [replaces.get(str(i), entry) for i, entry in enumerate(case["expected_writes"])]
        for expected in expected_writes + change.get("add", []):
            expected_count += 1
            request_id = trace["turns"][expected["turn"]]["request_id"]
            match = next((row for row in remaining if agrees(expected, row, request_id)), None)
            if match is not None:
                matches += 1
                remaining.remove(match)
    print(f"{matches}/{actual_count} precision = {matches/actual_count:.1%}")
    print(f"{matches}/{expected_count} recall = {matches/expected_count:.1%}")


if __name__ == "__main__":
    main()

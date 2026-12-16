"""Screen frozen benchmark answers against independent historical references."""
import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

from .run_answer_eval import HERE, read_rows

CASES = HERE / "answer_benchmark_v1.jsonl"


def screen(case, row):
    if not row:
        return "missing"
    if row["question"] != case["question"]:
        return "question_mismatch"
    if row.get("error_code") == "context_failed":
        return "context_failed"
    if row["status"] != "done" or not (row.get("answer") or "").strip():
        return "unavailable"
    if case.get("context"):
        first = row.get("previous", {})
        if (first.get("question") != case["context"] or first.get("status") != "done"
                or not row.get("conversation_id") or first.get("conversation_id") != row["conversation_id"]
                or row.get("turn") != first.get("turn", -1) + 1):
            return "context_mismatch"
    answer = row["answer"].replace("％", "%").replace("−", "-").replace("**", "")
    if not case["targets"]:
        if not re.search("无法|不能|不足|未披露|未单独|没有披露|缺少", answer):
            return "missing_abstention"
        if re.search(r"\d\s*(?:%|美元|万台|元)", answer):
            return "check_assertion"
        return "review_abstention"
    for target in case["targets"]:
        pattern = (r"(?<![\d.,+-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
                   + re.escape(target["unit"]) + r"(?!/)")
        numbers = [Decimal(n.replace(",", "")) for n in re.findall(pattern, answer)]
        if not numbers:
            return "missing_value_or_unit"
        value = Decimal(str(target["value"]))
        if min(abs(n - value) for n in numbers) > Decimal(str(target["tolerance"])):
            return "value_mismatch"
    return "review_semantics"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    cases, rows = read_rows(CASES), read_rows(args.frozen)
    if rows.keys() - cases.keys():
        parser.error("冻结集包含未知题号")
    flagged = 0
    with args.out.open("x", encoding="utf8") as file:
        for key, case in cases.items():
            result = screen(case, rows.get(key))
            flagged += not result.startswith("review_")
            print(json.dumps(dict(case, result=result), ensure_ascii=False), file=file)
    print(f"{len(cases)} cases, {flagged} flagged, {len(cases)-flagged} pending review")
    return int(bool(flagged))


if __name__ == "__main__":
    raise SystemExit(main())

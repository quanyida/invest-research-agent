"""Screen frozen benchmark answers against independent historical references."""
import argparse
import json
from pathlib import Path

from agent_eval.reference import screen
from .run_answer_eval import HERE, read_rows

CASES = HERE / "answer_benchmark_v1.jsonl"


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

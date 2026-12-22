"""Answer case files describe inputs and expectations, never scoring rules."""
from typing import NotRequired, TypedDict


class AnswerCase(TypedDict):
    case_id: str
    category: str
    version: str
    input: dict
    expected: dict
    evaluators: list[str]
    metadata: NotRequired[dict]


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _names(value):
    return isinstance(value, list) and value and all(map(_text, value)) and len(value) == len(set(value))


def _check_input(query):
    context = query.get("context", [])
    if not isinstance(context, list) or bool(context) is not query.get("requires_context", False):
        raise ValueError("context and requires_context disagree")
    current = query.copy()
    allowed = {"question", "session", "collectors", "requires_context"}
    current.pop("context", None)
    for turn in [*context, current]:
        if (not isinstance(turn, dict) or not _text(turn.get("question"))
                or turn.keys() - allowed or ("collectors" in turn and not _names(turn["collectors"]))):
            raise ValueError("invalid input turn")
    return len(context) + 1


def _check(case):
    if not isinstance(case, dict) or not all(_text(case.get(k)) for k in ("case_id", "category", "version")):
        raise ValueError("case_id, category and version required")
    query, expected, meta = case.get("input"), case.get("expected"), case.get("metadata", {})
    if not all(isinstance(v, dict) for v in (query, expected, meta)):
        raise ValueError("input, expected and metadata must be objects")
    turns = _check_input(query)
    names = case.get("evaluators")
    if not _names(names):
        raise ValueError("evaluators must be a nonempty list of distinct names")
    category = case["category"]
    answer, process = expected.get("answer", {}), expected.get("process", {})
    if (expected.keys() - {"answer", "process"} or not isinstance(answer, dict)
            or not isinstance(process, dict) or any(not v for v in expected.values())
            or any(not _text(k) or not isinstance(v, dict) for k, v in process.items())):
        raise ValueError("invalid expected groups")
    required = {"tool_usage"} if process else set()
    if category == "answer_benchmark":
        ref = answer.get("reference")
        if (set(answer) != {"reference"} or not isinstance(ref, dict)
                or not isinstance(ref.get("targets"), list)
                or any(not isinstance(t, dict) or not {"value", "unit", "tolerance"} <= t.keys()
                       for t in ref["targets"])
                or ref.keys() & {"id", "category", "question", "context"}
                or not _text(meta.get("topic")) or turns > 2 or process):
            raise ValueError("invalid benchmark reference")
        required.add("benchmark")
        if "six" in names:
            required.add("six")
    elif category == "investment_capability":
        cap = answer.get("capability")
        if (set(answer) != {"capability"} or not isinstance(cap, dict) or not _text(cap.get("must"))
                or not _names(cap.get("dimensions")) or not cap.get("group") or cap["group"] != meta.get("group")):
            raise ValueError("invalid capability expectation")
        required.add("judge")
    elif category == "investment_research":
        quality = answer.get("quality")
        if (set(answer) != {"quality"} or not isinstance(quality, dict)
                or not {"questions", "cutoff", "sources", "must", "forbid", "numbers"} <= quality.keys()
                or not {"scenario", "difficulty", "environment", "stop"} <= meta.keys()
                or not isinstance(meta["stop"], dict) or meta["stop"].get("max_turns") != turns):
            raise ValueError("invalid research expectation")
        required.add("judge")
    elif category != "tool_usage" or answer or not process:
        raise ValueError("invalid category or missing tool expectations")
    if set(names) != required:
        raise ValueError("evaluators must match expected checks")


def validate_cases(rows: list[AnswerCase]) -> list[AnswerCase]:
    if not rows:
        raise ValueError("empty Answer dataset")
    seen = set()
    for i, case in enumerate(rows, 1):
        try:
            _check(case)
        except ValueError as exc:
            raise ValueError(f"case {i}: {exc}") from exc
        if case["case_id"] in seen:
            raise ValueError("duplicate case_id: " + case["case_id"])
        seen.add(case["case_id"])
    return rows

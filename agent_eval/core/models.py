"""JSON-native contracts. Preserve unknown extension fields and the original wire names."""
from typing import Any, Literal, Required, TypedDict

Visibility = Literal["auto", "black_box", "white_box"]


class Step(TypedDict, total=False):
    input: Required[Any]
    expectations: dict
    answer: dict
    process: dict
    observation_mode: Visibility
    required_fields: list[str]


class TestCase(TypedDict, total=False):
    id: Required[str]
    version: Required[str]
    steps: Required[list[Step]]
    name: str
    description: str
    domain: str
    environment: dict
    stop: dict
    rubric_ref: str
    tags: list[str]
    metadata: dict
    mode: Literal["answer_only", "process_only", "combined"]
    observation_mode: Visibility
    required_fields: list[str]


class Observation(TypedDict, total=False):
    case: str
    step: int
    input: Any
    answer: Any
    status: str
    events: list
    tool_calls: list
    evidence: list
    citations: list
    memory: dict
    llm_calls: list
    usage: dict
    wall_ms: float
    error: Any
    metadata: dict


class EvaluationResult(TypedDict):
    evaluator_id: str
    score: float | None
    max_score: float
    passed: bool | None
    reason: str
    evidence: Any
    details: dict
    status: Literal["scored", "not_applicable", "insufficient_data", "error"]


OBS_FIELDS = {
    "case_id": "case", "request": "input", "final_answer": "answer",
    "execution_status": "status", "execution_trace": "events", "evidences": "evidence",
    "memory_observations": "memory", "token_usage": "usage", "latency_ms": "wall_ms",
}


def _rename(row, aliases):
    if not isinstance(row, dict):
        raise ValueError("expected JSON object")
    data = row.copy()
    for alias, key in aliases.items():
        if alias in data:
            if key in data and data[key] != data[alias]:
                raise ValueError(f"conflicting {key} and {alias}")
            data[key] = data.pop(alias)
    return data


def normalize_case(raw: dict) -> TestCase:
    case = _rename(raw, {"case_id": "id", "stopping_criteria": "stop", "request": "input"})
    if "input" in case:
        if "steps" in case:
            raise ValueError("use either input or steps")
        case["steps"] = [{"input": case.pop("input")}]
    if not isinstance(case.get("steps"), list) or not case["steps"]:
        raise ValueError("case steps required")
    steps = [_rename(s, {"request": "input", "expected_outcome": "expectations"}) for s in case["steps"]]
    if "expected_outcome" in case:
        if "expectations" in steps[-1]:
            raise ValueError("duplicate final expectations")
        steps[-1]["expectations"] = case.pop("expected_outcome")
    case["steps"] = steps
    return case


def normalize_observation(raw: dict) -> Observation:
    obs = _rename(raw, OBS_FIELDS)
    if "step" in obs and (type(obs["step"]) is not int or obs["step"] < 0):
        raise ValueError("invalid observation step")
    if obs.get("answer") is not None:
        obs.setdefault("status", "done")
    return obs


def lookup(data, path):
    first, *rest = path.split(".")
    for key in (OBS_FIELDS.get(first, first), *rest):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def has_trace(obs):
    # [] records a measured absence. A missing key, null or empty projection does not.
    return any(obs.get(key) not in (None, {}) for key in
               ("events", "tool_calls", "llm_calls", "evidence", "memory"))


def visibility(case, step):
    return step.get("observation_mode", case.get("observation_mode", "auto"))


def missing_fields(case, step, obs):
    fields = step.get("required_fields", case.get("required_fields", []))
    if fields:
        return [field for field in fields if lookup(obs, field) is None]
    if visibility(case, step) == "white_box" and not has_trace(obs):
        return ["execution_trace"]
    return []

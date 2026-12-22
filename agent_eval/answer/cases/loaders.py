"""Project the shared authoring schema onto the original frozen run contracts."""
from functools import cache
import json
from pathlib import Path

from ..rubrics.answer_benchmark import benchmark_checks
from .schema import AnswerCase, validate_cases

ROOT = Path(__file__).resolve().parent


@cache
def _research_threshold():
    rubric = ROOT.parent / "rubrics/investment-v2.json"
    return json.loads(rubric.read_text(encoding="utf8"))["criteria"][0]["threshold"]


def load_cases(path: Path) -> list[AnswerCase]:
    with path.open(encoding="utf-8-sig") as file:
        return validate_cases([json.loads(line) for line in file if line.strip()])


def benchmark(case):
    """Compatibility adapter for flat --format benchmark inputs."""
    if case.get("version") == "benchmark-v1" and "steps" in case:
        return case
    steps = []
    if case.get("context"):
        steps.append(dict(input=dict(question=case["context"])))
    question = dict(question=case["question"])
    if steps:
        question["requires_context"] = True
    steps.append(dict(input=question, answer=benchmark_checks(case, ["benchmark", "six"])))
    return dict(id=case["id"], domain="answer", version="benchmark-v1", steps=steps)


def to_native(case: AnswerCase):
    """Keep field order as well as values stable for serialized cases.jsonl."""
    query = case["input"].copy()
    context = query.pop("context", [])
    steps = [dict(input=turn) for turn in context]
    final = dict(input=query)
    steps.append(final)
    cid, version = case["case_id"], case["version"]
    meta, expected = case.get("metadata", {}), case["expected"]
    category = case["category"]
    if category == "answer_benchmark":
        ref = dict(id=cid, category=meta["topic"], question=query["question"])
        if context:
            ref["context"] = context[0]["question"]
        ref.update(expected["answer"]["reference"])
        final["answer"] = benchmark_checks(ref, case["evaluators"])
        return dict(id=cid, domain="answer", version=version, steps=steps)

    final["expectations"] = expected
    if category == "tool_usage":
        return dict(id=cid, version=version, mode="process_only", question=query["question"], steps=steps)
    combined = "process" in expected
    if category == "investment_capability":
        native = dict(id=cid, domain="answer", version=version, metadata=meta, steps=steps)
        if combined:
            native["mode"] = "combined"
        return native
    return dict(id=cid, version=version, domain="investment_v2", mode="combined" if combined else "answer_only",
                scenario=meta["scenario"], difficulty=meta["difficulty"],
                environment=meta["environment"], stop=meta["stop"], threshold=_research_threshold(), steps=steps)


def load_native_cases(path: Path):
    return [to_native(case) for case in load_cases(path)]

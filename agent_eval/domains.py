"""Application adapters. Original case files and collectors remain usable."""

from functools import partial

from . import result
from .collectors import observation, select
from .core import value_evaluator
from .extensions import DomainPack
from .memory import legacy, probe, writes
from .reference import benchmark, reference


def _research_evaluators(reviews):
    def six(row, spec):
        from .judge import evaluate
        record = reviews.get(row["id"])
        if row.get("evidence") is None or not row.get("started_at") or row.get("answer") is None:
            return result(None, "missing judge inputs")
        if not row["evidence"] or not row["answer"] or row["status"] != "done":
            return result(0, "no supporting evidence or incomplete run")
        if spec.get("model") and (record or {}).get("model") != spec["model"]:
            return result(None, "model mismatch")
        grade = evaluate(row, record)
        reason = ", ".join(grade["gates"]) or grade.get("rationale", "")
        score = grade["score"]
        if score is not None and "dimensions" in spec:
            weights = spec["dimensions"]
            if weights.keys() != grade["dimensions"].keys() or any(w <= 0 for w in weights.values()):
                raise ValueError("invalid dimension weights")
            from .reference import WEIGHTS
            if weights != WEIGHTS:
                score = sum(grade["dimensions"][k]*w for k, w in weights.items()) / sum(weights.values())
        return dict(result(score, reason, grade), passed=not grade["gates"])

    from .tool_usage import score as tool_usage

    return dict(benchmark=reference, six=six, tool_usage=tool_usage)


def evaluators(reviews):
    """Original value-based registry for Python callers."""
    return _research_evaluators(reviews) | dict(writes=writes, probe=probe)


def _memory_cases(cases, raw, *, process_only):
    if raw is None:
        raise ValueError("legacy memory formats require --frozen")
    records = {row["case_id"]: row for row in raw}
    if len(records) != len(raw) or records.keys() - {c["case_id"] for c in cases}:
        raise ValueError("duplicate or unknown frozen case")
    native, observations = [], []
    for source in cases:
        cid = source["case_id"]
        case, rows = legacy(source, records.get(cid, {}), process_only=process_only)
        native.append(case)
        observations.extend(dict(row, case=cid, step=i, input=step["input"])
                            for i, (step, row) in enumerate(zip(case["steps"], rows, strict=True)))
    return native, observations


def _project(row, case_id, item, previous, *, collectors):
    row = dict(row, id=case_id)
    if previous and isinstance(item, dict) and item.get("requires_context"):
        row["previous"] = previous
    return observation(row, item, collectors)


def investment_pack(reviews=None, collectors=None, *, suite=None):
    """Scope project extensions to a business Eval. None preserves mixed legacy runs."""
    if suite not in (None, "answer", "memory"):
        raise ValueError("unknown project eval")
    checks, formats = {}, {}
    if suite != "memory":
        checks.update({k: value_evaluator(v) for k, v in _research_evaluators(reviews or {}).items()})
        formats["benchmark"] = lambda cases, raw: (list(map(benchmark, cases)), raw)
    if suite != "answer":
        from .memory_review import memory_pack
        checks.update(memory_pack().evaluators)
        formats["legacy"] = partial(_memory_cases, process_only=False)
        formats["memory-process"] = partial(_memory_cases, process_only=True)
    return DomainPack(
        "investment", evaluators=checks, formats=formats,
        project=partial(_project, collectors=collectors),
        validate_input=partial(select, plugins=collectors))


def validate_suite(suite, cases, args):
    if suite == "memory" and (getattr(args, "judge", False) or getattr(args, "reviews", None)):
        raise ValueError("--judge and --reviews require Answer Eval")
    if suite not in ("answer", "memory"):
        raise ValueError("unknown project eval")
    for case in cases:
        domain = case.get("domain")
        if ((suite == "answer" and domain == "memory") or
                (suite == "memory" and domain in ("answer", "investment_v2", "tool_usage"))):
            raise ValueError(f"{case['id']} belongs to {domain}, incompatible with --eval {suite}")


def answer_components(report):
    labels = {}
    for case in report["cases"]:
        for step in case["steps"]:
            for check in step["checks"]:
                spec = check["config"]
                if spec["evaluator"] == "tool_usage":
                    labels["tool_usage"] = "Tool Usage"
                if spec["evaluator"] == "judge" and str(spec["version"]).startswith("investment-"):
                    labels[spec["version"]] = "Investment"
    return labels


def review_answers(cases, observations, path):
    from .judge import review_batch
    review_batch([observations[c["id"], len(c["steps"])-1].get("research", {"status": "missing"})
                  for c in cases], path)

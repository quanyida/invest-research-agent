from ..core import result, value_evaluator
from ..core.extensions import DomainPack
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


def answer_pack(reviews):
    checks = {k: value_evaluator(v) for k, v in _research_evaluators(reviews or {}).items()}
    return DomainPack("answer", checks, {"benchmark": lambda cases, raw: (list(map(benchmark, cases)), raw)})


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

"""Application adapters. Original case files and collectors remain usable."""

from . import result
from .collectors import observation as observation


def benchmark(case):
    from .reference import WEIGHTS
    steps = []
    if case.get("context"):
        steps.append(dict(input=dict(question=case["context"])))
    checks = dict(reference=dict(evaluator="benchmark", path="research", expected=case,
                                 required=True),
                  quality=dict(evaluator="six", path="research", required=True,
                               expected="six dimensions", dimensions=WEIGHTS, threshold=85))
    question = dict(question=case["question"])
    if steps:
        question["requires_context"] = True
    steps.append(dict(input=question, answer=checks))
    return dict(id=case["id"], domain="answer", version="benchmark-v1", steps=steps)


def reference(row, spec):
    from .reference import screen
    if row.get("status") in ("missing", "error", "timeout") or row.get("answer") is None:
        return result(None, "no answer")
    flag = screen(spec["expected"], row)
    return result(100 if flag.startswith("review_") else 0, flag, row["answer"])


def evaluators(reviews):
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

    def tool_usage(value, spec):
        from .tool_usage import score as score_usage
        return score_usage(value, spec)

    return dict(benchmark=reference, six=six, writes=writes, probe=probe,
                tool_usage=tool_usage)


def writes(value, spec):
    from .memory import greedy_match
    expected = spec["expected"]
    actual = [v["action"] for v in value]
    _, missing, extra = greedy_match(expected["writes"], value)
    ok = not missing and not extra and all(a in actual for a in expected["actions"])
    return result(100 if ok else 0, "write match" if ok else "write mismatch", value)


def probe(value, spec):
    from .memory import content_hits
    p = spec["expected"]
    text = "\n".join(value["contents"])
    present = not p.get("must_have") or content_hits(text, p["must_have"])
    leaked = content_hits(text, p.get("must_absent") or [])
    if leaked or (not present and value["complete"]):
        return result(0, "retrieval mismatch", value)
    if not value["complete"] and (not present or p.get("must_absent")):
        return result(None, "truncated retrieval", value)
    return result(100, "retrieval match", value)


def legacy(case, record, *, process_only=False):
    """Import actual process expectations or preserve historical pending-answer semantics."""
    gold = case["gold"]
    if record and record["case_id"] != case["case_id"]:
        raise ValueError("legacy case mismatch")
    if record.get("gold", gold) != gold:
        raise ValueError("legacy gold mismatch")
    def check(step, key, expected, evaluator, path):
        if process_only:
            step["expectations"] = {"process": {key: expected}}
        else:
            step["process"] = {key: dict(evaluator=evaluator, expected=expected, path=path)}

    steps, rows = [], []
    for i, turn in enumerate(case["turns"]):
        if turn["role"] != "user":
            continue
        target = dict(writes=[w for w in gold["expected_writes"] if w["turn"] == i],
                      actions=[w["action"] for w in gold["expected_actions"] if w["turn"] == i])
        step = dict(input=dict(question=turn["content"], turn=i))
        if any(target.values()) or any(d["turn"] == i for d in gold["expected_drops"]):
            check(step, "write", target, "writes", "memory.writes")
        steps.append(step)
        memory = {}
        if ("written" in record and any(g["turn"] == i for g in record.get("gate", []))
                and not any(e["turn"] == i for e in record.get("write_errors", []))):
            memory["writes"] = [w for w in record["written"] if w["turn"] == i]
        memory["gate"] = [g for g in record.get("gate", []) if g["turn"] == i]
        memory["extracted"] = [x for x in record.get("extracted", []) if x["turn"] == i]
        rows.append(dict(status="legacy", memory=memory))
    for i, p in enumerate(case["probes"]):
        step = dict(input=dict(question=p["query"], top_k=p["top_k"]))
        check(step, "search", p, "probe", "memory.ranking")
        steps.append(step)
        old = record.get("probes", [])
        memory = {}
        if i < len(old) and old[i]["query"] == p["query"] and "top_contents" in old[i]:
            items = old[i]["top_contents"]
            memory["ranking"] = dict(contents=items, complete=len(items) == old[i]["n_hits"]
                                     and all(len(t) < 60 for t in items))
        rows.append(dict(status="legacy", memory=memory))
    if process_only:
        return dict(id=case["case_id"], domain="memory", version="memory-process-v1",
                    mode="process_only", steps=steps), rows
    steps[-1]["answer"] = dict(pending=dict(evaluator="exact", expected=None, required=True))
    return dict(id=case["case_id"], domain="memory", version="legacy-v1", steps=steps,
                pending="add final answer probe"), rows

"""Application adapters. Original case files and collectors remain usable."""
import re

from . import result


def benchmark(case):
    from scripts.eval_cases.run_answer_eval import WEIGHTS
    steps = []
    if case.get("context"):
        steps.append(dict(input=dict(question=case["context"])))
    checks = dict(reference=dict(evaluator="benchmark", path="research", expected=case,
                                 required=True),
                  quality=dict(evaluator="six", path="research", required=True,
                               expected="six dimensions", dimensions=WEIGHTS, threshold=85))
    steps.append(dict(input=dict(question=case["question"]), answer=checks))
    return dict(id=case["id"], domain="answer", version="benchmark-v1", steps=steps)


def observation(row):
    if "observation" in row:
        return row["observation"]
    events = []
    for field, kind, name in (("tool_calls", "tool", "tool"), ("llm_calls", "model", "model")):
        for item in row.get(field, []):
            events.append(dict(type=kind, name=item[name] or item.get("purpose") or kind, at=str(item["created_at"]),
                               status=item["status"], ms=item.get("latency_ms")))
    research = {k: row[k] for k in ("id", "status", "answer", "question", "turn",
                "started_at", "error_code") if k in row}
    if "evidence" in row:
        research["evidence"] = [{k: e.get(k) for k in ("seq", "tool", "facts", "raw_excerpt",
                                 "source_url", "source_published_at", "period_end")}
                                for e in row["evidence"]]
    if row.get("previous"):
        first = row["previous"]
        research["previous"] = {k: first.get(k) for k in ("question", "status", "turn")}
        if row.get("conversation_id") and row["conversation_id"] == first.get("conversation_id"):
            research["conversation_id"] = research["previous"]["conversation_id"] = "same"
    memory = {key: row[field] for key, field in (("context", "memory_context"),
              ("writes", "memory_write"), ("ranking", "ranking")) if field in row}
    return dict(status=row["status"], answer=row.get("answer"), usage=row.get("usage"),
                wall_ms=row.get("wall_ms"), memory=memory, research=research,
                citations=re.findall(r"\[E\d+-\d+\]", row.get("answer") or ""),
                events=sorted(events, key=lambda e: e["at"]) if "tool_calls" in row else None)


def reference(row, spec):
    from scripts.eval_cases.check_benchmark import screen
    if row.get("status") in ("missing", "error", "timeout") or row.get("answer") is None:
        return result(None, "no answer")
    flag = screen(spec["expected"], row)
    return result(100 if flag.startswith("review_") else 0, flag, row["answer"])


def evaluators(reviews):
    def six(row, spec):
        from scripts.eval_cases.judge_answer_eval import evaluate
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
            from scripts.eval_cases.run_answer_eval import WEIGHTS
            if weights != WEIGHTS:
                score = sum(grade["dimensions"][k]*w for k, w in weights.items()) / sum(weights.values())
        return dict(result(score, reason, grade), passed=not grade["gates"])
    return dict(benchmark=reference, six=six, writes=writes, probe=probe)


def writes(value, spec):
    from scripts.eval_cases.run_memory_eval import greedy_match
    expected = spec["expected"]
    actual = [v["action"] for v in value]
    _, missing, extra = greedy_match(expected["writes"], value)
    ok = not missing and not extra and all(a in actual for a in expected["actions"])
    return result(100 if ok else 0, "write match" if ok else "write mismatch", value)


def probe(value, spec):
    from scripts.eval_cases.run_memory_eval import content_hits
    p = spec["expected"]
    text = "\n".join(value["contents"])
    present = not p.get("must_have") or content_hits(text, p["must_have"])
    leaked = content_hits(text, p.get("must_absent") or [])
    if leaked or (not present and value["complete"]):
        return result(0, "retrieval mismatch", value)
    if not value["complete"] and (not present or p.get("must_absent")):
        return result(None, "truncated retrieval", value)
    return result(100, "retrieval match", value)


def legacy(case, record):
    """Preserve the process assertions, leave final answer explicitly pending."""
    gold = case["gold"]
    if record and record["case_id"] != case["case_id"]:
        raise ValueError("legacy case mismatch")
    if record.get("gold", gold) != gold:
        raise ValueError("legacy gold mismatch")
    steps, rows = [], []
    for i, turn in enumerate(case["turns"]):
        if turn["role"] != "user":
            continue
        target = dict(writes=[w for w in gold["expected_writes"] if w["turn"] == i],
                      actions=[w["action"] for w in gold["expected_actions"] if w["turn"] == i])
        step = dict(input=dict(question=turn["content"], turn=i))
        if any(target.values()) or any(d["turn"] == i for d in gold["expected_drops"]):
            step["process"] = dict(write=dict(evaluator="writes", expected=target, path="memory.writes"))
        steps.append(step)
        memory = {}
        if ("written" in record and any(g["turn"] == i for g in record.get("gate", []))
                and not any(e["turn"] == i for e in record.get("write_errors", []))):
            memory["writes"] = [w for w in record["written"] if w["turn"] == i]
        memory["gate"] = [g for g in record.get("gate", []) if g["turn"] == i]
        memory["extracted"] = [x for x in record.get("extracted", []) if x["turn"] == i]
        rows.append(dict(status="legacy", memory=memory))
    for i, p in enumerate(case["probes"]):
        steps.append(dict(input=dict(question=p["query"], top_k=p["top_k"]),
                          process=dict(search=dict(evaluator="probe", expected=p, path="memory.ranking"))))
        old = record.get("probes", [])
        memory = {}
        if i < len(old) and old[i]["query"] == p["query"] and "top_contents" in old[i]:
            items = old[i]["top_contents"]
            memory["ranking"] = dict(contents=items, complete=len(items) == old[i]["n_hits"]
                                     and all(len(t) < 60 for t in items))
        rows.append(dict(status="legacy", memory=memory))
    steps[-1]["answer"] = dict(pending=dict(evaluator="exact", expected=None, required=True))
    return dict(id=case["case_id"], domain="memory", version="legacy-v1", steps=steps,
                pending="add final answer probe"), rows

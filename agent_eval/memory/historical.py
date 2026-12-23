"""Explicit import of historical Memory observations and pre-migration cases."""
from .cases import main_case, source_gold


def legacy(case, record, *, process_only=False):
    from copy import deepcopy
    native = deepcopy(case) if "steps" in case else main_case(case)
    cid = native["id"]
    if record and record["case_id"] != cid:
        raise ValueError("legacy case mismatch")
    gold = source_gold(native)
    if record.get("gold", gold) != gold:
        raise ValueError("legacy gold mismatch")
    rows = []
    probe_index = 0
    for step in native["steps"]:
        inp = step["input"]
        memory = {}
        if "turn" in inp:
            i = inp["turn"]
            if ("written" in record and any(g["turn"] == i for g in record.get("gate", []))
                    and not any(e["turn"] == i for e in record.get("write_errors", []))):
                memory["writes"] = [w for w in record["written"] if w["turn"] == i]
            memory["gate"] = [g for g in record.get("gate", []) if g["turn"] == i]
            memory["extracted"] = [x for x in record.get("extracted", []) if x["turn"] == i]
        else:
            old = record.get("probes", [])
            if probe_index < len(old):
                probe = old[probe_index]
                if probe["query"] == inp["question"] and "top_contents" in probe:
                    items = probe["top_contents"]
                    memory["ranking"] = dict(contents=items, complete=len(items) == probe["n_hits"]
                                             and all(len(t) < 60 for t in items))
            probe_index += 1
        rows.append(dict(status="legacy", memory=memory))
    if process_only:
        return native, rows

    # Original diagnostic mode: one pending, uncollected answer per case.
    # This representation is not supported for authoring new cases.
    for step in native["steps"]:
        for name, expected in step.pop("expectations", {}).get("process", {}).items():
            step.setdefault("process", {})[name] = dict(
                evaluator={"write": "writes", "search": "probe"}[name], expected=expected,
                path={"write": "memory.writes", "search": "memory.ranking"}[name])
    native["steps"][-1]["answer"] = dict(pending=dict(evaluator="exact", expected=None, required=True))
    native.update(version="legacy-v1", mode="combined", pending="add final answer probe")
    native.pop("rubric_ref", None)
    return native, rows

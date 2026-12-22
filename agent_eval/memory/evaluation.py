from typing import Iterable

from ..core import result


def meta_of(item: dict) -> dict:
    return item.get("metadata") or {}


def entity_of(item: dict) -> str:
    meta = meta_of(item)
    for key in ("ticker", "entity", "theme", "symbol"):
        if meta.get(key):
            return str(meta[key]).strip().upper()
    return ""


def gold_entity(gold: dict) -> str:
    for key in ("ticker", "entity", "theme"):
        if gold.get(key):
            return str(gold[key]).strip().upper()
    return ""


def content_hits(content: str, needles: Iterable[str]) -> bool:
    content = content or ""
    return any(n and n in content for n in needles)


def matches(gold: dict, actual: dict) -> bool:
    """gold 与一条实际写入是否同一条记忆。"""
    if gold["kind"] != actual.get("kind"):
        return False
    g_ent, a_ent = gold_entity(gold), entity_of(actual)
    if g_ent and g_ent != a_ent:
        return False
    needles = gold.get("must_have") or []
    if needles and not content_hits(actual.get("content", ""), needles):
        return False
    if not needles and g_ent and g_ent != a_ent:
        return False
    if gold["kind"] == "viewpoint":
        meta = meta_of(actual)
        if gold.get("dimension") and str(meta.get("dimension", "")) != gold["dimension"]:
            return False
        if gold.get("sentiment") and str(meta.get("sentiment", "")).lower() != gold["sentiment"]:
            return False
    if gold.get("report_period"):
        meta = meta_of(actual)
        period = meta.get("report_period") or meta.get("period")
        if str(period or "") != gold["report_period"]:
            return False
    return True


def greedy_match(golds: list[dict], actuals: list[dict]) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """返回 (命中对, 未命中的 gold 下标, 未命中的 actual 下标)。"""
    used_a: set[int] = set()
    pairs: list[tuple[int, int]] = []
    miss_g: list[int] = []
    for gi, gold in enumerate(golds):
        hit = -1
        for ai, actual in enumerate(actuals):
            if ai in used_a:
                continue
            if matches(gold, actual):
                hit = ai
                break
        if hit >= 0:
            used_a.add(hit)
            pairs.append((gi, hit))
        else:
            miss_g.append(gi)
    miss_a = [i for i in range(len(actuals)) if i not in used_a]
    return pairs, miss_g, miss_a


def writes(value, spec):
    expected = spec["expected"]
    actual = [v["action"] for v in value]
    _, missing, extra = greedy_match(expected["writes"], value)
    ok = not missing and not extra and all(a in actual for a in expected["actions"])
    return result(100 if ok else 0, "write match" if ok else "write mismatch", value)


def probe(value, spec):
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

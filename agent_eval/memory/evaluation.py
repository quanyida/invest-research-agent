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

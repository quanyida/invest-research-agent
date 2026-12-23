"""Replay one local V3 collection under both frozen and calibrated expectations."""
import argparse
from copy import deepcopy
import json
import re
from pathlib import Path

from ..core import assess, result
from ..core import value_evaluator
from ..core.extensions import DomainPack
from .evaluation import matches, probe, writes
from .cases import load_cases, source_gold, transcript
from .v3 import CASES


def normalize(text):
    return re.sub(r"\s+", "", text).casefold()


def contains(text, words):
    return any(re.search(r"(?<![\d.])" + re.escape(normalize(w)) + r"(?![\d.])"
                         if w[0].isdigit() else re.escape(normalize(w)), normalize(text))
               for w in words)


def project(event):
    kind = {"user_viewpoint": "viewpoint", "user_profile": "profile",
            "investment_preference": "profile"}.get(event["memory_type"], event["memory_type"])
    dim = event["dimension"]
    period = dim.split(":")[1].upper() if dim.startswith("report:") else None
    return dict(kind=kind, action="dedupe" if event["action"] == "duplicate" else event["action"],
                content=event["content"], source=event["source_kind"],
                metadata=dict(entity=event["subject"], dimension=dim,
                              sentiment=event["stance"], report_period=period))


def agrees(rule, item):
    if item["source"] != rule.get("source", "user_explicit"):
        return False
    if item["action"] != rule.get("action", "insert"):
        return False
    meta = item["metadata"]
    subject = normalize(meta["entity"])
    expected = normalize(rule.get("ticker") or rule.get("theme") or "")
    if expected and subject != expected:
        suffix = ".hk" if len(expected) == 5 else ".sh" if expected.startswith("6") else ".sz"
        if not expected.isdigit() or subject != expected + suffix or expected == "000001":
            return False
    if rule.get("dimensions") and meta["dimension"] not in rule["dimensions"]:
        return False
    if rule.get("sentiments") and meta["sentiment"] not in rule["sentiments"]:
        return False
    if rule.get("unbound") and subject:
        return False
    if rule.get("must_have") and not contains(item["content"], rule["must_have"]):
        return False
    if any(not contains(item["content"], [w]) for w in rule.get("all", [])):
        return False
    return matches({**rule, "ticker": "", "theme": "", "must_have": []}, item)


def calibrated_writes(items, spec):
    rules = spec["expected"]["writes"]
    rows = [v for v in items if not (v["source"] == "agent_generated"
                                     and v["kind"] == "research_conclusion")]

    def assign(i, remaining):
        if i == len(rules):
            return not remaining
        rule = rules[i]
        return (any(agrees(rule, row) and assign(i+1, remaining[:j]+remaining[j+1:])
                    for j, row in enumerate(remaining))
                or (rule.get("optional", False) and assign(i+1, remaining)))

    words = spec["expected"].get("required_content", [])
    ok = assign(0, rows) and (not words or any(contains(r["content"], words) for r in rows))
    return result(100 if ok else 0, "matched" if ok else "write mismatch", items)


def calibrated_search(value, spec):
    p = spec["expected"]
    texts = value["contents"]
    if any(contains(t, p["must_absent"]) for t in texts):
        return result(0, "forbidden recall", value)
    if not value["complete"]:
        return result(None, "incomplete", value)
    ok = not p["must_have"] or any(contains(t, p["must_have"]) for t in texts)
    return result(100 if ok else 0, "matched" if ok else "missing recall", value)


def lifecycle(raw, spec):
    events = [e for t in raw["turns"] for e in t["events"]]
    states = raw["states"]
    # Check the persisted version chain, including the absence of duplicate rows.
    expected = {}
    latest = {}
    for e in events:
        key = (e["memory_type"], e["subject"], e["dimension"])
        if e["action"] == "duplicate":
            if latest.get(key) != e["id"]:
                return result(0, "invalid duplicate", states)
            continue
        if e["action"] == "supersede":
            if key not in latest:
                return result(0, "missing predecessor", states)
            expected[latest[key]] = "superseded"
        latest[key] = e["id"]
        expected[e["id"]] = "active"
    ok = states == expected
    return result(100 if ok else 0, "verified" if ok else "unexpected persisted state", states)


def prepare(case, raw, calibrated, changes):
    native = deepcopy(case)
    original = transcript(case)
    turns = {t["turn"]: t for t in raw["turns"]}
    if len(turns) != len(raw["turns"]) or raw.get("case_id", case["id"]) != case["id"]:
        raise ValueError("invalid recording")
    probes = iter(raw["probes"])
    patch = changes.get(native["id"], {})
    expected_writes = source_gold(case)["expected_writes"]
    rows = {}
    for i, step in enumerate(native["steps"]):
        inp = step["input"]
        memory = {}
        if "turn" in inp:
            turn = inp["turn"]
            if turn in turns and "events" in turns[turn]:
                if turns[turn].get("original", original[turn]) != original[turn]:
                    raise ValueError("turn mismatch")
                memory["writes"] = [project(e) for e in turns[turn]["events"]]
            if calibrated:
                rules = patch.get("writes", expected_writes)
                target = [w for w in rules if w["turn"] == turn]
                words = patch.get("required_content", {}).get(str(turn), [])
                step["expectations"] = {"process": {"write": dict(writes=target, required_content=words)}}
        else:
            p = next(probes, None)
            if p and p["query"] == inp["question"]:
                if "hits" in p:
                    memory["ranking"] = dict(contents=[h["content"] for h in p["hits"]], complete=True)
                if "text" in p:
                    memory["context"] = dict(contents=[p["text"]], complete=True)
            if calibrated:
                exp = step["expectations"]["process"]
                exp["search"].update(patch.get("queries", {}).get(inp["question"], {}))
                exp["context"] = exp["search"]
        rows[native["id"], i] = dict(input=inp, status="recorded", memory=memory)
    if calibrated:
        native.update(version="memory-process-v2", rubric_ref="memory-process@2.0")
        final = native["steps"][-1]
        final["expectations"]["process"]["state"] = "persisted versions"
        if "states" in raw and all("events" in turns.get(t["turn"], {}) for t in original if t["role"] == "user"):
            rows[native["id"], len(native["steps"])-1]["memory"]["lifecycle"] = dict(
                turns=raw["turns"], states=raw["states"])
    return native, rows


def memory_pack():
    evaluators = dict(writes=writes, probe=probe, calibrated_writes=calibrated_writes,
                      calibrated_search=calibrated_search, lifecycle=lifecycle)
    return DomainPack("memory", {name: value_evaluator(fn) for name, fn in evaluators.items()})


def replay(paths, output):
    cases = load_cases(CASES)
    changes = json.loads(CASES.with_name("memory_calibration.json").read_text(encoding="utf-8-sig"))
    records = {}
    sources = {}
    ids = {c["id"] for c in cases}
    if changes.keys() - ids:
        raise ValueError("unknown calibration case")
    for path in paths:
        for file in path.glob("*.json"):
            row = json.loads(file.read_text(encoding="utf8"))
            if file.stem != row["case_id"] or file.stem not in ids:
                raise ValueError("unexpected case file: " + file.name)
            records[file.stem] = row
            sources[file.stem] = str(file)
    output.mkdir(parents=True, exist_ok=False)
    for version in (1, 2):
        native, observations = [], {}
        for case in cases:
            raw = records.get(case["id"], {"turns": [], "probes": []})
            item, rows = prepare(case, raw, version == 2, changes)
            native.append(item)
            observations.update(rows)
        name = "memory-process" + ("-v2" if version == 2 else "")
        rubric = json.loads((Path(__file__).parent/"rubrics"/(name+".json")).read_text(encoding="utf-8-sig"))
        report = assess(native, observations, {}, registry=memory_pack().registry(), rubric=rubric)
        report.update(sources=sources, eval="memory")
        (output/f"v{version}.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf8")
        print(name, report["passed"], report["failed"], report["unknown"], report["coverage"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    replay(args.paths, args.out)

"""Canonical Memory TestCase loader and lossless historical corpus migration."""
import json

from ..core import validate
from ..core.models import Step, TestCase


def read_jsonl(path, check):
    """Read objects and retain filename/line information for validation errors."""
    with path.open(encoding="utf-8-sig") as stream:
        rows = []
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                check(row)
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            rows.append(row)
    return rows


def load_cases(path, *, version=None):
    seen = set()

    def check(row):
        check_case(row)
        if version is not None and row["version"] != version:
            raise ValueError(f"unsupported case version: {row['version']!r}; expected {version!r}")
        if row["id"] in seen:
            raise ValueError(f"duplicate case: {row['id']}")
        seen.add(row["id"])

    return validate(read_jsonl(path, check))


def check_case(case):
    # Core normalization deliberately accepts old aliases; authoring does not.
    if not isinstance(case, dict):
        raise ValueError("expected a case object")
    extra = case.keys() - TestCase.__annotations__.keys()
    if extra:
        raise ValueError(f"invalid case fields: {sorted(extra)}")
    if not isinstance(case.get("id"), str) or not case["id"].strip():
        raise ValueError("case id required")
    if not isinstance(case.get("version"), str) or not case["version"].strip():
        raise ValueError("case version required")
    if (case.get("domain") != "memory" or not isinstance(case.get("metadata"), dict)
            or not isinstance(case.get("rubric_ref"), str) or not case["rubric_ref"].strip()
            or case.get("mode") not in ("combined", "process_only", "answer_only")):
        raise ValueError("memory requires domain, metadata, rubric_ref and mode")
    if not isinstance(case.get("steps"), list) or not case["steps"]:
        raise ValueError("case steps required")
    for step in case["steps"]:
        if not isinstance(step, dict):
            raise ValueError("expected a step object")
        extra = step.keys() - (Step.__annotations__.keys() - {"answer", "process"})
        if extra:
            raise ValueError(f"invalid step fields: {sorted(extra)}")
        if not isinstance(step.get("input"), dict):
            raise ValueError("missing or invalid step input")
    validate([case])


def main_case(source):
    """Convert the former authoring input. Use only for explicit historical imports."""
    gold = source["gold"]
    steps = []
    for i, turn in enumerate(source["turns"]):
        if turn["role"] != "user":
            continue
        step = dict(input=dict(question=turn["content"], turn=i))
        writes = [w for w in gold["expected_writes"] if w["turn"] == i]
        actions = [a["action"] for a in gold["expected_actions"] if a["turn"] == i]
        if writes or actions or any(d["turn"] == i for d in gold["expected_drops"]):
            step["expectations"] = dict(process=dict(write=dict(writes=writes, actions=actions)))
        steps.append(step)
    for p in source["probes"]:
        steps.append(dict(input=dict(question=p["query"], top_k=p["top_k"]),
                          expectations=dict(process=dict(search=p))))
    return dict(id=source["case_id"], version="memory-process-v1", domain="memory", mode="process_only",
                rubric_ref="memory-process@1.0", metadata=dict(
                    scenario=source.get("scenario"), fixture_actor=source.get("user_id"),
                    transcript=source["turns"], annotations=dict(
                        # These source labels were never independent checks. Keep them
                        # verbatim and retain the original action ordering and payload.
                        expected_actions=gold["expected_actions"], expected_drops=gold["expected_drops"],
                        scoring=source.get("scoring"),
                    )), steps=steps)


def source_gold(case):
    """Reconstruct the archival gold for validating older capture envelopes."""
    meta = case["metadata"]["annotations"]
    return dict(expected_writes=[w for step in case["steps"] for w in
                                 step.get("expectations", {}).get("process", {}).get("write", {}).get("writes", [])],
                expected_actions=meta["expected_actions"], expected_drops=meta["expected_drops"])


def transcript(case):
    return case["metadata"]["transcript"]


def probes(case):
    return [step["expectations"]["process"]["search"] for step in case["steps"]
            if "top_k" in step["input"]]

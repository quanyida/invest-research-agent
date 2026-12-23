from functools import partial

from ..core.extensions import DomainPack
from .historical import legacy
from .review import memory_pack


def _memory_cases(cases, raw, *, process_only):
    if raw is None:
        raise ValueError("legacy memory formats require --frozen")
    ids = [c["id"] if "steps" in c else c["case_id"] for c in cases]
    records = {row["case_id"]: row for row in raw}
    if len(records) != len(raw) or records.keys() - set(ids):
        raise ValueError("duplicate or unknown frozen case")
    native, observations = [], []
    for cid, source in zip(ids, cases, strict=True):
        case, rows = legacy(source, records.get(cid, {}), process_only=process_only)
        native.append(case)
        observations.extend(dict(row, case=cid, step=i, input=step["input"])
                            for i, (step, row) in enumerate(zip(case["steps"], rows, strict=True)))
    return native, observations


def domain_pack():
    return DomainPack("memory", memory_pack().evaluators, {
        "legacy": partial(_memory_cases, process_only=False),
        "memory-process": partial(_memory_cases, process_only=True),
    })

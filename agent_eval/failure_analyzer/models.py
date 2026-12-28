"""Trace locators and a small JSON-friendly attribution contract."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

Confidence = Literal["confirmed", "probable", "unknown"]


@dataclass(frozen=True)
class Ref:
    source: str
    pointer: str
    line: int | None = None


@dataclass(frozen=True)
class Finding:
    failure_category: str | None
    mechanism: str
    symptom: str
    proximate_cause: str
    root_cause_hypothesis: str
    target_component: str | None
    confidence: Confidence
    supporting_evidence: tuple[Ref, ...]

    def as_dict(self):
        return asdict(self)


def pointer_get(value, pointer):
    if pointer == "":
        return value
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise KeyError(pointer)
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not token.isascii() or not token.isdecimal():
                raise KeyError(pointer)
            token = int(token)
        value = value[token]
    return value


@dataclass(frozen=True)
class StepTrace:
    case_id: str
    step: int
    status: str
    observation: dict | None
    observation_line: int | None
    case: dict
    case_line: int
    score_step: dict | None
    score_pointer: str
    case_status_pointer: str
    legacy_note: dict | None = None
    legacy_line: int | None = None

    def ob(self, path=""):
        return Ref("observations", path, self.observation_line)

    def rubric(self, path=""):
        return Ref("report", self.score_pointer + path)

    def gold(self):
        return Ref("cases", "", self.case_line)

    def legacy(self, path=""):
        return Ref("answer_audit", path, self.legacy_line)

"""Built-in rules, cache-only judge replay and trusted evaluator registration."""
from collections import Counter
from decimal import Decimal
import hashlib
import json
import math
import re
from typing import Callable

from .models import EvaluationResult, Observation, TestCase, has_trace, lookup

Evaluator = Callable[[TestCase, Observation, dict], dict]


class InvalidResult(ValueError):
    """Malformed scoring contracts are configuration errors, not agent failures."""


def result(score, reason, evidence=None, **extra):
    """A scorer supplies its measurement. The registry applies the configured threshold."""
    return dict(score=score, reason=reason, evidence=evidence, **extra)


def model_judge(cache, invoke=None):
    """Supply a trusted callable only when explicitly requesting new verdicts."""
    def evaluate(value, spec):
        request = dict(model=spec["model"], version=spec["version"],
                       outputs=value, reference_outputs=spec["expected"])
        key = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if key not in cache:
            if invoke is None:
                return result(None, "missing verdict", key)
            cache[key] = invoke(request)
        return dict(cache[key], verdict=key)
    return evaluate


def rule(value, spec):
    expected = spec["expected"]
    kind = spec["evaluator"]
    if kind == "exact":
        ok = value == expected
    elif kind == "contains":
        ok = expected in value
    elif kind in ("contains_all", "contains_none"):
        if not isinstance(expected, list):
            raise ValueError("list expectation required")
        ok = (all(item in value for item in expected) if kind == "contains_all"
              else not any(item in value for item in expected))
    elif kind == "absent":
        ok = expected not in value
    elif kind == "regex":
        ok = bool(re.search(expected, value))
    elif kind == "number":
        unit = re.escape(expected["unit"])
        numbers = re.findall(r"(?<![\d.,+-])([+-]?\d+(?:\.\d+)?)\s*" + unit + r"(?![/a-zA-Z0-9])", str(value))
        target = Decimal(str(expected["value"]))
        ok = any(abs(Decimal(n) - target) <= Decimal(str(expected.get("tolerance", 0))) for n in numbers)
    elif kind == "trajectory":
        names = [event["name"] for event in value
                 if "type" not in spec or event.get("type") == spec["type"]]
        mode = spec.get("mode", "strict")
        ok = {"strict": names == expected, "unordered": Counter(names) == Counter(expected),
              "subset": Counter(names) <= Counter(expected),
              "superset": Counter(names) >= Counter(expected)}[mode]
    else:
        raise ValueError(kind)
    return result(100 if ok else 0, "matched" if ok else "mismatch", value)


BUILTINS = dict.fromkeys(("exact", "contains", "contains_all", "contains_none", "absent", "regex", "number", "trajectory"), rule)


def value_evaluator(fn):
    """Adapt the original fn(value, spec) interface without changing its scoring rules."""
    def evaluate(case, observation, spec):
        return fn(lookup(observation, spec["path"]), spec)
    return evaluate


def check_fields(fields):
    if not isinstance(fields, (list, tuple)) or any(
            not isinstance(k, str) or not all(part.strip() for part in k.split(".")) for k in fields):
        raise ValueError("expected a list of observation field paths")


def percent(row):
    maximum = row.get("max_score", 100)
    return row["score"] if maximum == 100 else row["score"] * 100 / maximum


def finalize(name, outcome, limit) -> EvaluationResult:
    if not isinstance(outcome, dict) or "score" not in outcome or not isinstance(outcome.get("reason"), str):
        raise InvalidResult("expected score and reason: " + name)
    score = outcome["score"]
    maximum = outcome.get("max_score", 100)
    status = outcome.get("status", "insufficient_data" if score is None else "scored")
    if (type(maximum) not in (int, float) or not math.isfinite(maximum) or maximum <= 0
            or (score is not None and (type(score) not in (int, float) or not 0 <= score <= maximum))
            or status not in ("scored", "not_applicable", "insufficient_data", "error")
            or (score is None) != (status != "scored")
            or not isinstance(outcome.get("details", {}), dict)):
        raise InvalidResult("invalid score or evaluator status: " + name)
    passed = None
    if score is not None:
        if not isinstance(outcome.get("passed", True), bool):
            raise InvalidResult("invalid evaluator gate: " + name)
        passed = percent(outcome) >= limit and outcome.get("passed", True)
    return dict(outcome, evaluator_id=name, max_score=maximum, status=status, passed=passed,
                reason=outcome["reason"], evidence=outcome.get("evidence"), details=outcome.get("details", {}))


class EvaluatorRegistry:
    """An explicit, per-run registry. JSON selects a name, never an import or callable."""

    def __init__(self, plugins=None):
        legacy = BUILTINS | {"judge": model_judge({})} | (plugins or {})
        self._entries = {k: (value_evaluator(fn), ()) for k, fn in legacy.items()}

    def register(self, name: str, evaluator: Evaluator, *, requires=()):
        if name in self._entries:
            raise ValueError("duplicate evaluator: " + name)
        if not name.strip() or not callable(evaluator):
            raise ValueError("invalid evaluator")
        check_fields(requires)
        self._entries[name] = (evaluator, tuple(requires))

    def __contains__(self, name):
        return name in self._entries

    def evaluate(self, case, obs, spec, *, group="answer", mode="auto") -> EvaluationResult:
        name = spec["evaluator"]
        fn, needs = self._entries[name]
        fields = dict.fromkeys([spec["path"], *needs, *spec.get("requires", [])])
        missing = [path for path in fields if lookup(obs, path) is None]
        if group == "answer" and obs.get("status") in {"error", "timeout", "missing"}:
            outcome = result(None, "missing " + spec["path"])
        elif missing:
            black_box = mode == "black_box" or (mode == "auto" and not has_trace(obs)
                                                and obs.get("answer") is not None)
            status = "not_applicable" if black_box and group == "process" else "insufficient_data"
            outcome = result(None, "missing " + ", ".join(missing), status=status,
                             details={"recollect": missing})
        else:
            try:
                outcome = fn(case, obs, spec)
            except InvalidResult:
                raise
            except Exception as exc:
                # One broken evaluator must not discard other scores or disclose raw payloads.
                outcome = result(None, "evaluator failed: " + type(exc).__name__, status="error")
        return finalize(name, outcome, spec.get("threshold", 85))

"""Portable evaluation core. No application imports or network access."""
from collections import Counter
from decimal import Decimal
import hashlib
import json
import math
import re

from .rubric import bind, validate_mode


def lookup(data, path):
    for key in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def result(score, reason, evidence=None):
    return dict(score=score, reason=reason, evidence=evidence)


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


def weight(obj):
    n = obj.get("weight", 1)
    if not isinstance(n, (float, int)) or not math.isfinite(n) or n <= 0:
        raise ValueError("weight must be positive")
    return n


def mean(rows):
    pairs = [(r["score"], weight(r)) for r in rows if r["score"] is not None]
    if pairs:
        return sum(s * w for s, w in pairs) / sum(w for _, w in pairs)


def validate(cases):
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("empty dataset or duplicate case")
    for case in cases:
        weight(case)
        threshold(case)
        if not case.get("id") or not case.get("version"):
            raise ValueError("case id and version required")
        validate_mode(case)
        for step in case["steps"]:
            weight(step)
            if "input" not in step:
                raise ValueError("missing input")


def threshold(obj):
    n = obj.get("threshold", 85)
    if not 0 <= n <= 100:
        raise ValueError("invalid threshold")
    return n


def assess(cases, observations, profile, plugins=None, *, rubric=None):
    validate(cases)
    registry = BUILTINS | {"judge": model_judge({})} | (plugins or {})
    cases = bind(cases, rubric, profile, registry)
    reports = []
    for case in cases:
        steps, checks = [], []
        cutoff = threshold(profile | case)
        for i, step in enumerate(case["steps"]):
            obs = observations.get((case["id"], i), {})
            if obs and obs["input"] != step["input"]:
                raise ValueError("observation input mismatch")
            parts = []
            for group in ("answer", "process"):
                for key, base in step.get(group, {}).items():
                    spec = {"path": "answer" if group == "answer" else "events",
                            "required": False, "threshold": 85, "weight": 1, "version": "1", **base}
                    for layer in (profile, case, step):
                        spec.update(layer.get("checks", {}).get(key, {}))
                    if not isinstance(spec["required"], bool):
                        raise ValueError("required must be boolean")
                    fn = registry[spec["evaluator"]]
                    value = lookup(obs, spec["path"])
                    if group == "answer" and obs.get("status") in {"error", "timeout", "missing"}:
                        value = None
                    limit = threshold(spec)
                    outcome = (result(None, "missing " + spec["path"]) if value is None
                               else fn(value, spec))
                    score = outcome["score"]
                    if score is not None and not 0 <= score <= 100:
                        raise ValueError("invalid score")
                    passed = None if score is None else score >= limit and outcome.get("passed", True)
                    parts.append(dict(outcome, id=key, group=group, config=spec,
                                      weight=weight(spec), passed=passed))
            steps.append(dict(index=i, status=obs.get("status", "missing"), checks=parts,
                              weight=weight(step), score=mean(parts)))
            checks.extend(parts)
        score = mean(steps)
        gates = [r["passed"] for r in checks if r["config"]["required"]]
        if False in gates:
            status = "fail"
        elif None in gates or score is None:
            status = "unknown"
        else:
            status = "pass" if score >= cutoff else "fail"
        reports.append(dict(id=case["id"], domain=case.get("domain", "generic"), version=case["version"],
                            weight=weight(case), threshold=cutoff, steps=steps, score=score, status=status))
    counts = Counter(c["status"] for c in reports)
    items = [r for c in reports for s in c["steps"] for r in s["checks"]]
    rated = sum(r["score"] is not None for r in items)
    report = dict(profile=profile, cases=reports, score=mean(reports), passed=counts["pass"],
                failed=counts["fail"], unknown=counts["unknown"], pass_rate=counts["pass"]/len(cases),
                rated=rated, expected=len(items), coverage=rated/len(items))
    if rubric is not None:
        report["rubric"] = rubric
    return report

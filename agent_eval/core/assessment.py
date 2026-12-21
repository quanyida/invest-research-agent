"""Bind rules once and retain the original check → step → case aggregation."""
from collections import Counter
import math

from ..rubric import GROUPS, bind, validate_mode
from .evaluator import EvaluatorRegistry, check_fields, percent
from .models import missing_fields, normalize_case, normalize_observation, visibility


def weight(obj):
    n = obj.get("weight", 1)
    if type(n) not in (float, int) or not math.isfinite(n) or n <= 0:
        raise ValueError("weight must be positive")
    return n


def mean(rows):
    pairs = [(percent(r), weight(r)) for r in rows if r["score"] is not None]
    if pairs:
        return sum(s * w for s, w in pairs) / sum(w for _, w in pairs)


def validate(cases):
    cases = [normalize_case(c) for c in cases]
    if any(not isinstance(c.get("id"), str) or not c["id"].strip() or not c.get("version") for c in cases):
        raise ValueError("case id and version required")
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("empty dataset or duplicate case")
    for case in cases:
        for obj in (case, *case["steps"]):
            if obj.get("observation_mode", "auto") not in ("auto", "black_box", "white_box"):
                raise ValueError("invalid observation_mode")
            check_fields(obj.get("required_fields", []))
        weight(case)
        threshold(case)
        validate_mode(case)
        for step in case["steps"]:
            weight(step)
            if "input" not in step:
                raise ValueError("missing input")
    return cases


def threshold(obj):
    n = obj.get("threshold", 85)
    if type(n) not in (float, int) or not 0 <= n <= 100:
        raise ValueError("invalid threshold")
    return n


def plan(cases, rubric, profile, registry):
    cases = validate(cases)
    configured = {}
    for case in bind(cases, rubric, profile, registry):
        threshold(profile | case)
        for i, step in enumerate(case["steps"]):
            configured[case["id"], i] = []
            for group in GROUPS:
                for key, base in step.get(group, {}).items():
                    spec = {"path": "answer" if group == "answer" else "events",
                            "required": False, "threshold": 85, "weight": 1, "version": "1", **base}
                    for layer in (profile, case, step):
                        spec.update(layer.get("checks", {}).get(key, {}))
                    if not isinstance(spec["required"], bool):
                        raise ValueError("required must be boolean")
                    if spec.get("evaluator") not in registry:
                        raise ValueError("unknown evaluator: " + str(spec.get("evaluator")))
                    check_fields([spec["path"]])
                    check_fields(spec.get("requires", []))
                    threshold(spec)
                    weight(spec)
                    configured[case["id"], i].append((group, key, spec))
    return cases, configured


def assess(cases, observations, profile, plugins=None, *, rubric=None, registry=None):
    if registry is not None and plugins:
        raise ValueError("pass legacy plugins to EvaluatorRegistry or assess, not both")
    registry = registry or EvaluatorRegistry(plugins)
    cases, configured = plan(cases, rubric, profile, registry)
    reports, collection_errors, recollect = [], [], []
    for case in cases:
        steps, checks = [], []
        collection_failed = False
        cutoff = threshold(profile | case)
        for i, step in enumerate(case["steps"]):
            obs = normalize_observation(observations.get((case["id"], i), {}))
            if obs and obs.get("input") != step["input"]:
                raise ValueError("observation input mismatch")
            if obs.setdefault("case", case["id"]) != case["id"] or obs.setdefault("step", i) != i:
                raise ValueError("observation identity mismatch")
            mode = visibility(case, step)
            absent = missing_fields(case, step, obs)
            parts = []
            needed = list(absent)
            for group, key, spec in configured[case["id"], i]:
                outcome = registry.evaluate(case, obs, spec, group=group, mode=mode)
                fields = outcome["details"].get("recollect", [])
                needed.extend(fields)
                if mode == "white_box":
                    absent.extend(fields)
                parts.append(dict(outcome, id=key, group=group, config=spec, weight=weight(spec)))
            if needed:
                recollect.append(dict(case=case["id"], step=i, fields=list(dict.fromkeys(needed))))
            if absent:
                collection_failed = True
                collection_errors.append(dict(case=case["id"], step=i, fields=list(dict.fromkeys(absent))))
            steps.append(dict(index=i, status=obs.get("status", "missing"), checks=parts,
                              weight=weight(step), score=mean(parts)))
            checks.extend(parts)
        score = mean(steps)
        gates = [r["passed"] for r in checks if r["config"]["required"]]
        if False in gates or collection_failed:
            status = "fail"
        elif None in gates or score is None or any(r["status"] == "error" for r in checks):
            status = "unknown"
        else:
            status = "pass" if score >= cutoff else "fail"
        reports.append(dict(id=case["id"], domain=case.get("domain", "generic"), version=case["version"],
                            weight=weight(case), threshold=cutoff, steps=steps, score=score, status=status))
    counts, totals = summarize_cases(reports)
    report = dict(profile=profile, cases=reports, passed=counts["pass"], failed=counts["fail"],
                  unknown=counts["unknown"], collection_errors=collection_errors, recollect=recollect,
                  **totals)
    if rubric is not None:
        report["rubric"] = rubric
    return report


def summarize_cases(reports):
    """Aggregate assessed cases, including cohorts assembled from historical reports."""
    counts = Counter(c["status"] for c in reports)
    items = [r for c in reports for s in c["steps"] for r in s["checks"]]
    rated = sum(r["score"] is not None for r in items)
    return counts, dict(score=mean(reports), pass_rate=counts["pass"]/len(reports),
                        rated=rated, expected=len(items), coverage=rated/len(items),
                        evaluation_statuses=dict(Counter(r.get("status", "unknown") for r in items)))

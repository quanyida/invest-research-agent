"""Bind semantic expectations to scoring rules without changing collected cases."""

import math

GROUPS = ("answer", "process")
MODES = {"answer_only": {"answer"}, "process_only": {"process"}, "combined": set(GROUPS)}


def groups(step):
    values = step.get("expectations", step)
    if "expectations" in step and (
        not isinstance(values, dict) or values.keys() - set(GROUPS)
        or any(g in step for g in GROUPS)
    ):
        raise ValueError("invalid or mixed expectations")
    for group in GROUPS:
        checks = values.get(group, {})
        if not isinstance(checks, dict):
            raise ValueError("expected a mapping of check ids")
        yield group, checks


def validate_mode(case):
    active = set()
    for step in case["steps"]:
        seen = set()
        for group, checks in groups(step):
            if checks:
                active.add(group)
            for key, value in checks.items():
                if not isinstance(key, str) or not key.strip() or key in seen:
                    raise ValueError("invalid or duplicate check id")
                seen.add(key)
                if "expectations" in step:
                    if value is None:
                        raise ValueError("missing expectation")
                elif not isinstance(value, dict) or (value.get("expected") is None and not (
                    group == "answer" and case.get("pending")
                )):
                    raise ValueError("missing expected value")
    mode = case.get("mode")
    if not active or ("mode" in case and (not isinstance(mode, str) or MODES.get(mode) != active)):
        raise ValueError("empty expectations or case mode mismatch")
    if active == {"process"} and mode != "process_only":
        raise ValueError("declare mode process_only for process-only cases")


def bind(cases, rubric, profile, evaluators):
    external = any("expectations" in s for c in cases for s in c["steps"])
    if not external:
        if rubric is not None:
            raise ValueError("rubric requires expectations")
        return cases
    if not isinstance(rubric, dict) or not all(
        isinstance(rubric.get(k), str) and rubric[k].strip() for k in ("id", "version")
    ) or not isinstance(rubric.get("criteria"), list):
        raise ValueError("rubric id, version and criteria required")
    rules = {}
    additional = {}
    for rule in rubric["criteria"]:
        if not isinstance(rule, dict) or not all(
            isinstance(rule.get(k), str) and rule[k].strip() for k in ("id", "target", "evaluator")
        ) or rule["id"] in rules or {"expected", "path"} & rule.keys():
            raise ValueError("invalid or duplicate rubric criterion")
        if rule["evaluator"] not in evaluators:
            raise ValueError("unknown evaluator: " + rule["evaluator"])
        weight, threshold = rule.get("weight", 1), rule.get("threshold", 85)
        if (type(weight) not in (int, float) or not math.isfinite(weight) or weight <= 0
                or type(threshold) not in (int, float) or not 0 <= threshold <= 100
                or not isinstance(rule.get("required", False), bool)):
            raise ValueError("invalid criterion scoring: " + rule["id"])
        spec = rule.copy()
        spec["path"] = spec.pop("target")
        if "expectation_ref" in spec:
            ref = spec.pop("expectation_ref")
            if not isinstance(ref, str) or not ref.strip() or ref == rule["id"]:
                raise ValueError("invalid expectation_ref")
            additional.setdefault(ref, []).append(rule["id"])
        rules[spec.pop("id")] = spec

    # A second metric can consume an existing expectation without editing a frozen case.
    declared = {key for c in cases for s in c["steps"] for _, group in groups(s) for key in group}
    if additional.keys() - declared or any(k in declared for keys in additional.values() for k in keys):
        raise ValueError("unknown or conflicting expectation_ref")

    def resolve(case, step):
        if "expectations" not in step:
            return step
        resolved = step.copy()
        del resolved["expectations"]
        for group, checks in groups(step):
            expanded = [(name, value) for key, value in checks.items()
                        for name in (key, *additional.get(key, []))]
            for key, expected in expanded:
                if key not in rules:
                    raise ValueError("missing rubric criterion: " + key)
                for layer in (profile, case, step):
                    if {"expected", "evaluator", "path"} & layer.get("checks", {}).get(key, {}).keys():
                        raise ValueError("cannot override rubric binding: " + key)
                resolved.setdefault(group, {})[key] = dict(rules[key], expected=expected)
        return resolved

    return [dict(c, steps=[resolve(c, step) for step in c["steps"]]) for c in cases]

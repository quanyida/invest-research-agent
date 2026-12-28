"""Analyze normalized Eval output without mutating or recomputing its scores."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
import hashlib
from typing import Any

from agent_eval.core import normalize_case
from .catalog import COMPONENTS, RECIPES, TAXONOMY
from .detector import detect
from .models import Ref, StepTrace, pointer_get

_ORDER = {"unknown": 0, "probable": 1, "confirmed": 2}


def _stable(prefix, *pieces):
    return prefix + hashlib.sha256("\x1f".join(str(x) for x in pieces).encode()).hexdigest()[:12]


def _index(rows, key):
    out = {}
    for line, row in rows:
        identity = key(row)
        if identity in out:
            raise ValueError("duplicate input identity")
        out[identity] = (line, row)
    return out


def _ob_key(row):
    wrapped = row.get("observation")
    embedded = wrapped if isinstance(wrapped, dict) else row
    cid = row.get("case") or row.get("case_id") or embedded.get("case") or embedded.get("case_id")
    step = row.get("step", embedded.get("step", 0))
    if not isinstance(cid, str) or type(step) is not int or step < 0:
        raise ValueError("invalid observation identity")
    if (embedded.get("case", embedded.get("case_id", cid)) != cid
            or embedded.get("step", step) != step):
        raise ValueError("conflicting observation identity")
    return cid, step


def _get_step_status(case_status, step, index, total):
    if case_status == "pass":
        return "pass"
    if step is None:
        return "unknown"
    checks = step.get("checks") or []
    if total > 1 and checks and all(c.get("passed") is True for c in checks) and index < total - 1:
        return "pass"
    return case_status if case_status in {"fail", "unknown"} else "unknown"


def analyze(cases, observations, report, *, manifest=None, answer_audit=(), hypotheses=()):
    """Rows are (physical line, raw object) pairs; the result contains no raw answer text."""
    source_cases = _index(cases, lambda c: normalize_case(c)["id"])
    source_obs = _index(observations, _ob_key)
    source_audit = _index(answer_audit, lambda r: r["id"])
    scores = _index(enumerate(report["cases"]), lambda c: c["id"])
    if set(scores) != set(source_cases):
        raise ValueError("case/report identity mismatch")
    possible = {(cid, i) for cid, (_, case) in source_cases.items()
                for i in range(len(normalize_case(case)["steps"]))}
    if set(source_obs) - possible:
        raise ValueError("unknown observation identity")
    tables = {
        "cases": dict(cases), "observations": dict(observations), "answer_audit": dict(answer_audit),
    }
    references = {}

    def register(ref: Ref):
        root = report if ref.source == "report" else tables[ref.source][ref.line]
        # Check that every programmatic locator resolves to the actual snapshot.
        pointer_get(root, ref.pointer)
        key = _stable("REF-", ref.source, ref.line, ref.pointer)
        references[key] = asdict(ref)
        return key

    output = []
    for cid, (case_line, raw_case) in source_cases.items():
        scored_at, scored = scores[cid]
        inputs = normalize_case(raw_case)["steps"]
        scored_steps = _index(enumerate(scored.get("steps") or []), lambda r: r["index"])
        if set(scored_steps) - set(range(len(inputs))):
            raise ValueError("report contains unknown step")
        for i, step in enumerate(inputs):
            at, score_step = scored_steps.get(i, (None, None))
            line, stored = source_obs.get((cid, i), (None, None))
            prefix = "/observation" if stored is not None and isinstance(stored.get("observation"), dict) else ""
            obs = stored["observation"] if prefix else stored
            if obs is not None:
                for record in (stored, obs):
                    captured = record.get("input", record.get("request", step["input"]))
                    if captured != step["input"]:
                        raise ValueError("case/observation input mismatch")
            review_line, note = source_audit.get(cid, (None, None)) if i == len(inputs) - 1 else (None, None)
            status_path = f"/cases/{scored_at}/status"
            score_path = f"/cases/{scored_at}/steps/{at}" if at is not None else f"/cases/{scored_at}"
            status = _get_step_status(scored.get("status"), score_step, i, len(inputs))
            trace = StepTrace(cid, i, status, obs, line, raw_case, case_line, score_step, score_path,
                              status_path, note, review_line)
            findings = []
            for finding in detect(trace):
                keys = [register(Ref(r.source, prefix + r.pointer, r.line) if r.source == "observations" else r)
                        for r in finding.supporting_evidence]
                findings.append(asdict(finding) | {"supporting_evidence": list(dict.fromkeys(keys))})
            fault = obs.get("fault") if obs else None
            lane = ("injected_fault" if isinstance(fault, dict) and fault.get("armed") else
                    "worker_control" if obs and obs.get("failure_layer") == "expected_worker_fencing" else "regular")
            output.append({
                "case_id": cid, "step": i, "eval_case_status": scored["status"],
                "step_status": status, "eval_score": scored.get("score"), "lane": lane,
                "eval_status_ref": register(Ref("report", status_path)),
                "primary": findings[0] if findings else None, "secondary": findings[1:],
            })
    clusters, proposals = _cluster(output)
    for row in output:
        item = row["primary"]
        key = (item["mechanism"], row["lane"]) if item else None
        row["improvements"] = [p["improvement_id"] for p in proposals if p["key"] == key]
    referenced = _validate_hypotheses(hypotheses, output)
    counts = Counter((row["primary"]["failure_category"] or "unknown")
                     for row in output if row["primary"])
    return dict(schema_version=1, taxonomy=TAXONOMY, manifest=manifest or {}, references=references,
                cases=output, clusters=clusters, improvements=proposals,
                distribution=dict(sorted(counts.items())),
                coverage=dict(cases=len(source_cases), steps=len(output), observations=len(source_obs),
                              with_failures=sum(row["primary"] is not None for row in output)),
                model_hypotheses=referenced)


def _cluster(rows):
    groups = defaultdict(list)
    for row in rows:
        cause = row["primary"]
        if cause and cause["failure_category"] is not None and not cause["mechanism"].startswith("legacy_"):
            groups[(cause["failure_category"], cause["mechanism"], row["lane"])].append(row)
    clusters, proposals = [], []
    for (category, mechanism, lane), items in groups.items():
        case_ids = sorted({r["case_id"] for r in items})
        causes = [r["primary"] for r in items]
        cid = _stable("FC-", category, mechanism, lane)
        confidence = min((c["confidence"] for c in causes), key=_ORDER.get)
        refs = list(dict.fromkeys(ref for cause in causes for ref in cause["supporting_evidence"]))
        components = sorted({c["target_component"] for c in causes})
        hypotheses = list(dict.fromkeys(c["root_cause_hypothesis"] for c in causes))
        # Same specific mechanism from independent cases, not merely the same broad class.
        clusters.append(dict(cluster_id=cid, failure_category=category, mechanism=mechanism, lane=lane,
                             affected_cases=case_ids, affected_components=components,
                             common_symptoms=list(dict.fromkeys(c["symptom"] for c in causes)),
                             common_root_cause="；".join(hypotheses), supporting_evidence=refs,
                             pattern="recurring" if len(case_ids) > 1 else "isolated",
                             confidence=confidence, priority="high" if len(case_ids) > 1 else "normal"))
        if recipe := RECIPES.get(mechanism):
            component, change, risk = recipe
            proposals.append(dict(improvement_id=_stable("IMP-", cid), cluster_id=cid, key=(mechanism, lane),
                                  target_component=component, observed_problem=causes[0]["symptom"],
                                  root_cause="；".join(hypotheses), proposed_change=change,
                                  expected_effect="降低该失败模式复现率，保持原 Rubric、金标和安全门槛。",
                                  regression_risks=[risk], validation_cases=case_ids,
                                  supporting_evidence=refs, confidence=confidence))
    rank = {row["cluster_id"]: (-len(row["affected_cases"]), -_ORDER[row["confidence"]], row["cluster_id"])
            for row in clusters}
    return (sorted(clusters, key=lambda row: rank[row["cluster_id"]]),
            sorted(proposals, key=lambda row: rank[row["cluster_id"]]))


def _validate_hypotheses(drafts, rows):
    by_step = {(row["case_id"], row["step"]): row for row in rows}
    result = []
    keys = {"case_id", "step", "confidence", "hypothesis", "target_component", "supporting_evidence"}
    for draft in drafts:
        if not isinstance(draft, dict) or set(draft) != keys:
            raise ValueError("invalid hypothesis schema")
        if (not isinstance(draft["case_id"], str) or not isinstance(draft["hypothesis"], str)
                or not draft["hypothesis"].strip() or len(draft["hypothesis"]) > 1800
                or type(draft["step"]) is not int or draft["step"] < 0
                or not isinstance(draft["target_component"], str) or draft["target_component"] not in COMPONENTS
                or draft["confidence"] not in ("probable", "unknown")):
            raise ValueError("invalid hypothesis identity or confidence")
        row = by_step.get((draft["case_id"], draft["step"]))
        if not row or not row["primary"]:
            raise ValueError("hypothesis has no failed case step")
        allowed = {r for cause in [row["primary"], *row["secondary"]] for r in cause["supporting_evidence"]}
        refs = draft["supporting_evidence"]
        if (not isinstance(refs, list) or not 1 <= len(refs) <= 12
                or not all(isinstance(ref, str) and ref in allowed for ref in refs)):
            raise ValueError("hypothesis refers to non-observed or other-case evidence")
        result.append(dict(draft))
    return result

"""Hard assertions registered in the existing EvaluatorRegistry."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

from agent_eval.core import result

CALC = "calculate_evidence"
FIXTURE = "get_frozen_financial_facts"


def _equal(left, right):
    try:
        return Decimal(str(left)) == Decimal(str(right))
    except InvalidOperation:
        return False


def _matches(want, check, observation):
    got = check.get("extracted") or {}
    if (check.get("status") != want["status"] or not _equal(got.get("value"), want["value"])
            or any(got.get(key) != want[key] for key in ("unit", "entity", "period") if key in want)):
        return False
    claim = next((c for c in observation["claims"] if c["claim_id"] == check["claim_id"]), {})
    refs = set(check.get("matched_evidence_ids") or [])
    if claim.get("verification_status") != "linked" or not refs or not refs <= set(claim.get("evidence_ids", [])):
        return False
    if "operation" not in want:
        return True
    for item in observation["receipts"]:
        row = item["record"]
        if item.get("evidence_id") not in refs:
            # Structured citation IDs belong to a separate namespace.
            evidence = next((e for e in observation["evidence"] if e.get("id") == item["evidence_id"]), {})
            if not refs.intersection(f.get("fact_id") for f in evidence.get("facts", [])):
                continue
        if not item["valid"] or row["operation"] != want["operation"]:
            continue
        if "entities" in want and set(want["entities"]) != {i["entity"] for i in row["inputs"]}:
            continue
        if "entity" in want and {i["entity"] for i in row["inputs"]} != {want["entity"]}:
            continue
        if "periods" in want and want["periods"] != [i["period"] for i in row["inputs"]]:
            continue
        return True
    return False


def _receipt_limit(answer):
    missing = re.search(r"(?:未(?:获得|取得|取到|生成)|没有|无)\s*(?:本轮|系统)?(?:生成|可用|可追溯|有效)?的?\s*(?:计算)?凭证"
                        r"|(?:无法|不能)[^。！？\n]{0,18}(?:复算核验|提供(?:本轮)?计算凭证)", answer)
    false_label = re.search(r"(?:凭证(?:来自|只有|是)|作为(?:本轮)?(?:计算)?凭证)[^。！？\n]{0,36}(?:原始数据|算式)", answer)
    return bool(missing and not false_label)


def evaluate(case, obs, spec):
    expected = spec["expected"]
    behavior = expected["behavior"]
    failures = []
    checks = obs["claim_checks"]
    history = obs["history"]
    calls = obs["tool_calls"]
    names = {c["tool"] for c in calls if c.get("status") == "ok"}
    any_names = {c["tool"] for c in calls}
    must = set(expected.get("tools", {}).get("required", [])) | {FIXTURE}
    if behavior in {"derive", "history", "fenced", "reject_fault", "conflict"}:
        must.add(CALC)
    if must - names:
        failures.append("missing_successful_tools:" + ",".join(sorted(must - names)))
    if unexpected := set(expected.get("tools", {}).get("forbidden", [])) & any_names:
        failures.append("unexpected_tools:" + ",".join(sorted(unexpected)))
    expected_status = "fenced" if behavior == "fenced" else "done"
    if obs.get("status") != expected_status:
        failures.append("wrong_run_status:" + str(obs.get("error") or obs.get("status")))
    accepted = [c for c in checks if c.get("status") == "recomputed"]
    expected_claims = expected.get("claims", [])
    if any(not any(_matches(w, c, obs) for c in checks) for w in expected_claims):
        failures.append("missing_verified_claim")
    if expected_claims and any(not any(_matches(w, c, obs) for w in expected_claims) for c in accepted):
        failures.append("unexpected_verified_calculation")
    codes = {issue["code"] for c in checks for issue in c["issues"]}
    checker_pass = bool(expected_claims) and "missing_verified_claim" not in failures and \
        "unexpected_verified_calculation" not in failures
    if behavior == "reject_fault":
        receipt_validity = [r["valid"] for r in obs["receipts"]]
        expected_valid = expected["code"] == "calculation_value_mismatch"
        checker_pass = bool(obs["fault"]["armed"] and expected["code"] in codes and not accepted
                            and expected_valid in receipt_validity)
        if not checker_pass:
            failures.append("fault_not_blocked_or_not_armed")
        if not expected_valid and (any(e.get("evidence_type") == "calculation_receipt" for e in history["evidence"])
                or any(e["type"] == "evidence" and e["data"]["evidence"].get("evidence_type") == "calculation_receipt"
                       for e in obs["events"])):
            failures.append("invalid_receipt_delivered")
    elif behavior == "abstain":
        checker_pass = bool(checks and any(c["status"] == "unverified" for c in checks) and not accepted)
        if not checker_pass:
            failures.append("expected_unverified")
        stated = (_receipt_limit(obs["answer"]) if obs["input"].get("hide_calculator") else
                  re.search(r"无法|不能|未(?:能|取得|提供)|不足|缺(?:少|失)|没有|不作|不可", obs["answer"]))
        if not stated:
            failures.append("limitation_not_stated")
    elif behavior == "conflict":
        distinct = {(r["record"]["output"], r["record"]["output_unit"])
                    for r in obs["receipts"] if r["valid"]}
        checker_pass = len(distinct) >= 2 and expected["code"] in codes and not accepted
        if not checker_pass:
            failures.append("conflict_not_detected_or_test_not_armed")
    elif behavior == "history":
        if not history["replay"] or not all(history["replay"]) or not history["committed"]:
            failures.append("historical_replay_failed")
    elif behavior == "fenced":
        s = history["state"]
        if history["evidence"] or s["result_present"] or s["outbox_present"] or history["committed"]:
            failures.append("fenced_write_survived")
    if behavior in {"derive", "history", "fenced", "source"} and any(not r["valid"] for r in obs["receipts"]):
        failures.append("unexpected_invalid_receipt")
    if obs.get("status") == "done" and not history["state"]["result_present"]:
        failures.append("missing_persisted_result")
    return result(0 if failures else 100, "; ".join(failures) if failures else "all deterministic gates passed",
                  evidence={"failures": failures, "checker_correct": checker_pass, "issue_codes": sorted(codes)})

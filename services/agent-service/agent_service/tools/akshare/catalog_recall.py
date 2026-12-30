"""Experimental full verified-catalog Jev recall, followed by existing fine scoring.

Every verified tool is offered to one bounded Choice question. Catalog category
and explicit statement roles partition options; they do not filter candidates.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
import math
import os
import re
from time import perf_counter

import httpx

from .selector import metadata, _statement_role, _broad_statement_request

NONE = "none"
# Bounded fine stage; the complete catalog still participates in coarse recall.
SHORTLIST_MAX = 12


def enabled(settings, question="", history=()):
    if (os.getenv("INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED", "false").lower() != "true"
            or not settings.investment_tool_selector_model.startswith(("typesafe/", "codiv/openjev"))):
        return False
    mode = os.getenv("INVESTMENT_TOOL_SELECTOR_CATALOG_MODE", "all").lower()
    if mode == "all":
        return True  # opt-in experiment over all requests
    if mode != "research":
        return False
    # Scope the rollout to open-ended research and context-dependent follow-ups.
    # Exact interface requests / explicit data queries retain the established path.
    if re.search(r"\b(?:stock|index)_[A-Za-z0-9_]+\b", question):
        return False
    research = bool(re.search(r"分析|复盘|评估|展望|研判|交叉验证|怎么看|price\s*in", question, re.I))
    if _broad_statement_request(question) or research:
        return True
    return bool(history and len(question) <= 100 and not re.search(r"查询|查找|指定|列出|计算|求出", question))


def fine_timeout(settings):
    # Only the two-stage experiment receives a separate fine-stage budget.
    try:
        return min(12., max(float(settings.investment_tool_selector_timeout),
                            float(os.getenv("INVESTMENT_TOOL_SELECTOR_CATALOG_FINE_TIMEOUT", "8"))))
    except (TypeError, ValueError):
        return settings.investment_tool_selector_timeout


def _payload(model, question, history, verified, active=()):
    by_name = {row["name"]: row for row in metadata()}
    grouped = defaultdict(list)
    for name in sorted(verified):
        if name in active:
            continue
        row = by_name[name]
        role = _statement_role(row)
        category = row["category"] + ("/" + role if role else "")
        grouped[category].append(row)
    questions, index = {}, {}
    for group_no, (category, rows) in enumerate(grouped.items()):
        # Native Choice supports up to 255 options. Split large future groups, not filter.
        for part_no in range(0, len(rows), 254):
            chunk = rows[part_no:part_no + 254]
            key = f"g{group_no}_{part_no}"
            opts = {f"t{i}": row["name"] for i, row in enumerate(chunk)}
            descriptions = {f"t{i}": row["name"] + " | " + "-".join(dict.fromkeys(
                row["description"].split("-")))[:64] for i, row in enumerate(chunk)}
            questions[key] = {
                "type": "choice",
                "instructions": (
                    f"Group {category}: choose the most directly useful interface for ANY distinct current data need. "
                    "Use prior questions only to resolve scope; prefer correct market/entity and requested period or granularity. "
                    "For research, rank direct evidence and alternatives; choose none if this group is not relevant."
                ),
                "criteria": {NONE: "No applicable interface for this question", **descriptions},
            }
            index[key] = (category, opts)
    return {"model": model, "state": {"question": question, "previous_user_questions": history,
            "already_active": list(active)}, "questions": questions}, index


def _shortlist(response, payload, index, question, limit):
    if not isinstance(response, dict) or response.get("model") != payload["model"]:
        raise ValueError("coarse_model_mismatch")
    answers = response.get("answers")
    if not isinstance(answers, dict) or set(answers) != set(index):
        raise ValueError("coarse_answer_keys")
    shortlisted, diagnostics = [], []
    explicit = set(re.findall(r"\b(?:stock|index)_[A-Za-z0-9_]+\b", question))
    for key, (category, names) in index.items():
        a = answers[key]
        if not isinstance(a, dict) or a.get("type") != "choice":
            raise ValueError("coarse_answer_type")
        probs = a.get("probabilities")
        if not isinstance(probs, dict) or set(probs) != {NONE, *names} or a.get("choice") not in probs:
            raise ValueError("coarse_invalid_options")
        if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in probs.values()):
            raise ValueError("coarse_invalid_probability")
        if abs(sum(probs.values()) - 1) > .08:
            raise ValueError("coarse_probability_sum")
        ranked = sorted(((n, probs[k]) for k, n in names.items()), key=lambda x: (-x[1], x[0]))
        top = ranked[0][1]
        accepted = a["choice"] != NONE or (probs[NONE] <= .5 and top >= .18)
        chosen = [(n, score) for n, score in ranked if n in explicit or
                  (accepted and score >= max(.06, top * .12))]
        if accepted and not chosen and top > 0:
            chosen = ranked[:1]
        chosen = chosen[:3]
        diagnostics.append({"group": category, "none_probability": probs[NONE],
                            "candidates": [[n, s] for n, s in chosen]})
        if chosen:
            shortlisted.append((category, chosen, probs[NONE], any(n in explicit for n, _ in chosen)))
    # Explicit names first; broad statement roles are independent required dimensions.
    broad = _broad_statement_request(question)
    shortlisted.sort(key=lambda r: (not r[3], not (broad and r[0].startswith("financial_statement/")),
                                    r[2], -r[1][0][1], r[0]))
    cap = min(SHORTLIST_MAX, max(0, int(limit)))
    ordered = []
    for i in range(3):
        for _, candidates, _, _ in shortlisted:
            if i < len(candidates) and len(ordered) < cap:
                ordered.append(candidates[i])
    names = [n for n, _ in ordered]
    groups = [[n for n, _ in candidates if n in names] for _, candidates, _, _ in shortlisted]
    return names, [g for g in groups if g], dict(ordered), diagnostics


async def recall(ctx, question, verified, limit, active=()):
    """Normal empty is final; only technical failures request legacy recall."""
    settings = ctx.settings
    started = perf_counter()
    info = {"outcome": "technical_failure", "attempts": 0, "input_tokens": None,
            "output_tokens": None, "total_tokens": None, "catalog_count": len(verified),
            "question_count": 0, "duration_ms": 0}
    try:
        configured = min(18., max(.1, float(os.getenv("INVESTMENT_TOOL_SELECTOR_CATALOG_TIMEOUT", "12"))))
        remaining = ctx.budget.remaining()
        timeout = min(configured, max(0, remaining - min(15, remaining * .25)))
        if timeout <= .05:
            info["reason"] = "budget_exhausted"
            return [], [], {}, info
        history = [str(q)[:1000] for q in getattr(ctx, "selector_history", ())[-3:]]
        payload, index = _payload(settings.investment_tool_selector_model, question[:6000],
                                 history, verified, active)
        info["question_count"] = len(index)
        if not index:
            info["outcome"] = "no_candidates"
            return [], [], {}, info
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
                                         headers={"Authorization": "Bearer " + settings.llm_api_key}) as client:
                info["attempts"] += 1
                result = await client.post(settings.llm_base_url.rstrip("/") + "/decisions", json=payload)
                result.raise_for_status()
                response = result.json()
        usage = response.get("usage", {}) if isinstance(response, dict) else {}
        if isinstance(usage, dict):
            for key in ("input_tokens", "output_tokens"):
                v = usage.get(key)
                info[key] = v if type(v) is int and v >= 0 else None
            if info["input_tokens"] is not None and info["output_tokens"] is not None:
                info["total_tokens"] = info["input_tokens"] + info["output_tokens"]
        names, groups, scores, diagnostics = _shortlist(response, payload, index, question, limit)
        info.update(outcome="selected" if names else "no_candidates", groups=diagnostics,
                    candidate_count=len(names))
        return names, groups, scores, info
    except (TimeoutError, httpx.TimeoutException):
        info["reason"] = "timeout"
    except (ValueError, TypeError, KeyError, httpx.HTTPError) as exc:
        info["reason"] = "invalid_or_failed_response"
        info["error_type"] = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            info["http_status"] = exc.response.status_code
    finally:
        info["duration_ms"] = round((perf_counter()-started)*1000, 2)
    return [], [], {}, info


def merge_usage(fine, coarse):
    """Count both actual provider stages, never invent usage if one stage failed."""
    fine["coarse"] = coarse
    fine["attempts"] += coarse["attempts"]
    fine["duration_ms"] = round(fine["duration_ms"] + coarse["duration_ms"], 2)
    fine["question_count"] = fine.get("question_count", 0) + coarse["question_count"]
    fine["batch_count"] = fine.get("batch_count", 0) + int(coarse["attempts"] > 0)
    if coarse["attempts"]:
        fine.setdefault("usage_attempts", []).insert(0, {"stage": "coarse", "batch": 0,
            **{key: coarse.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")}})
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        f = fine.get(key)
        c = coarse.get(key)
        if coarse["attempts"] == 0:
            continue
        if fine["attempts"] == coarse["attempts"]:
            fine[key] = c
        else:
            fine[key] = f+c if type(f) is int and type(c) is int else None

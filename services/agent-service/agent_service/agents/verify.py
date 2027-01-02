from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from packages.citations import (
    CITATION_BLOCK_RE, CITATION_LIKE_RE, CITATION_RE, citation_reference_ids, mask_code,
)

@dataclass
class VerifyResult:
    passed: bool
    issues: list[str] = field(default_factory=list)
    unverified: list[dict[str, str]] = field(default_factory=list)
    cited_evidence_ids: list[str] = field(default_factory=list)
    number_count: int = 0
    mode: str = "raw"
    removed_citations: int = 0
    removed_citation_ids: list[str] = field(default_factory=list)
    normalized_citations: int = 0
    conflicts: int = 0


def strip_citations(text: str) -> str:
    """Remove citation tokens from historical text before it enters the model context."""
    return CITATION_LIKE_RE.sub("", str(text or ""))


def verify_raw_answer(
    answer: str,
    evidences: list[dict[str, Any]],
) -> tuple[str, VerifyResult]:
    """Normalize citation syntax without inferring factual support."""
    evidence_ids = {
        str(item.get("citation_id") or item.get("id"))
        for item in evidences or []
        if item and (item.get("citation_id") or item.get("id"))
    }
    issues: list[str] = []
    unverified: list[dict[str, str]] = []
    cited: list[str] = []
    removed_ids: list[str] = []
    removed_count = 0
    normalized = 0

    pieces: list[str] = []
    last = 0
    for match in CITATION_LIKE_RE.finditer(mask_code(answer)):
        token = match.group(0)
        ids = citation_reference_ids(token)
        if not ids:
            removed_count += 1
            label = "invalid_format"
            removed_ids.append(label)
            unverified.append({"evidence_id": label, "reason": "引用格式无效，已移除"})
            pieces.append(answer[last : match.start()])
            last = match.end()
            continue

        valid: list[str] = []
        for evidence_id in ids:
            if evidence_id in evidence_ids:
                if evidence_id not in valid:
                    valid.append(evidence_id)
                if evidence_id not in cited:
                    cited.append(evidence_id)
            else:
                removed_count += 1
                if evidence_id not in removed_ids:
                    removed_ids.append(evidence_id)
                unverified.append(
                    {"evidence_id": evidence_id, "reason": "引用不在本轮证据中，已移除"}
                )

        canonical = len(ids) == 1 and token == f"[{ids[0]}]"
        pieces.append(answer[last : match.start()])
        if valid:
            replacement = "".join(f"[{evidence_id}]" for evidence_id in valid)
            if not canonical or replacement != token:
                normalized += 1
            pieces.append(replacement)
        last = match.end()
    pieces.append(answer[last:])
    text = "".join(pieces)

    if removed_count:
        issues.append(f"已移除 {removed_count} 条无法核实的引用")
    if evidence_ids and not cited:
        issues.append("answer_has_no_citation: 回答没有任何有效引用")
    issues = list(dict.fromkeys(issues))
    return text, VerifyResult(
        passed=not issues,
        issues=issues,
        unverified=unverified,
        cited_evidence_ids=cited,
        mode="raw",
        removed_citations=removed_count,
        removed_citation_ids=removed_ids,
        normalized_citations=normalized,
    )

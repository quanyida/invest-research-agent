"""Deterministic citation binding. A link is not proof of factual support."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, Literal

from packages.citations import CITATION_LIKE_RE, citation_reference_ids, mask_code

_SENTENCE = re.compile(r"[。！？；!?;]|\.(?=\s|$)")
_CLAUSE = re.compile(r"[,，](?!\d)|(?<!\d)[,，]")
_PREFIX = re.compile(r"^\s*(?:>\s*)?(?:(?:[-*+]|\d+[.)、])\s+)?")
_HEADING = re.compile(r"^\s{0,3}#{1,6}(?:\s|$)")
_RULE = re.compile(r"\s*(?:={2,}|-{2,}|\*{3,}|_{3,})\s*")
_SETEXT = re.compile(r"\s*(?:={3,}|-{3,})\s*")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)+\s*\|?\s*")


@dataclass(frozen=True, slots=True)
class Claim:
    claim_id: str
    text: str
    evidence_ids: list[str]
    verification_status: Literal["linked", "unlinked", "invalid_reference"]
    issues: list[str]


def _spans(text: str) -> Iterator[tuple[int, int]]:
    """Split at sentence boundaries, and at commas anchored by a left citation."""
    refs = list(CITATION_LIKE_RE.finditer(text))
    ends = {m.end() for m in refs if citation_reference_ids(m.group())}
    by_start = {m.start(): m.end() for m in refs}
    separators = CITATION_LIKE_RE.sub(lambda m: "_" * len(m.group()), text)
    start = 0
    for sep in re.finditer(r"[。！？；!?;]|\.(?=\s|$)|[,，](?!\d)|(?<!\d)[,，]", separators):
        a, b = sep.span()
        if a < start:
            continue
        while b < len(text) and text[b].isspace():
            b += 1
        if _SENTENCE.fullmatch(sep.group()):
            # Preserve citations written after sentence punctuation.
            if b in by_start and text[start:a].strip():
                end = by_start[b]
                while (following := end + len(re.match(r"\s*", text[end:]).group())) in by_start:
                    end = by_start[following]
                yield start, end
                start = end
                continue
        else:
            while a > start and text[a - 1].isspace():
                a -= 1
            # Consecutive references separated by commas stay in one claim.
            if a not in ends or b in by_start:
                continue
        yield start, sep.start()
        start = sep.end()
    yield start, len(text)


def bind_claims(answer: str, evidence_ids: set[str]) -> list[Claim]:
    """Bind candidate text in document order without modifying the answer."""
    masked = mask_code(answer)
    lines = answer.split("\n")
    offset = 0
    claims = []
    for index, original in enumerate(lines):
        line = masked[offset:offset + len(original)]
        offset += len(original) + 1
        start = _PREFIX.match(line).end()
        original, line = original[start:], line[start:]
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        table = line.strip().startswith("|") or line.count("|") >= 2
        if (
            not line.strip() or _HEADING.match(line) or _RULE.fullmatch(line)
            or _TABLE_RULE.fullmatch(line) or _TABLE_RULE.fullmatch(next_line)
            or _SETEXT.fullmatch(next_line)
        ):
            continue
        for lo, hi in ([(0, len(line))] if table else _spans(line)):
            part = line[lo:hi]
            raw = original[lo:hi]
            refs = list(CITATION_LIKE_RE.finditer(part))
            ids = list(dict.fromkeys(ref for m in refs for ref in citation_reference_ids(m.group())))
            # Use the same recognized syntax as Guard. Never copy a malformed
            # token into metadata after Guard has removed it from the answer.
            for m in reversed(refs):
                raw = raw[:m.start()] + raw[m.end():]
            plain = CITATION_LIKE_RE.sub("", part).strip()
            if not re.search(r"\w", plain):
                continue
            if plain.rstrip("*_").endswith((":", "：")) or (
                not ids and plain.startswith("**") and plain.endswith("**")
                and not re.search(r"\d", plain)
            ):
                continue
            # A compound with no citation boundary or an entire table row is
            # one candidate; we do not assign its citation to every fragment.
            inline_ref = any(re.search(r"\w", part[m.end():next_ref.start()])
                             for m, next_ref in zip(refs, refs[1:]))
            ambiguity = bool(ids and (table or inline_ref or any(
                re.search(r"\w", plain[:m.start()]) and re.search(r"\w", plain[m.end():])
                for m in _CLAUSE.finditer(plain)
            )))
            issues = ["ambiguous_citation_scope"] if ambiguity else []
            missing = [ref for ref in ids if ref not in evidence_ids]
            issues.extend(f"invalid_reference:{ref}" for ref in missing)
            status = "invalid_reference" if missing else "linked" if ids else "unlinked"
            raw = raw.strip()
            if not table and raw and _SENTENCE.fullmatch(raw[-1]):
                raw = raw[:-1].rstrip()
            claims.append(Claim(f"C{len(claims) + 1:03d}", raw, ids, status, issues))
    return claims


def bind_evaluation_claims(answer, evidences, *, run_id=None, delivered_answer=None, quality_issues=()):
    """Offline binding against the answer before invalid citations are removed."""
    if any(issue.get("code") == "unsupported_search_claim" for issue in quality_issues):
        answer = delivered_answer or ""
    known = {str(e.get("citation_id") or e.get("id")) for e in evidences
             if (e.get("citation_id") or e.get("id"))
             and (run_id is None or e.get("run_id") == str(run_id))}
    return bind_claims(answer, known)

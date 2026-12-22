"""Application adapters. Original case files and collectors remain usable."""

from functools import partial

from .answer.domain import _research_evaluators, answer_components, answer_pack, review_answers
from .answer.reference import benchmark, reference
from .collectors import observation, select
from .core.extensions import DomainPack
from .memory import legacy, probe, writes


def evaluators(reviews):
    """Original value-based registry for Python callers."""
    return _research_evaluators(reviews) | dict(writes=writes, probe=probe)


def _project(row, case_id, item, previous, *, collectors):
    row = dict(row, id=case_id)
    if previous and isinstance(item, dict) and item.get("requires_context"):
        row["previous"] = previous
    return observation(row, item, collectors)


def investment_pack(reviews=None, collectors=None, *, suite=None):
    """Scope project extensions to a business Eval. None preserves mixed legacy runs."""
    if suite not in (None, "answer", "memory"):
        raise ValueError("unknown project eval")
    packs = []
    if suite != "memory":
        packs.append(answer_pack(reviews))
    if suite != "answer":
        from .memory.domain import domain_pack
        packs.append(domain_pack())
    checks, formats = {}, {}
    for pack in packs:
        checks.update(pack.evaluators)
        formats.update(pack.formats)
    return DomainPack(
        "investment", evaluators=checks, formats=formats,
        project=partial(_project, collectors=collectors),
        validate_input=partial(select, plugins=collectors))


def validate_suite(suite, cases, args):
    if suite == "memory" and (getattr(args, "judge", False) or getattr(args, "reviews", None)):
        raise ValueError("--judge and --reviews require Answer Eval")
    if suite not in ("answer", "memory"):
        raise ValueError("unknown project eval")
    for case in cases:
        domain = case.get("domain")
        if ((suite == "answer" and domain == "memory") or
                (suite == "memory" and domain in ("answer", "investment_v2", "tool_usage"))):
            raise ValueError(f"{case['id']} belongs to {domain}, incompatible with --eval {suite}")

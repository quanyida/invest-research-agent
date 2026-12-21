"""Trusted plugins receive execution data, never scoring expectations."""
from dataclasses import dataclass
from typing import Callable

from .reference import citation_ids


@dataclass(frozen=True)
class Collector:
    project: Callable
    live: Callable | None = None


def agent(row):
    # Database rows can also contain identifiers, tool arguments and raw payloads.
    observed = {k: row[k] for k in ("answer", "usage", "wall_ms") if k in row}
    if row.get("answer") is not None:
        observed["citations"] = [f"[{ref}]" for ref in citation_ids(row["answer"])]
    if row.get("error_code"):
        observed["error"] = row["error_code"]
    events = []
    for field, kind, name, extra in (
        ("tool_calls", "tool", "tool", ("query_text", "cached")),
        ("llm_calls", "model", "model", ("purpose", "prompt_tokens", "completion_tokens", "reasoning_tokens")),
    ):
        if row.get(field) is None:
            continue
        keys = (name, "created_at", "status", "latency_ms", *extra)
        observed[field] = [{k: item[k] for k in keys if k in item} for item in row[field]]
        for item in observed[field]:
            events.append(dict(type=kind, name=item.get(name) or item.get("purpose") or kind,
                               at=str(item.get("created_at", "")), status=item.get("status"),
                               ms=item.get("latency_ms")))
    if "tool_calls" in observed:
        observed["events"] = sorted(events, key=lambda e: e["at"])
    return observed


def research(row):
    research = {k: row[k] for k in ("id", "status", "answer", "question", "turn",
                "started_at", "error_code") if k in row}
    if row.get("evidence") is not None:
        research["evidence"] = [{k: e.get(k) for k in ("seq", "tool", "facts", "raw_excerpt",
                                 "source_url", "source_published_at", "period_end")}
                                for e in row["evidence"]]
    if row.get("previous"):
        first = row["previous"]
        research["previous"] = {k: first.get(k) for k in ("question", "status", "turn")}
        if row.get("conversation_id") and row["conversation_id"] == first.get("conversation_id"):
            research["conversation_id"] = research["previous"]["conversation_id"] = "same"
    return {"research": research}


def memory(row):
    memory = {key: row[field] for key, field in (("context", "memory_context"),
              ("writes", "memory_write"), ("ranking", "ranking")) if field in row}
    if "ranking" in row:
        memory["ranking_source"] = "independent_probe"
    if "memory_write" in row:
        memory["write_source"] = row.get("write_source", "event")
    if "trace" in row:
        if "writes" in memory:
            memory["write_event"] = memory.pop("writes")
        memory.update(row["trace"])
        memory["write_source"] = "memory_extract"
    return {"memory": memory}


def tool_usage(row):
    """Project recorded tool decisions for the tool-usage evaluator.

    Only execution facts are exposed; scoring expectations never enter here.
    """
    calls = row.get("tool_calls")
    usage = row.get("usage") or {}
    decisions = {k: row[k] for k in ("answer", "wall_ms") if k in row}
    if calls is not None:
        for key, field in (("tools", "tool"), ("queries", "query_text"), ("statuses", "status")):
            if all(isinstance(c, dict) and field in c for c in calls):
                decisions[key] = [c[field] for c in calls]
        decisions["tool_count"] = len(calls)
    for key, field in (("tool_count", "tool_calls"), ("llm_count", "llm_calls"), ("total_tokens", "total_tokens")):
        if usage.get(field) is not None:
            decisions[key] = int(usage[field])
    if row.get("evidence") is not None:
        decisions["evidence_count"] = len(row["evidence"])
    return {"tool_decisions": decisions}


def trace_memory(row):
    from .capture import monitor
    return monitor(row)


DEFAULTS = {"agent": Collector(agent), "research": Collector(research),
            "memory": Collector(memory, trace_memory),
            "tool_usage": Collector(tool_usage)}


def select(item, plugins=None):
    registry = {**DEFAULTS, **(plugins or {})}
    names = item.get("collectors", list(DEFAULTS)) if isinstance(item, dict) else list(DEFAULTS)
    if (not isinstance(names, list) or not names or
            any(not isinstance(n, str) or n not in registry for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("invalid collectors")
    return [registry[n] for n in names]


def observation(row, item=None, plugins=None):
    if "observation" in row:
        return row["observation"]
    result = {k: row[k] for k in ("status", "answer_quality", "quality_issues", "verification") if k in row}
    for plugin in select(item or {}, plugins):
        fields = plugin.project(row)
        if result.keys() & fields.keys() or {"case", "step", "input"} & fields.keys():
            raise ValueError("collector field conflict")
        result.update(fields)
    return result

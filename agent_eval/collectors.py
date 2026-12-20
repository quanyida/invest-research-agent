"""Trusted plugins receive execution data, never scoring expectations."""
from dataclasses import dataclass
from typing import Callable

from .reference import citation_ids


@dataclass(frozen=True)
class Collector:
    project: Callable
    live: Callable | None = None


def agent(row):
    events = []
    for field, kind, name in (("tool_calls", "tool", "tool"), ("llm_calls", "model", "model")):
        for item in row.get(field, []):
            events.append(dict(type=kind, name=item[name] or item.get("purpose") or kind, at=str(item["created_at"]),
                               status=item["status"], ms=item.get("latency_ms")))
    return dict(answer=row.get("answer"), usage=row.get("usage"),
                wall_ms=row.get("wall_ms"),
                citations=[f"[{ref}]" for ref in citation_ids(row.get("answer") or "")],
                events=sorted(events, key=lambda e: e["at"]) if "tool_calls" in row else None)


def research(row):
    research = {k: row[k] for k in ("id", "status", "answer", "question", "turn",
                "started_at", "error_code") if k in row}
    if "evidence" in row:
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
    calls = row.get("tool_calls") or []
    decisions = {
        "tools": [c.get("tool") for c in calls if isinstance(c, dict)],
        "queries": [c.get("query_text") for c in calls if isinstance(c, dict)],
        "statuses": [c.get("status") for c in calls if isinstance(c, dict)],
        "tool_count": int((row.get("usage") or {}).get("tool_calls", len(calls)) or 0),
        "llm_count": int((row.get("usage") or {}).get("llm_calls", 0) or 0),
        "evidence_count": len(row.get("evidence") or []),
        "answer": row.get("answer"),
        "wall_ms": row.get("wall_ms"),
        "total_tokens": int((row.get("usage") or {}).get("total_tokens", 0) or 0),
    }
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

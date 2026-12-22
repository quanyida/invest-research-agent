"""Trusted plugins receive execution data, never scoring expectations."""
from dataclasses import dataclass
from typing import Callable

from .answer.collectors import agent, research, tool_usage
from .memory.collectors import memory, trace_memory


@dataclass(frozen=True)
class Collector:
    project: Callable
    live: Callable | None = None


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

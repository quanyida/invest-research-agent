"""Privacy-minimal fallback and citation diagnostics for dynamic tools."""
from collections import defaultdict

from agentscope.event import ModelCallEndEvent, ToolCallStartEvent, ToolResultEndEvent


_QUERY = "mcp__investment_data__get_data"


class SelectionDiagnostics:
    def __init__(self, groups):
        self.group_by_tool = {
            tool.name: group.name for group in groups if group.name != "basic" for tool in group.tools
        }
        self._resets = {}
        self.reset_events = []
        self.usage = []

    def observe(self, item, active_groups):
        if isinstance(item, ModelCallEndEvent):
            self.usage.append({
                "input": item.input_tokens, "output": item.output_tokens,
                "status": "available" if item.input_tokens is not None and item.output_tokens is not None else "unavailable",
            })
        elif isinstance(item, ToolCallStartEvent) and item.tool_call_name == "reset_tools":
            self._resets[item.tool_call_id] = list(active_groups)
        elif isinstance(item, ToolResultEndEvent) and item.tool_call_id in self._resets:
            before = self._resets.pop(item.tool_call_id)
            after = list(active_groups)
            self.reset_events.append({
                "tool_call_id": item.tool_call_id, "state": str(getattr(item.state, "value", item.state)),
                "before": before, "after": after,
                "added": [name for name in after if name not in before],
                "removed": [name for name in before if name not in after],
            })

    def summary(self, records, cited_ids):
        siblings = defaultdict(list)
        for rec in records:
            evidence = (rec.evidence or {}).get("id")
            if rec.split_group and evidence:
                siblings[rec.split_group].append(evidence)
        tools = []
        for rec in records:
            if not rec.is_primary:
                continue
            evidence = (rec.evidence or {}).get("id")
            ids = siblings[rec.split_group] if rec.split_group else ([evidence] if evidence else [])
            # Arguments are already in the governed tool audit. Keep only the
            # normalized fingerprint and top-level count here, never values/text.
            tools.append({
                "step": rec.seq, "name": rec.tool, "group": self.group_by_tool.get(rec.tool),
                "is_compatibility_fallback": rec.tool == _QUERY,
                "argument_count": len(rec.args), "arguments_fingerprint": rec.args_hash,
                "duration_ms": rec.latency_ms, "status": rec.status, "cached": rec.cached,
                "error_code": rec.error_code, "evidence_ids": list(dict.fromkeys(ids)),
            })
        return {
            "activation_events": list(self.reset_events),
            "incomplete_activation_events": len(self._resets),
            "tool_calls": tools,
            "provider_token_usage": list(self.usage),
            "valid_distinct_citation_count": len(set(cited_ids)),
        }

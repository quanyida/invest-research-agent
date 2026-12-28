"""Run governance around AgentScope's native MCP execution, without tool wrappers."""
from contextlib import aclosing
import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone

from agentscope.event import ToolResultEndEvent
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk, ToolMiddlewareBase
from jsonschema import Draft202012Validator, ValidationError

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome
from agent_service.tools.validators import timeout_seconds
from packages.source_meta.presentation import structured_presentation

logger = logging.getLogger(__name__)
_SECRET_KEY = re.compile(
    r"api[_-]?key|token|secret|password|passwd|authorization|credential|cookie|private[_-]?key",
    re.IGNORECASE,
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\bbearer +\S+|[?&](?:api[_-]?key|token|secret|password|signature)=[^&\s]+)"
    r"|(?i:https?://[^/\s]+:[^/\s]+@)"
)


def _audit_args(value):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if _SECRET_KEY.search(key) else _audit_args(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_audit_args(item) for item in value]
    return _SECRET_TEXT.sub("[REDACTED]", value) if isinstance(value, str) else value


def _fields(name, policy):
    channel = "web" if policy.get("result_policy") == "aktools" and policy["tool"] == "get_data" else "catalog"
    return dict(channel=channel, source_type="mcp", tool_id=name, source_kind=channel)


def _error_code(policy, suffix):
    return ("AKTOOLS_" if policy.get("result_policy") == "aktools" else "") + suffix


class MCPGovernance(ToolMiddlewareBase):
    def __init__(self, ctx):
        self.ctx = ctx

    def _error(self, name, policy, args, code, started):
        record = self.ctx.collector.add_error(
            name, _audit_args(args), code, code,
            latency_ms=int((time.monotonic() - started) * 1000), **_fields(name, policy),
        )
        return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

    def observe(self, agent, event):
        """Audit arguments blocked by AgentScope before the tool's hook runs."""
        if not isinstance(event, ToolResultEndEvent) or event.metadata.get("mcp_governed"):
            return
        if event.state not in {ToolResultState.ERROR, ToolResultState.DENIED}:
            return
        for msg in reversed(agent.state.context):
            if msg.id != event.reply_id:
                continue
            for call in msg.get_content_blocks("tool_call"):
                if call.id != event.tool_call_id or call.name not in self.ctx.mcp_policies:
                    continue
                policy = self.ctx.mcp_policies[call.name]
                try:
                    args = json.loads(call.input)
                except (TypeError, ValueError):
                    args = {}
                code = "TOOL_NOT_ALLOWED" if event.state == ToolResultState.DENIED else "INVALID_ARGUMENTS"
                self._error(call.name, policy, args if isinstance(args, dict) else {}, code, time.monotonic())
                return
            return

    async def on_tool_call(self, tool, input_kwargs, next_handler):
        name = tool.name
        policy = self.ctx.mcp_policies[name]
        # Toolkit has already repaired the model's JSON arguments; audit
        # and validate what the native tool actually sends to the server.
        args = input_kwargs
        started = time.monotonic()
        limit = int(getattr(self.ctx.settings, "tool_result_limit", 32000))
        try:
            if "read" not in self.ctx.allowed_permissions or name not in self.ctx.allowed_tools:
                raise BudgetExceeded("TOOL_NOT_ALLOWED")
            self.ctx.budget.take_tool()
            Draft202012Validator(tool.input_schema).validate(args)
            result = None
            async with asyncio.timeout(min(self.ctx.budget.remaining(), timeout_seconds(self.ctx, policy["execution"]))):
                async with aclosing(next_handler(**args)) as native:
                    async for item in native:
                        if item.is_last:
                            result = item
            if result is None:
                raise ValueError("Missing native MCP result")
            if result.state in {ToolResultState.DENIED, ToolResultState.INTERRUPTED, ToolResultState.ERROR}:
                code = {
                    ToolResultState.DENIED: "TOOL_NOT_ALLOWED",
                    ToolResultState.INTERRUPTED: "TOOL_INTERRUPTED",
                    ToolResultState.ERROR: _error_code(policy, "UPSTREAM_ERROR"),
                }[result.state]
                chunk = self._error(name, policy, args, code, started)
            else:
                raw = "\n".join(block.text for block in result.content if isinstance(block, TextBlock))
                chunk = self._result(name, policy, args, raw, limit, started)
        except BudgetExceeded as exc:
            chunk = self._error(name, policy, args, str(exc), started)
        except ValidationError:
            chunk = self._error(name, policy, args, "INVALID_ARGUMENTS", started)
        except TimeoutError:
            chunk = self._error(name, policy, args, "TOOL_TIMEOUT", started)
        except Exception as exc:
            logger.warning("MCP %s call failed (%s)", policy["server"], type(exc).__name__)
            chunk = self._error(name, policy, args, _error_code(policy, "MCP_ERROR"), started)
        yield chunk.model_copy(update={"metadata": {"mcp_governed": True}})

    def _result(self, name, policy, args, raw, limit, started):
        if not raw.strip():
            raise ValueError("Empty native MCP payload")
        fields = _fields(name, policy)
        evidence = None
        if fields["channel"] == "web":
            data = json.loads(raw)
            rows = data["rows"]
            if not isinstance(rows, list) or data["name"] != args.get("name"):
                raise ValueError("Unexpected AKTools result")
            evidence = {
                "source_title": "AKTools / " + data["name"], "empty_result": not rows,
                "source_provider": "AKTools", "source_interface": data["name"],
                "source_snapshot_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                # Persist the actual MCP response separately from the bounded model text.
                **({"source_raw_json": raw} if rows else {}),
            }
            try:
                if rows:
                    evidence["presentation"] = structured_presentation(
                        raw, title=data["name"], provider="AKShare", interface=data["name"],
                        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    )
            except Exception:
                # A display failure does not change the tool state, raw payload or citations.
                logger.warning("AKTools evidence presentation unavailable")
        record = self.ctx.collector.add_outcome(
            name, _audit_args(args), ToolOutcome(
                "ok", evidence, None, int((time.monotonic() - started) * 1000), False, "",
                [policy["server"]], raw[:limit] if evidence is not None else None,
            ), **fields,
        )
        text = record.observation if evidence is not None else raw
        state = ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR
        return ToolChunk(content=[TextBlock(text=text[:limit])], state=state)

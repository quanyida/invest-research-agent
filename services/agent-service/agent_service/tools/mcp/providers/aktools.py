"""Use AKTools' own MCP catalog and calls, with local run-budget/evidence accounting."""
import asyncio
import json
import logging
import os
import re
import time
from functools import partial
from urllib.parse import urlsplit

from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk
from jsonschema import Draft202012Validator, ValidationError

from agent_service.tools.mcp.client import discover_http
from agent_service.tools.validators import timeout_seconds
from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome

logger = logging.getLogger(__name__)

# MCP transport credentials are configured separately; defensively redact
# credential-like fields in model-supplied arguments, even on validation errors.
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
        return {
            key: "[REDACTED]" if _SECRET_KEY.search(key) else _audit_args(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_audit_args(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub("[REDACTED]", value)
    return value


async def discover(ctx, spec, exposed):
    url = os.getenv(spec["url_env"], "").strip()
    if not url:
        return []
    endpoint = urlsplit(url)
    if endpoint.path.rstrip("/") != "/mcp":
        raise ValueError("Invalid AKTools MCP endpoint")
    result = []
    for tool in await discover_http(spec, exposed):
        metadata = exposed.get(tool.name)
        if not metadata or not tool.is_read_only:
            continue
        desc = metadata.get("description", tool.description)
        if metadata.get("description_suffix"):
            desc += "\n" + metadata["description_suffix"]
        result.append(FunctionTool(
            partial(_call, ctx, tool, spec["execution"]), name=tool.name, description=desc,
            input_schema=tool.input_schema, is_read_only=True,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="read-only AKTools MCP"),
        ))
    return result


async def _call(ctx, tool, execution, /, **args):
    started = time.monotonic()
    audit_args = _audit_args(args)
    is_data = tool.name == "mcp__aktools__get_data"
    fields = dict(channel="web" if is_data else "catalog", source_type="mcp",
                  tool_id=tool.name, source_kind="web" if is_data else "catalog")
    limit = getattr(ctx.settings, "tool_result_limit", 32000)
    try:
        ctx.budget.take_tool()
        Draft202012Validator(tool.input_schema).validate(args)
        async with asyncio.timeout(min(ctx.budget.remaining(), timeout_seconds(ctx, execution))):
            result = await tool.call(**args)
        if result.state == ToolResultState.ERROR:
            code = "AKTOOLS_UPSTREAM_ERROR"
        else:
            raw = "\n".join(block.text for block in result.content if isinstance(block, TextBlock))
            if not raw.strip():
                raise ValueError("Empty MCP payload")
            evidence = None
            if is_data:
                data = json.loads(raw)
                rows = data["rows"]
                if not isinstance(rows, list) or data["name"] != args.get("name"):
                    raise ValueError("Unexpected AKTools result")
                evidence = {"source_title": "AKTools / " + data["name"], "empty_result": not rows}
            record = ctx.collector.add_outcome(
                tool.name, audit_args, ToolOutcome(
                    "ok", evidence, None, int((time.monotonic() - started) * 1000), False, "",
                    ["aktools"], raw[:limit] if is_data else None,
                ), **fields,
            )
            text = record.observation if is_data else raw
            state = ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR
            return ToolChunk(content=[TextBlock(text=text[:limit])], state=state)
    except BudgetExceeded as exc:
        code = str(exc)
    except ValidationError:
        code = "INVALID_ARGUMENTS"
    except TimeoutError:
        code = "TOOL_TIMEOUT"
    except Exception as exc:
        logger.warning("AKTools MCP call failed (%s)", type(exc).__name__)
        code = "AKTOOLS_MCP_ERROR"
    record = ctx.collector.add_error(tool.name, audit_args, code, code,
                                     latency_ms=int((time.monotonic() - started) * 1000), **fields)
    return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

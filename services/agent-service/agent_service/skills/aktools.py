"""Use AKTools' own MCP catalog and calls, with local run-budget/evidence accounting."""
import asyncio
import json
import logging
import os
import time
from functools import partial
from urllib.parse import urlsplit

from agentscope.mcp import HttpMCPConfig, MCPClient
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk
from jsonschema import Draft202012Validator, ValidationError

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome

logger = logging.getLogger(__name__)
READ_TOOLS = ("search_interfaces", "describe_interface", "get_data")
TOOL_NAMES = frozenset("mcp__aktools__" + name for name in READ_TOOLS)


async def functions(ctx):
    url = os.getenv("AKTOOLS_MCP_URL", "").strip()
    if not url or "read" not in ctx.allowed_permissions:
        return []
    try:
        endpoint = urlsplit(url)
        if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                or endpoint.username or endpoint.query or endpoint.fragment
                or endpoint.path.rstrip("/") != "/mcp"):
            raise ValueError("Invalid AKTools MCP endpoint")
        token = os.getenv("AKTOOLS_MCP_TOKEN", "").strip()
        if token and endpoint.scheme != "https" and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("AKTools bearer token requires TLS outside loopback")
        client = MCPClient(
            name="aktools", is_stateful=False, enable_tools=list(READ_TOOLS),
            mcp_config=HttpMCPConfig(
                url=url, type="http_mcp", timeout=5,
                headers={"Authorization": "Bearer " + token} if token else None,
            ),
        )
        async with asyncio.timeout(min(5, ctx.budget.remaining())):
            tools = await client.list_tools()
    except Exception as exc:
        logger.warning("AKTools MCP unavailable (%s); retaining existing tools", type(exc).__name__)
        return []
    return [
        FunctionTool(
            partial(_call, ctx, tool), name=tool.name, description=tool.description,
            input_schema=tool.input_schema, is_read_only=True,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="read-only AKTools MCP"),
        )
        for tool in tools if tool.name in TOOL_NAMES and tool.is_read_only
    ]


async def _call(ctx, tool, /, **args):
    started = time.monotonic()
    is_data = tool.name == "mcp__aktools__get_data"
    fields = dict(channel="web" if is_data else "catalog", source_type="mcp",
                  tool_id=tool.name, source_kind="web" if is_data else "catalog")
    limit = getattr(ctx.settings, "tool_result_limit", 32000)
    try:
        ctx.budget.take_tool()
        Draft202012Validator(tool.input_schema).validate(args)
        async with asyncio.timeout(min(ctx.budget.remaining(), getattr(ctx.settings, "tool_timeout_seconds", 30))):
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
                tool.name, {}, ToolOutcome(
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
    record = ctx.collector.add_error(tool.name, {}, code, code,
                                     latency_ms=int((time.monotonic() - started) * 1000), **fields)
    return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

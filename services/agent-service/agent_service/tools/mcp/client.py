"""Shared read-only HTTP MCP transport. Credentials are environment references."""
import os
from urllib.parse import urlsplit

from agentscope.mcp import HttpMCPConfig, MCPClient


async def discover_http(spec, exposed):
    url = os.getenv(spec["url_env"], "").strip()
    if not url:
        return []
    endpoint = urlsplit(url)
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
            or endpoint.username or endpoint.query or endpoint.fragment):
        raise ValueError("invalid MCP endpoint")
    token = os.getenv(spec["token_env"], "").strip() if spec["token_env"] else ""
    if token and endpoint.scheme != "https" and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("MCP bearer token requires TLS outside loopback")
    client = MCPClient(
        name=spec["name"], is_stateful=False,
        enable_tools=[tool["name"] for tool in exposed.values()],
        mcp_config=HttpMCPConfig(
            url=url, type="http_mcp", timeout=spec["discovery_timeout_seconds"],
            headers={"Authorization": "Bearer " + token} if token else None,
        ),
    )
    return await client.list_tools()


async def discover(ctx, spec, exposed):
    """Generic opt-in read-only HTTP MCP provider; financial evidence needs its own adapter."""
    from functools import partial

    from agentscope.permission import PermissionBehavior, PermissionDecision
    from agentscope.tool import FunctionTool

    tools = []
    for tool in await discover_http(spec, exposed):
        metadata = exposed.get(tool.name)
        if metadata is None or not tool.is_read_only:
            continue
        desc = metadata.get("description", tool.description)
        if metadata.get("description_suffix"):
            desc += "\n" + metadata["description_suffix"]
        tools.append(FunctionTool(
            partial(_call, ctx, tool, spec["execution"]), name=tool.name, description=desc,
            input_schema=tool.input_schema, is_read_only=True,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="read-only MCP"),
        ))
    return tools


async def _call(ctx, tool, policy, /, **args):
    import asyncio

    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk
    from jsonschema import Draft202012Validator, ValidationError

    from agent_service.agents.budget import BudgetExceeded
    from agent_service.tools.validators import timeout_seconds

    try:
        ctx.budget.take_tool()
        Draft202012Validator(tool.input_schema).validate(args)
        async with asyncio.timeout(min(ctx.budget.remaining(), timeout_seconds(ctx, policy))):
            return await tool.call(**args)
    except BudgetExceeded as exc:
        code = str(exc)
    except ValidationError:
        code = "INVALID_ARGUMENTS"
    except TimeoutError:
        code = "TOOL_TIMEOUT"
    except Exception:
        code = "MCP_UPSTREAM_ERROR"
    return ToolChunk(content=[TextBlock(text=code)], state=ToolResultState.ERROR)

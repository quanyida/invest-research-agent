"""Registry policy around AgentScope's native, stateless HTTP MCP discovery."""
import asyncio
import os
from urllib.parse import urlsplit

from agentscope.mcp import HttpMCPConfig, MCPClient
from agentscope.tool import MCPTool
from jsonschema import Draft202012Validator
from pydantic import PrivateAttr


class RegistryMCPClient(MCPClient):
    """Filter/cache native MCPTool instances once per Run, not MCP sessions."""

    _catalog: tuple[MCPTool, ...] | None = PrivateAttr(default=None)
    _catalog_lock: asyncio.Lock = PrivateAttr(default_factory=asyncio.Lock)
    _exposed: dict = PrivateAttr(default_factory=dict)
    _governance: object = PrivateAttr(default=None)

    async def list_tools(self) -> list[MCPTool]:
        async with self._catalog_lock:
            if self._catalog is not None:
                return list(self._catalog)

            accepted = []
            names = set()
            for tool in await super().list_tools():
                metadata = self._exposed.get(tool.name)
                if not metadata or not tool.is_read_only:
                    continue
                if tool.name in names:
                    raise ValueError("duplicate MCP discovery result")
                Draft202012Validator.check_schema(tool.input_schema)
                tool.description = metadata.get("description", tool.description)
                if metadata.get("description_suffix"):
                    tool.description += "\n" + metadata["description_suffix"]
                if self._governance is not None:
                    # 2.0.12 MCPClient.get_tool does not accept middlewares,
                    # though the native MCPTool runs this middleware list.
                    tool._middlewares.append(self._governance)
                accepted.append(tool)
                names.add(tool.name)
            self._catalog = tuple(accepted)
            return list(self._catalog)


def create_http_client(spec, exposed, *, timeout, governance):
    url = os.getenv(spec["url_env"], "").strip()
    if not url:
        return None
    endpoint = urlsplit(url)
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.query or endpoint.fragment):
        raise ValueError("invalid MCP endpoint")
    if spec.get("result_policy") == "aktools" and endpoint.path.rstrip("/") != "/mcp":
        raise ValueError("invalid AKTools MCP endpoint")
    token = os.getenv(spec["token_env"], "").strip() if spec["token_env"] else ""
    if token and endpoint.scheme != "https" and endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("MCP bearer token requires TLS outside loopback")
    client = RegistryMCPClient(
        name=spec["name"], is_stateful=spec["is_stateful"],
        enable_tools=[tool["name"] for tool in exposed.values()],
        stream_progress=False,
        mcp_config=HttpMCPConfig(
            url=url, type=spec["transport"], timeout=timeout,
            headers={"Authorization": "Bearer " + token} if token else None,
        ),
    )
    client._exposed = exposed
    client._governance = governance
    return client

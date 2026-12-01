"""MCP Server 生命周期、工具发现与调用适配。

Agent 核心只接触 :class:`ToolDefinition` 与 :class:`ToolOutcome`；MCP SDK 的
连接、凭证和原始 ``MCPTool`` 都封装在本模块内。Manager 不把 URL、headers、
token 写进工具定义、Prompt 或日志。
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Iterable

from agentscope.mcp import HttpMCPConfig, MCPClient, StdioMCPConfig
from agentscope.tool import MCPTool, ToolChunk

from agent_service.tools.definitions import (
    ToolDefinition,
    normalize_parameters_schema,
)
from agent_service.tools.ifind_gateway import ToolOutcome

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class MCPServerConfig:
    """单个 MCP Server 的配置；凭证字段不参与任何公开输出。"""

    name: str
    transport: str = "http"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    enabled: bool = True
    enable_tools: tuple[str, ...] = ()
    disable_tools: tuple[str, ...] = ()
    timeout_seconds: float = 30.0
    connect_timeout_seconds: float = 10.0
    is_stateful: bool = True

    @property
    def kind(self) -> str:
        return "stdio" if self.transport.lower() in {"stdio", "stdio_mcp"} else "http"

    def client_config(self) -> StdioMCPConfig | HttpMCPConfig:
        if self.kind == "stdio":
            return StdioMCPConfig(
                command=self.command,
                args=list(self.args),
                env=dict(self.env) or None,
                cwd=self.cwd or None,
            )
        return HttpMCPConfig(
            url=self.url,
            headers=dict(self.headers) or None,
            timeout=self.timeout_seconds,
        )

    def public_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.kind,
            "enabled": self.enabled,
            "enable_tools": list(self.enable_tools),
            "disable_tools": list(self.disable_tools),
            "timeout_seconds": self.timeout_seconds,
            "is_stateful": self.is_stateful,
        }

def parse_server_configs(
    raw: str,
    *,
    default_timeout: float = 30.0,
    connect_timeout: float = 10.0,
) -> list[MCPServerConfig]:
    """解析 ``MCP_SERVERS_JSON``。

    支持三种写法：对象数组、``{"servers": [...]}``、以及 ``{name: {...}}``
    映射。格式错误只记警告并返回已解析的部分，不让 Agent 启动失败。
    """
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        logger.warning("mcp_config_invalid_json; ignored")
        return []
    if isinstance(data, dict) and "servers" in data:
        data = data.get("servers")
    items: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for name, value in data.items():
            if isinstance(value, dict):
                items.append({"name": str(name), **value})
    elif isinstance(data, list):
        items = [item for item in data if isinstance(item, dict)]
    configs: list[MCPServerConfig] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        transport = str(
            item.get("transport") or ("stdio" if item.get("command") else "http")
        ).strip().lower()
        try:
            config = MCPServerConfig(
                name=name,
                transport=transport,
                url=str(item.get("url") or "").strip(),
                headers=_str_dict(item.get("headers")),
                command=str(item.get("command") or "").strip(),
                args=tuple(_str_list(item.get("args"))),
                env=_str_dict(item.get("env")),
                cwd=str(item.get("cwd") or "").strip(),
                enabled=bool(item.get("enabled", True)),
                enable_tools=tuple(_str_list(item.get("enable_tools"))),
                disable_tools=tuple(_str_list(item.get("disable_tools"))),
                timeout_seconds=max(
                    1.0, float(item.get("timeout_seconds") or default_timeout)
                ),
                connect_timeout_seconds=max(
                    1.0,
                    float(item.get("connect_timeout_seconds") or connect_timeout),
                ),
                is_stateful=bool(item.get("is_stateful", True)),
            )
        except (TypeError, ValueError) as exc:
            logger.warning(
                "mcp_config_invalid server=%s type=%s", name, type(exc).__name__
            )
            continue
        if config.kind == "http" and not config.url:
            logger.warning("mcp_config_missing_url server=%s", name)
            continue
        if config.kind == "stdio" and not config.command:
            logger.warning("mcp_config_missing_command server=%s", name)
            continue
        configs.append(config)
    return configs

def definition_from_mcp_tool(
    tool: Any,
    *,
    server: str,
    timeout_seconds: float = 30.0,
    read_only: bool | None = None,
) -> ToolDefinition:
    """把 MCP SDK 工具描述转换为统一 ToolDefinition。"""

    agent_name = str(getattr(tool, "name", "") or "").strip()
    if not agent_name:
        raise ValueError("MCP tool has no name")
    raw_tool = getattr(tool, "_tool", None)
    upstream = str(getattr(raw_tool, "name", "") or agent_name)
    is_read_only = (
        bool(read_only)
        if read_only is not None
        else bool(getattr(tool, "is_read_only", False))
    )
    return ToolDefinition(
        tool_id=f"mcp:{server}:{upstream}",
        name=agent_name,
        description=str(
            getattr(tool, "description", "") or f"MCP tool {upstream} from {server}"
        ),
        parameters_schema=normalize_parameters_schema(
            getattr(tool, "input_schema", None)
        ),
        source_type="mcp",
        source_id=server,
        permission="read" if is_read_only else "write",
        timeout_seconds=timeout_seconds,
        enabled=True,
        version="1.0",
        server=server,
        upstream=upstream,
        provider="mcp",
        source_kind="external",
        source_kind_label="MCP 工具",
        metadata={
            "agent_name": agent_name,
            "server": server,
            "upstream_tool": upstream,
            "read_only": is_read_only,
        },
    )

class MCPManager:
    """按 Server 管理连接、工具索引和调用；可安全重复 start/stop。"""

    def __init__(self, configs: Iterable[MCPServerConfig] | None = None) -> None:
        self._configs: dict[str, MCPServerConfig] = {
            config.name: config for config in (configs or [])
        }
        self._clients: dict[str, MCPClient] = {}
        self._tools: dict[str, tuple[str, Any]] = {}
        self._definitions: dict[str, ToolDefinition] = {}
        self._started = False
        self._lock: asyncio.Lock | None = None

    @classmethod
    def from_settings(cls, settings: Any) -> "MCPManager":
        enabled = bool(getattr(settings, "mcp_enabled", False))
        raw = str(getattr(settings, "mcp_servers_json", "") or "")
        configs = (
            parse_server_configs(
                raw,
                default_timeout=float(
                    getattr(settings, "tool_timeout_seconds", 30.0) or 30.0
                ),
                connect_timeout=float(
                    getattr(settings, "mcp_connect_timeout_seconds", 10.0) or 10.0
                ),
            )
            if enabled
            else []
        )
        return cls(configs)

    @property
    def enabled(self) -> bool:
        return bool(self._configs)

    def configs(self) -> list[MCPServerConfig]:
        return list(self._configs.values())

    def definitions(self) -> list[ToolDefinition]:
        return list(self._definitions.values())

    def is_connected(self, name: str) -> bool:
        return name in self._clients

    def status(self) -> list[dict[str, Any]]:
        configured = {config.name: config for config in self._configs.values()}
        rows: list[dict[str, Any]] = []
        for name, config in configured.items():
            rows.append(
                {
                    **config.public_payload(),
                    "connected": name in self._clients,
                    "tools": sum(
                        1 for server, _ in self._tools.values() if server == name
                    ),
                }
            )
        return rows

    async def start(self, registry: Any = None) -> None:
        if not self.enabled:
            return
        lock = self._get_lock()
        async with lock:
            if self._started:
                self.register_into(registry)
                return
            self._started = True
            for config in self._configs.values():
                if config.enabled:
                    await self.connect(config.name, registry=registry)

    async def stop(self, registry: Any = None) -> None:
        lock = self._get_lock()
        async with lock:
            self._started = False
            for name in list(self._clients):
                await self.disconnect(name, registry=registry)
            if registry is not None:
                for config in self._configs.values():
                    self._safe_unregister(registry, config.name)

    async def connect(self, name: str, registry: Any = None) -> bool:
        config = self._configs.get(name)
        if config is None or not config.enabled:
            return False
        if name in self._clients:
            self.register_into(registry)
            return True
        client: MCPClient | None = None
        try:
            client = MCPClient(
                name=config.name,
                is_stateful=config.is_stateful,
                mcp_config=config.client_config(),
                enable_tools=list(config.enable_tools) or None,
                disable_tools=list(config.disable_tools) or None,
                execution_timeout=config.timeout_seconds,
            )
            await asyncio.wait_for(
                client.connect(), timeout=config.connect_timeout_seconds
            )
            tools = await asyncio.wait_for(
                client.list_tools(), timeout=config.connect_timeout_seconds
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 外部服务失败不能拖垮 Worker
            logger.warning(
                "mcp_connect_failed server=%s type=%s",
                name,
                type(exc).__name__,
            )
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.close()
            return False
        self._clients[name] = client
        for tool in tools:
            self._index_tool(config, tool, registry=registry)
        logger.info(
            "mcp_connected server=%s tools=%s",
            name,
            sum(1 for server, _ in self._tools.values() if server == name),
        )
        return True

    async def disconnect(self, name: str, registry: Any = None) -> bool:
        client = self._clients.pop(name, None)
        for tool_name, (server, _) in list(self._tools.items()):
            if server == name:
                self._tools.pop(tool_name, None)
                self._definitions.pop(tool_name, None)
        self._safe_unregister(registry, name)
        if client is None:
            return False
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "mcp_close_failed server=%s type=%s", name, type(exc).__name__
            )
        return True

    async def refresh(self, name: str, registry: Any = None) -> int:
        """重新发现单个 Server 的工具；连接失败保留旧连接。"""
        config = self._configs.get(name)
        if config is None:
            return 0
        if name not in self._clients:
            return 0 if not await self.connect(name, registry=registry) else len(
                [d for d in self._definitions.values() if d.source_id == name]
            )
        client = self._clients[name]
        try:
            tools = await asyncio.wait_for(
                client.list_tools(), timeout=config.connect_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "mcp_refresh_failed server=%s type=%s", name, type(exc).__name__
            )
            return 0
        self._safe_unregister(registry, name)
        for tool_name, (server, _) in list(self._tools.items()):
            if server == name:
                self._tools.pop(tool_name, None)
                self._definitions.pop(tool_name, None)
        for tool in tools:
            self._index_tool(config, tool, registry=registry)
        return sum(1 for server, _ in self._tools.values() if server == name)

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        """调用已发现的 MCP 工具并转换为统一 ToolOutcome。"""

        entry = self._tools.get(str(name))
        if entry is None:
            raise LookupError(f"unknown mcp tool: {name}")
        server, tool = entry
        invoked = tool.call(**dict(args or {}))
        if inspect.isasyncgen(invoked):
            last: Any = None
            async for item in invoked:
                last = item
            chunk = last
        elif inspect.isawaitable(invoked):
            chunk = await invoked
        else:
            chunk = invoked
        text = _chunk_text(chunk)
        status = "ok"
        error_code: str | None = None
        state = str(getattr(getattr(chunk, "state", None), "value", "") or "")
        if state and state != "success":
            status = "error"
            error_code = state.upper()
        return ToolOutcome(
            status=status,
            evidence={
                "raw_text": text,
                "raw_excerpt": text[:2000],
                "query_text": _args_query(args),
                "server": server,
                "upstream_tool": str(
                    getattr(getattr(tool, "_tool", None), "name", "") or name
                ),
                "facts": [],
            },
            error_code=error_code,
            latency_ms=0,
            cached=False,
            query_text=_args_query(args),
            upstream_calls=[str(name)],
        )

    def register_into(self, registry: Any) -> int:
        if registry is None:
            return 0
        registered = 0
        for definition in self._definitions.values():
            try:
                registry.register(definition)
            except Exception as exc:  # noqa: BLE001 - 名称冲突不能拖垮其余工具
                logger.warning(
                    "mcp_tool_register_skipped tool=%s type=%s",
                    definition.name,
                    type(exc).__name__,
                )
                continue
            registered += 1
        return registered

    def _index_tool(
        self,
        config: MCPServerConfig,
        tool: Any,
        *,
        registry: Any = None,
    ) -> None:
        if not isinstance(tool, MCPTool):
            return
        try:
            definition = definition_from_mcp_tool(
                tool,
                server=config.name,
                timeout_seconds=config.timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "mcp_tool_invalid server=%s type=%s",
                config.name,
                type(exc).__name__,
            )
            return
        self._tools[definition.name] = (config.name, tool)
        self._definitions[definition.name] = definition
        if registry is not None:
            try:
                registry.register(definition)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "mcp_tool_conflict server=%s tool=%s type=%s",
                    config.name,
                    definition.name,
                    type(exc).__name__,
                )

    @staticmethod
    def _safe_unregister(registry: Any, server: str) -> None:
        if registry is None:
            return
        try:
            registry.unregister_source("mcp", server)
        except Exception:  # noqa: BLE001
            logger.debug("mcp_unregister_failed server=%s", server, exc_info=True)

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

def _chunk_text(chunk: Any) -> str:
    if chunk is None:
        return ""
    if isinstance(chunk, str):
        return chunk
    content = getattr(chunk, "content", None)
    if content is None and isinstance(chunk, ToolChunk):
        content = chunk.content
    parts: list[str] = []
    for block in content or []:
        text = getattr(block, "text", None)
        if text is not None:
            parts.append(str(text))
            continue
        data = getattr(block, "data", None)
        if data is not None:
            try:
                parts.append(json.dumps(data, ensure_ascii=False, default=str))
            except (TypeError, ValueError):
                parts.append(str(data))
    return "\n".join(part for part in parts if part)

def _args_query(args: dict[str, Any] | None) -> str:
    if not isinstance(args, dict):
        return ""
    for key in ("query", "q", "keyword", "symbol", "ticker", "code"):
        value = args.get(key)
        if value:
            return str(value)[:300]
    return json.dumps(args, ensure_ascii=False, default=str)[:300]

def _str_dict(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items() if item is not None}

def _str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []

_MANAGER: MCPManager | None = None

def get_mcp_manager(settings: Any = None) -> MCPManager:
    global _MANAGER
    if _MANAGER is None:
        if settings is None:
            from agent_service.core.config import get_settings

            settings = get_settings()
        _MANAGER = MCPManager.from_settings(settings)
    return _MANAGER

def reset_mcp_manager(manager: MCPManager | None = None) -> None:
    """测试与热重载用；生产代码不应调用。"""

    global _MANAGER
    _MANAGER = manager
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

from packages.source_meta.channels import channel_for_server, label_for_server

from agent_service.tools.definitions import (
    ToolDefinition,
    normalize_parameters_schema,
)
from agent_service.tools.outcome import ToolOutcome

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
    read_only_tools: tuple[str, ...] = ()
    write_tools: tuple[str, ...] = ()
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
    channel = channel_for_server(server)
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
        provider=channel.key,
        source_kind=channel.kind,
        source_kind_label=channel.kind_label,
        source_name=label_for_server(server),
        metadata={
            "agent_name": agent_name,
            "server": server,
            "upstream_tool": upstream,
            "read_only": is_read_only,
        },
    )

def _configured_read_only(config: MCPServerConfig, tool: Any) -> bool | None:
    raw = getattr(tool, "_tool", None)
    names = {
        str(getattr(tool, "name", "") or ""),
        str(getattr(raw, "name", "") or ""),
    }
    names.discard("")
    if names.intersection(config.read_only_tools):
        return True
    if names.intersection(config.write_tools):
        return False
    return None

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
        """MCP 配置只由 Nacos 目录下发，进程启动时不内置任何 Server。"""

        del settings
        return cls([])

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

    @staticmethod
    def _fingerprint(config: MCPServerConfig) -> str:
        """连接参数指纹；用于判断 hub 下发的配置是否真的变了。"""

        return json.dumps(
            {
                "transport": config.transport,
                "url": config.url,
                "command": config.command,
                "args": list(config.args),
                "env": dict(config.env),
                "headers": dict(config.headers),
                "enable_tools": list(config.enable_tools),
                "disable_tools": list(config.disable_tools),
                "read_only_tools": list(config.read_only_tools),
                "write_tools": list(config.write_tools),
                "enabled": bool(config.enabled),
                "is_stateful": bool(config.is_stateful),
            },
            sort_keys=True,
            ensure_ascii=False,
        )

    async def apply_configs(
        self, configs: Iterable[MCPServerConfig], registry: Any = None
    ) -> dict[str, int]:
        """按最新配置增量生效：新增连接、变更重连、移除断开。

        允许多次调用；配置未变的 Server 不会被打断。
        """

        wanted = {config.name: config for config in configs}
        stats = {"added": 0, "updated": 0, "removed": 0, "failed": 0}

        for name in list(self._configs):
            if name in wanted:
                continue
            await self.disconnect(name, registry=registry)
            self._configs.pop(name, None)
            stats["removed"] += 1

        for name, config in wanted.items():
            current = self._configs.get(name)
            if current is not None and self._fingerprint(current) == self._fingerprint(
                config
            ):
                if config.enabled and name not in self._clients:
                    if await self.connect(name, registry=registry):
                        self.register_into(registry)
                    else:
                        stats["failed"] += 1
                continue
            if current is not None:
                await self.disconnect(name, registry=registry)
                stats["updated"] += 1
            else:
                stats["added"] += 1
            self._configs[name] = config
            if config.enabled and not await self.connect(name, registry=registry):
                stats["failed"] += 1

        return stats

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
        state = str(getattr(getattr(chunk, "state", None), "value", "") or "").lower()
        # AgentScope ? MCP ????????????? chunk ??? RUNNING?
        # ?? ERROR / INTERRUPTED / DENIED ????????
        if state in {"error", "interrupted", "denied"}:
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
                read_only=_configured_read_only(config, tool),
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
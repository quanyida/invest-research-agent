from __future__ import annotations

from dataclasses import dataclass

@dataclass(frozen=True)
class ChannelSpec:
    """Product-facing source channel.

    channel 只负责展示与统计口径，不包含任何工具定义或数据源映射。
    """

    key: str
    label: str
    kind: str
    kind_label: str

CHANNELS: dict[str, ChannelSpec] = {
    "mcp": ChannelSpec(
        key="mcp",
        label="MCP",
        kind="external",
        kind_label="MCP 工具",
    ),
    "ifind": ChannelSpec(
        key="ifind",
        label="iFinD",
        kind="structured",
        kind_label="结构化数据",
    ),
    "tushare": ChannelSpec(
        key="tushare",
        label="Tushare",
        kind="structured",
        kind_label="结构化数据",
    ),
    "web": ChannelSpec(
        key="web",
        label="网页",
        kind="search",
        kind_label="网页搜索结果",
    ),
    "calculation": ChannelSpec("calculation", "计算凭证", "derived", "非原始数据"),
    "unknown": ChannelSpec(
        key="unknown",
        label="未知来源",
        kind="unknown",
        kind_label="未知来源",
    ),
}

UNKNOWN_CHANNEL = CHANNELS["unknown"]

def channel_for_provider(provider: str | None) -> ChannelSpec:
    """Resolve a tool provider to its display channel."""
    return CHANNELS.get(str(provider or ""), UNKNOWN_CHANNEL)

def resolve_channel(key: str | None) -> ChannelSpec:
    """Resolve a stored/request channel key, falling back to unknown."""
    return CHANNELS.get(str(key or ""), UNKNOWN_CHANNEL)

# MCP server 名→ provider。只按 server 名前缀归类，
# 不按工具名猜数据域；认不出的 server 保持 mcp/“MCP 工具”，宁可显示得粗也不编造。
SERVER_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("ifind", "ifind"),
    ("tushare", "tushare"),
    ("web-search", "web"),
)

# server 级展示名。没有登记的 server 退回渠道名，不猜细分业务。
SERVER_LABELS: dict[str, str] = {
    "ifind-stock": "iFinD 股票",
    "ifind-global-stock": "iFinD 境外股",
    "ifind-news": "iFinD 资讯",
    "ifind-law": "iFinD 法规",
    "ifind-index": "iFinD 指数",
    "ifind-future": "iFinD 期货",
    "ifind-fund": "iFinD 基金",
    "ifind-bond": "iFinD 债券",
    "ifind-edb": "iFinD 宏观",
    "ifind-enterprise": "iFinD 企业",
    "web-search": "网页搜索",
}

def provider_for_server(server: str | None) -> str:
    name = str(server or "").strip().lower()
    if not name:
        return ""
    for prefix, provider in SERVER_PROVIDERS:
        if name == prefix or name.startswith(prefix + "-"):
            return provider
    return ""

def channel_for_server(server: str | None) -> ChannelSpec:
    provider = provider_for_server(server)
    return CHANNELS[provider] if provider else CHANNELS["mcp"]

def label_for_server(server: str | None) -> str:
    """server 的展示名；认不出的 server 返回空串，由调用方退回渠道名。"""
    name = str(server or "").strip().lower()
    if not provider_for_server(name):
        return ""
    return SERVER_LABELS.get(name) or CHANNELS[provider_for_server(name)].label
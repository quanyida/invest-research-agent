from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from packages.source_meta.channels import channel_for_server, label_for_server, resolve_channel

@dataclass(frozen=True)
class SourceDomainSpec:
    """Display-only source domain.

    Agent 不再根据工具名推断数据域。工具应在 evidence 中写入
    ``source_kind`` / ``source_kind_label``，这里只提供缺省展示名。
    """

    key: str
    label: str

SOURCE_DOMAINS: dict[str, SourceDomainSpec] = {
    "structured": SourceDomainSpec("structured", "结构化数据"),
    "search": SourceDomainSpec("search", "网页搜索"),
    "external": SourceDomainSpec("external", "MCP 工具"),
    "other": SourceDomainSpec("other", "数据"),
}

# 只维护“网站主体 -> 展示名”。匹配时会忽略任意左侧子域。
WEBSITE_NAMES: dict[str, str] = {
    "sina.com.cn": "新浪财经",
    "eastmoney.com": "东方财富",
    "stcn.com": "证券时报",
    "cls.cn": "财联社",
    "nbd.com.cn": "每日经济新闻",
    "hexun.com": "和讯网",
    "sohu.com": "搜狐",
    "baijiahao.baidu.com": "百家号",
    "toutiao.com": "今日头条",
    "eeo.com.cn": "经济观察网",
    "stdaily.com": "中国科技网",
    "baike.baidu.com": "百度百科",
    "163.com": "网易财经",
    "qq.com": "腾讯财经",
    "yicai.com": "第一财经",
    "jiemian.com": "界面新闻",
    "thepaper.cn": "澎湃新闻",
    "21jingji.com": "21世纪经济报道",
    "cs.com.cn": "中国证券报",
    "cnstock.com": "上海证券报",
    "sina.cn": "新浪财经",
    "xueqiu.com": "雪球",
    "jrj.com.cn": "金融界",
    "ifeng.com": "凤凰网",
    "wallstreetcn.com": "华尔街见闻",
    "36kr.com": "36氪",
    "10jqka.com.cn": "同花顺",
    "tmtpost.com": "钛媒体",
    "zhihu.com": "知乎",
    "ithome.com": "IT之家",
    "news.google.com": "Google 新闻",
    "reuters.com": "路透社",
    "bloomberg.com": "彭博",
    "coindesk.com": "CoinDesk",
}

_WEBSITE_SUFFIXES = sorted(WEBSITE_NAMES.items(), key=lambda item: len(item[0]), reverse=True)

# 聚合器域名：链接只是跳转页，真实媒体在 publisher 字段里。
_AGGREGATOR_HOSTS = {
    "news.google.com",
    "google.com",
    "news.googleusercontent.com",
    "news.yahoo.com",
}

_COMMON_SUBDOMAINS = {
    "www",
    "www2",
    "m",
    "mobile",
    "wap",
    "3g",
    "finance",
    "money",
    "stock",
    "stocks",
    "news",
    "data",
    "quote",
    "quotes",
    "auto",
    "tech",
    "blog",
    "mp",
    "forex",
    "futures",
    "caifu",
}

def _host(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if "." not in text or " " in text:
        return ""
    if "://" not in text:
        text = "//" + text
    try:
        host = urlparse(text).netloc
    except Exception:
        return ""
    return host.split("@")[-1].split(":")[0].strip(".")

def _strip_common_subdomains(host: str) -> str:
    parts = host.lower().split(".")
    while len(parts) > 2 and parts[0] in _COMMON_SUBDOMAINS:
        parts.pop(0)
    return ".".join(parts)

# 公共后缀按标签数从多到少匹配，保证 com.cn 优先于 cn、co.uk 优先于 uk。
_PUBLIC_SUFFIXES = tuple(
    sorted(
        {
            "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
            "com.hk", "com.tw", "com.mo", "com.sg", "com.au", "com.br",
            "com.mx", "com.tr", "co.uk", "org.uk", "ac.uk", "co.jp",
            "co.kr", "co.in", "co.nz", "co.za", "com", "cn", "net",
            "org", "co", "io", "ai", "me", "tv", "info", "biz", "dev",
            "app", "xyz", "top", "site", "online",
        },
        key=lambda item: (item.count("."), len(item)),
        reverse=True,
    )
)

def _readable_site_name(host: str) -> str:
    """把未登记域名转成确定性可读名称，不猜、不调用模型。"""
    parts = [part for part in _strip_common_subdomains(host).split(".") if part]
    if len(parts) < 2 or all(part.isdigit() for part in parts):
        return ""
    for suffix in _PUBLIC_SUFFIXES:
        suffix_parts = suffix.split(".")
        if parts[-len(suffix_parts):] == suffix_parts:
            parts = parts[: -len(suffix_parts)]
            break
    else:
        parts = parts[:-1]
    if not parts:
        return ""
    label = parts[-1].strip()
    if not label or label.startswith("xn--"):
        return ""
    label = label.replace("-", " ").strip()
    if not label:
        return ""
    return label[:1].upper() + label[1:]

def resolve_website(url: Any = None, publisher: Any = None) -> tuple[str, str]:
    """Return (site_key, display_name) without guessing or calling a model."""
    host = _host(url) or _host(publisher)
    if host:
        for domain, name in _WEBSITE_SUFFIXES:
            if host == domain or host.endswith("." + domain):
                return domain, name
        fallback = _strip_common_subdomains(host)
        return fallback, _readable_site_name(host) or "网页"
    text = str(publisher or "").strip()
    if text:
        return text.lower(), text
    return "", "网页"

def apply_source_naming(evidence: dict[str, Any]) -> dict[str, Any]:
    """Derive display fields from metadata already present on evidence.

    Agent 写入的 ``channel`` / ``source_kind`` / ``source_id`` 是唯一事实来源；
    这里不读取任何静态工具表，也不按工具名反推数据域。
    """
    payload = dict(evidence or {})
    # 历史 evidence 里所有 MCP 工具都写成 channel=mcp；有 server 时按 server 纠正，
    # 让旧消息的胶囊也能显示 iFinD / 网页搜索，而不是统一的“MCP 工具”。
    server = str(payload.get("server") or "").strip()
    stored_channel = str(payload.get("channel") or "").strip().lower()
    if server and stored_channel in {"", "mcp"}:
        payload["channel"] = channel_for_server(server).key
    channel = resolve_channel(str(payload.get("channel") or ""))
    tool = str(payload.get("tool") or payload.get("source_tool") or "")
    payload["channel"] = channel.key
    payload["channel_label"] = channel.label
    payload["channel_kind"] = channel.kind
    payload["channel_kind_label"] = channel.kind_label

    source_name = str(payload.get("source_name") or "").strip()
    if not source_name and server:
        source_name = label_for_server(server)
    source_key = str(payload.get("source_key") or "").strip()

    if channel.key == "web":
        publisher = str(payload.get("source_publisher") or "").strip()
        site_key, site_name = resolve_website(
            payload.get("source_url"), publisher
        )
        # Google News 之类聚合器的链接只指向自己的跳转页，真实媒体在 publisher 里；
        # 这种情况按 publisher 命名，避免十条结果全叫“Google 新闻”。
        host = _host(str(payload.get("source_url") or ""))
        if publisher and host in _AGGREGATOR_HOSTS and not _host(publisher):
            site_key, site_name = publisher.lower(), publisher
        payload["source_site"] = site_key or None
        payload["source_key"] = source_key or (f"web:{site_key}" if site_key else "")
        # 网页搜索按站点区分（Google 新闻 / 雪球 / 某官网），而不是所有结果都叫“网页搜索”；
        # 识别不出站点时才退回 MCP server 的通用名。
        payload["source_name"] = site_name or source_name or channel.label
        return payload

    source_kind = str(payload.get("source_kind") or channel.kind or "unknown")
    source_kind_label = str(
        payload.get("source_kind_label") or payload.get("channel_kind_label") or channel.label
    )
    payload["source_kind"] = source_kind
    payload["source_kind_label"] = source_kind_label
    identity = (
        str(payload.get("source_id") or "").strip()
        or str(payload.get("server") or "").strip()
        or source_kind
        or tool
        or str(payload.get("citation_id") or payload.get("id") or "unknown")
    )
    payload["source_key"] = source_key or f"{channel.key}:{identity}"
    payload["source_name"] = source_name or source_kind_label or channel.label
    return payload
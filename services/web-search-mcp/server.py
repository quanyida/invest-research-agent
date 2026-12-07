"""通用网页搜索 MCP Server。

后端选择（WEB_SEARCH_PROVIDER=auto 时）：
1. TAVILY_API_KEY 已配置 -> Tavily Search API
2. BOCHA_API_KEY 已配置  -> 博查 Web Search API
3. 都没有               -> Google News RSS 兜底（仅新闻，无需 Key）

Key 只从环境变量读取，不写盘、不打印。
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree import ElementTree

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

TAVILY_URL = "https://api.tavily.com/search"
BOCHA_URL = "https://api.bochaai.com/v1/web-search"
GOOGLE_NEWS_URL = "https://news.google.com/rss/search"

FRESHNESS_DAYS: dict[str, int | None] = {
    "oneDay": 1,
    "oneWeek": 7,
    "oneMonth": 30,
    "oneYear": 365,
    "noLimit": None,
}

GOOGLE_NEWS_WHEN: dict[str, str] = {
    "oneDay": "1d",
    "oneWeek": "7d",
    "oneMonth": "30d",
    "oneYear": "1y",
}

mcp = MCPServer(
    name="web-search",
    version="1.0.0",
    instructions="通用网页与新闻搜索，返回标题、链接、摘要与发布时间。",
)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _timeout() -> float:
    try:
        return max(3.0, float(_env("WEB_SEARCH_TIMEOUT_SECONDS", "15")))
    except ValueError:
        return 15.0


def _clean(value: Any, limit: int = 500) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _iso_time(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, OverflowError):
        return value


def _normalize(
    *,
    title: Any,
    url: Any,
    snippet: Any,
    published_at: Any = "",
    source: Any = "",
) -> dict[str, str]:
    return {
        "title": _clean(title, 200),
        "url": str(url or "").strip(),
        "snippet": _clean(snippet, 500),
        "published_at": _clean(published_at, 64),
        "source": _clean(source, 80),
    }


def _raise_for_status(response: httpx.Response, provider: str) -> None:
    if response.status_code < 400:
        return
    detail = _clean(response.text, 200)
    raise RuntimeError(f"{provider} HTTP {response.status_code}: {detail}")


async def _search_tavily(query: str, count: int, freshness: str) -> list[dict[str, str]]:
    key = _env("TAVILY_API_KEY")
    if not key:
        raise RuntimeError("TAVILY_API_KEY 未配置")

    payload: dict[str, Any] = {
        "query": query,
        "max_results": count,
        "search_depth": "basic",
        "include_answer": False,
        "include_raw_content": False,
    }
    days = FRESHNESS_DAYS.get(freshness)
    if days:
        payload["days"] = days

    async with httpx.AsyncClient(timeout=_timeout(), follow_redirects=True) as client:
        response = await client.post(
            TAVILY_URL,
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
        )
    _raise_for_status(response, "Tavily")

    results: list[dict[str, str]] = []
    for item in (response.json().get("results") or [])[:count]:
        results.append(
            _normalize(
                title=item.get("title"),
                url=item.get("url"),
                snippet=item.get("content"),
                published_at=item.get("published_date"),
            )
        )
    return results


async def _search_bocha(query: str, count: int, freshness: str) -> list[dict[str, str]]:
    key = _env("BOCHA_API_KEY")
    if not key:
        raise RuntimeError("BOCHA_API_KEY 未配置")

    payload = {
        "query": query,
        "currency": "CNY",
        "freshness": freshness if freshness in FRESHNESS_DAYS else "oneMonth",
        "summary": True,
        "count": count,
    }
    async with httpx.AsyncClient(timeout=_timeout(), follow_redirects=True) as client:
        response = await client.post(
            BOCHA_URL,
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
        )
    _raise_for_status(response, "Bocha")

    body = response.json()
    if body.get("code") not in (None, 200):
        raise RuntimeError(f"Bocha error {body.get('code')}: {_clean(body.get('msg'), 200)}")

    web_pages = ((body.get("data") or {}).get("webPages") or {}).get("value") or []
    results: list[dict[str, str]] = []
    for item in web_pages[:count]:
        results.append(
            _normalize(
                title=item.get("name"),
                url=item.get("url"),
                snippet=item.get("summary") or item.get("snippet"),
                published_at=item.get("datePublished"),
                source=item.get("siteName"),
            )
        )
    return results


async def _search_google_news(
    query: str, count: int, freshness: str = "oneMonth"
) -> list[dict[str, str]]:
    window = GOOGLE_NEWS_WHEN.get(freshness, "")
    search_query = f"{query} when:{window}".strip() if window else query
    params = {"q": search_query, "hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"}
    async with httpx.AsyncClient(timeout=_timeout(), follow_redirects=True) as client:
        response = await client.get(GOOGLE_NEWS_URL, params=params)
    _raise_for_status(response, "Google News")

    try:
        root = ElementTree.fromstring(response.content)
    except ElementTree.ParseError as exc:
        raise RuntimeError(f"Google News RSS 解析失败: {exc}") from exc

    results: list[dict[str, str]] = []
    for item in root.findall(".//item")[:count]:
        source_el = item.find("source")
        source = _clean(source_el.text if source_el is not None else "", 80)
        title = _clean(item.findtext("title"), 200)
        suffix = f" - {source}" if source else ""
        if suffix and title.endswith(suffix):
            title = title[: -len(suffix)].strip()
        results.append(
            _normalize(
                title=title,
                url=item.findtext("link"),
                snippet=item.findtext("description"),
                published_at=_iso_time(item.findtext("pubDate") or ""),
                source=source,
            )
        )
    return results


@mcp.tool(
    description=(
        "搜索公开网页与新闻，适合获取 iFinD 之外的公开信息：政策、行业动态、"
        "公司新闻、媒体观点。返回标题、链接、摘要与发布时间。"
    ),
    annotations=ToolAnnotations(readOnlyHint=True),
)
async def web_search(query: str, count: int = 6, freshness: str = "oneMonth") -> str:
    """搜索公开网页与新闻。

    Args:
        query: 检索词，2-200 字。
        count: 返回条数，1-10，默认 6。
        freshness: 时间范围，oneDay/oneWeek/oneMonth/oneYear/noLimit，默认 oneMonth。
    """
    text = (query or "").strip()
    if len(text) < 2:
        raise ValueError("query 至少需要 2 个字符")
    text = text[:200]

    try:
        size = max(1, min(int(count), 10))
    except (TypeError, ValueError):
        size = 6

    window = freshness if freshness in FRESHNESS_DAYS else "oneMonth"
    provider = _env("WEB_SEARCH_PROVIDER", "auto").lower()

    if provider == "auto":
        if _env("TAVILY_API_KEY"):
            provider = "tavily"
        elif _env("BOCHA_API_KEY"):
            provider = "bocha"
        else:
            provider = "google_news"

    if provider == "tavily":
        results = await _search_tavily(text, size, window)
    elif provider == "bocha":
        results = await _search_bocha(text, size, window)
    elif provider in {"google_news", "google-news", "bing_news", "bing-news"}:
        results = await _search_google_news(text, size, window)
        provider = "google_news"
    else:
        raise ValueError(f"不支持的 WEB_SEARCH_PROVIDER: {provider}")

    return json.dumps(
        {"provider": provider, "query": text, "count": len(results), "results": results},
        ensure_ascii=False,
    )


def main() -> None:
    host = _env("WEB_SEARCH_MCP_HOST", "127.0.0.1")
    try:
        port = int(_env("WEB_SEARCH_MCP_PORT", "8770"))
    except ValueError:
        port = 8770
    asyncio.run(
        mcp.run_streamable_http_async(
            host=host,
            port=port,
            streamable_http_path="/mcp",
            stateless_http=True,
        )
    )


if __name__ == "__main__":
    main()
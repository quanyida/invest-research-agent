"""公开网页与新闻搜索脚本（Skill + Script 模式的底层实现）。

独立于 MCP Server：这里只依赖 httpx 和标准库，由 Skill 目录里的 manifest 声明为
白名单函数，经 Agent 侧受控执行器包装为工具。数据源选择顺序与历史 MCP Server 一致：

1. TAVILY_API_KEY -> Tavily Search API
2. BOCHA_API_KEY  -> 博查 Web Search API
3. 都没有          -> Google News RSS 兜底（仅新闻，无需 Key）

另保留国家统计局年度统计公报的专项抓取。Key 只从环境变量读取，不写盘、不打印。

返回结构化 dict：``results`` 供模型/前端读字段，``raw_text`` 是同一载荷的 JSON 文本，
供 Agent 证据链（collector.add_outcome）落库与引用——这与原 MCP 工具返回的字符串完全同构。
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree import ElementTree

import httpx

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

NBS_INDEX = "https://www.stats.gov.cn/sj/tjgb/ndtjgb/"
_bulletins: dict[str, tuple[float, tuple[str, str, str, list[str]]]] = {}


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


async def _fetch(
    method: str,
    url: str,
    *,
    provider: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    follow_redirects: bool = True,
) -> httpx.Response:
    """发一次搜索请求；环境代理不可用时自动直连重试。

    有些部署注入的 HTTP(S)_PROXY 无法访问公网搜索服务（502/连接超时）。
    首次按默认行为（继承环境）请求，遇到连接级失败时用 ``trust_env=False``
    直连重试一次。这样既保留需要代理的内网环境，也兼容代理失效的环境。
    """
    last_exc: Exception | None = None
    for trust_env in (True, False):
        try:
            async with httpx.AsyncClient(
                timeout=_timeout(), follow_redirects=follow_redirects, trust_env=trust_env
            ) as client:
                response = await client.request(
                    method, url, params=params, headers=headers, json=json_body
                )
            # 代理网关 502/503/504 视为通道故障，切换直连重试
            if trust_env and response.status_code in {502, 503, 504}:
                last_exc = RuntimeError(f"{provider} HTTP {response.status_code} via proxy")
                continue
            _raise_for_status(response, provider)
            return response
        except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_exc = exc
            if not trust_env:
                break
    raise last_exc if last_exc else RuntimeError(f"{provider} request failed")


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

    response = await _fetch(
        "POST",
        TAVILY_URL,
        provider="Tavily",
        headers={"Authorization": f"Bearer {key}"},
        json_body=payload,
    )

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
    response = await _fetch(
        "POST",
        BOCHA_URL,
        provider="Bocha",
        headers={"Authorization": f"Bearer {key}"},
        json_body=payload,
    )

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
    response = await _fetch("GET", GOOGLE_NEWS_URL, provider="Google News", params=params)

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


def _national_year(query: str) -> str:
    if not re.search(r"国家统计局|全国|中国|中华人民共和国|国民经济和社会发展统计公报|site:stats\.gov\.cn", query) or "公报" not in query:
        return ""
    if re.search(r"省|自治区|直辖市|普查|专项|监测", query):
        return ""
    years = set(re.findall(r"(?:19|20)\d{2}(?!\d|年\d{1,2}月|[-/]\d)", query))
    return years.pop() if len(years) == 1 else ""


def _paragraphs(page: str) -> list[str]:
    content = page.partition('class="txt-content">')[2].split('class="mobile-content')[0]
    content = re.sub(r"<(style|script)\b[^>]*>.*?</\1>", "", content, flags=re.I | re.S)
    paragraphs: list[str] = []
    caption = header = ""
    for match in re.finditer(r"<(p|tr)\b[^>]*>.*?</\1>", content, re.I | re.S):
        text = html.unescape(re.sub(r"<[^>]+>", "", match[0]))
        text = " ".join(text.split())
        if not text:
            continue
        if match[1].lower() == "tr":
            if not header:
                header = text
            else:
                paragraphs.append(f"{caption} | {header} | {text}")
        elif re.match(r"表\s*\d+", text):
            caption, header = text, ""
        else:
            header = ""
            paragraphs.append(text)
    return paragraphs


async def _bulletin(year: str):
    cached = _bulletins.get(year)
    if cached and time.monotonic() - cached[0] < 3600:
        return cached[1]
    index = await _fetch("GET", NBS_INDEX, provider="国家统计局", follow_redirects=False)
    entry = re.search(
        rf'<a href="(/sj/[a-z0-9/]+/t\d+_\d+\.html)">\s*{year}年\s*</a>\s*<span>\s*(\d{{4}}-\d\d-\d\d)',
        index.text,
    )
    if not entry:
        return None
    url = "https://www.stats.gov.cn" + entry[1]
    response = await _fetch("GET", url, provider="国家统计局", follow_redirects=False)
    title = re.search(r'<meta name="ArticleTitle" content="([^"]+)"', response.text)
    published = re.search(r'<meta name="PubDate" content="(\d{4}/\d\d/\d\d)', response.text)
    if not title or not published or published[1].replace("/", "-") != entry[2]:
        return None
    if f"中华人民共和国{year}年国民经济和社会发展统计公报" != title[1].strip():
        return None
    result = (url, title[1], entry[2], _paragraphs(response.text))
    _bulletins[year] = (time.monotonic(), result)
    return result


async def _search_bulletin(query: str, year: str, count: int) -> list[dict[str, str]]:
    bulletin = await _bulletin(year)
    if not bulletin:
        return []
    url, title, published, paragraphs = bulletin
    requested = re.search(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})", query)
    if requested and date(*map(int, requested.groups())).isoformat() != published:
        return []
    words = re.sub(r"中华人民共和国|国家统计局|国民经济和社会发展|统计公报|中国|发布(?:日期)?|全国|全文|原文|site:\S+|\d{4}年?(?:\d+月\d+日)?", " ", query)
    for short, full in (("GDP", "国内生产总值"), ("股转系统", "中小企业股份转让系统"),
                        ("化纤", "化学纤维"), ("彩电", "彩色电视机"), ("房间空调", "房间空气调节器")):
        words = words.replace(short, full)
    terms = {words[i:i+n] for n in (2, 3, 4) for i in range(len(words)-n+1) if " " not in words[i:i+n]}
    table = re.search(r"表\s*(\d+)", words)

    def score(text):
        target = text.rsplit(" | ", 1)[-1] if table else text
        name = target.split()[0]
        exact = 30 if table and name in words else 0
        return exact + sum(len(term) for term in terms if term in target) + (0 if text.startswith("[") else 1)

    if table:
        paragraphs = [p for p in paragraphs if re.match(rf"表\s*{table[1]}(?!\d)", p)]
    if not terms:
        selected = [p for p in paragraphs if len(p) > 40][:count]
    else:
        selected = sorted(paragraphs, key=score, reverse=True)[:count]
    return [_normalize(title=title, url=url, published_at=published, source="国家统计局", snippet=p)
            for p in selected if not terms or score(p) > 1 or table]


async def web_search(query: str, count: int = 6, freshness: str = "oneMonth") -> dict[str, Any]:
    """搜索公开网页与新闻。

    Args:
        query: 检索词，2-200 字。
        count: 返回条数，1-10，默认 6。
        freshness: 时间范围，oneDay/oneWeek/oneMonth/oneYear/noLimit，默认 oneMonth。

    Returns:
        结构化 dict：provider/query/count/results 为字段，raw_text 为同载荷 JSON 文本，
        供证据链落库。与历史 MCP 工具返回内容同构。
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
    year = _national_year(text)
    if year:
        try:
            results = await _search_bulletin(text, year, size)
        except (httpx.HTTPError, ValueError):
            results = []
        if results:
            payload = {"provider": "stats.gov.cn", "query": text, "count": len(results), "results": results}
            payload["raw_text"] = json.dumps(payload, ensure_ascii=False)
            return payload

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

    payload = {"provider": provider, "query": text, "count": len(results), "results": results}
    payload["raw_text"] = json.dumps(payload, ensure_ascii=False)
    return payload

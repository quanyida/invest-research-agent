import importlib.util
import json
from pathlib import Path

import httpx
import pytest

spec = importlib.util.spec_from_file_location(
    "web_search_server", Path(__file__).parents[1] / "services/web-search-mcp/server.py"
)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

INDEX = '<a href="/sj/zxfb/202302/t20230228_123.html">2022年</a><span>2023-02-28</span>'
PAGE = """
<meta name="ArticleTitle" content="中华人民共和国2022年国民经济和社会发展统计公报">
<meta name="PubDate" content="2023/02/28 10:00">
<div class="txt-content">
<p>初步核算，全年国内生产总值为<span>123</span>亿元。</p>
<p>表6 主要产品产量</p>
<tr><td>名称</td> <td>增速（%）</td></tr>
<tr><td>其他</td> <td>4</td></tr>
<tr><td>布</td> <td>-1.2</td></tr>
<tr><td>纱</td> <td>2</td></tr>
</div><div class="mobile-content pchide"><p>重复文本</p></div>
"""
QUERY = "按国家统计局2023年2月28日发布的中国2022年统计公报，表6中纱和布增速"


@pytest.fixture
def official(monkeypatch):
    calls = []
    client = httpx.AsyncClient

    def handle(request):
        calls.append(str(request.url))
        body = INDEX if str(request.url) == server.NBS_INDEX else PAGE
        return httpx.Response(200, text=body)

    monkeypatch.setattr(server.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(server, "_bulletins", {})
    return calls


def test_styles_and_mobile_copy_are_not_evidence():
    page = PAGE.replace('<div class="txt-content">', '<div class="txt-content"><style><p>css</p></style>')
    text = " ".join(server._paragraphs(page))
    assert "css" not in text and "重复文本" not in text
    assert "国内生产总值" in text


@pytest.mark.asyncio
async def test_year_index_and_single_character_product_rows(official):
    data = json.loads(await server.web_search(QUERY, 2))
    assert data["provider"] == "stats.gov.cn"
    assert len(data["results"]) == 2
    assert {r["snippet"].split(" | ")[-1] for r in data["results"]} == {"纱 2", "布 -1.2"}
    for row in data["results"]:
        assert row["url"] == "https://www.stats.gov.cn/sj/zxfb/202302/t20230228_123.html"
        assert row["source"] == "国家统计局" and row["published_at"] == "2023-02-28"
        assert "增速（%）" in row["snippet"]
    gdp = await server._search_bulletin("全国2022年统计公报 GDP", "2022", 1)
    assert "123亿元" in gdp[0]["snippet"]
    assert len(official) == 2


@pytest.mark.asyncio
async def test_wrong_date_or_year_does_not_supply_official_evidence(official):
    assert not await server._search_bulletin(QUERY.replace("28日", "27日"), "2022", 2)
    assert not await server._bulletin("2021")


@pytest.mark.asyncio
async def test_title_only_query_returns_body_not_styles_or_revised_values(official, monkeypatch):
    body = "初步核算，" + "国内生产总值" * 8
    monkeypatch.setitem(globals(), "PAGE", PAGE.replace("初步核算", body))
    hits = await server._search_bulletin("国家统计局 2022年统计公报 发布日期 2023年2月28日", "2022", 1)
    assert hits[0]["snippet"].startswith(body)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    PAGE.replace("2023/02/28", "2023/02/27"), PAGE.replace("2022年", "2021年"),
])
async def test_metadata_must_match_index(official, monkeypatch, bad):
    monkeypatch.setitem(globals(), "PAGE", bad)
    assert not await server._bulletin("2022")


@pytest.mark.asyncio
async def test_unrelated_requests_use_existing_provider(monkeypatch):
    async def search(query, size, window):
        assert window == "oneMonth"
        return []

    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "google_news")
    monkeypatch.setattr(server, "_search_google_news", search)
    for query in ["中国2022年新闻", "国家统计局2021年和2022年统计公报", "中国某省2022年统计公报"]:
        assert not server._national_year(query)
        assert json.loads(await server.web_search(query))["provider"] == "google_news"

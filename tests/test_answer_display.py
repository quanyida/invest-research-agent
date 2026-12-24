import asyncio
import json
import sys
from pathlib import Path

import pytest

from agent_eval.reference import citation_ids
from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.context import RESEARCH_SYSTEM_PROMPT, SYSTEM_PROMPT

EXAMPLES = json.loads(Path(__file__).with_name("citation_examples.json").read_bytes())
ASSETS = Path(__file__).resolve().parents[1] / "static" / "assets"
WEB = [dict(channel="web", citation_id=f"E3-{i}", source_url=f"https://example.org/{i}")
       for i in range(6, 11)]


@pytest.mark.parametrize("raw, expected, ids", EXAMPLES)
def test_guard_and_eval(raw, expected, ids):
    result = guard_answer(raw, WEB)
    assert result.answer == expected
    assert result.verify.cited_fact_ids == citation_ids(expected) == ids
    assert result.verify.removed_citations == int("E3-99" in raw)
    assert not guard_answer(expected, WEB).repaired


def test_public_facts_and_failure_rules():
    for prompt in (SYSTEM_PROMPT, RESEARCH_SYSTEM_PROMPT):
        # 提示词只保留通用事实/执行语义，不硬编码具体工具、数据源或某一种错误码文案。
        assert all(word in prompt for word in (
            "合作", "政策", "[E3-6]", "查询失败", "无结果", "结果不足", "查询成功",
        ))
        assert "[fact_id]" not in prompt
    assert "未查询就不能说" in SYSTEM_PROMPT
    assert "不得声称检索失败" in RESEARCH_SYSTEM_PROMPT
    assert guard_answer("市盈率是一种估值指标。", []).answer_quality == "normal"


def test_failed_search_is_not_an_empty_search():
    raw = "经过检索，没有发现相关信息。背景知识仍可参考。"
    failed = guard_answer(raw, [], errors=["HTTP_429"])
    assert failed.answer == "检索服务调用失败，本次无法核实。背景知识仍可参考。"
    assert failed.answer_quality == "insufficient_evidence"
    assert guard_answer(raw, [], empty_results=1).answer == raw
    assert "检索官网" not in guard_answer("检索官网未发现协议[E1-2]。", []).answer


def test_browser_sources_and_markdown(monkeypatch):
    if sys.platform == "win32":
        # Service imports select a loop without subprocess support on Windows.
        monkeypatch.setattr(asyncio, "new_event_loop", asyncio.ProactorEventLoop)
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        channel = "msedge" if sys.platform == "win32" and not Path(pw.chromium.executable_path).exists() else None
        browser = pw.chromium.launch(channel=channel)
        page = browser.new_page()
        page.set_content("<article><div></div></article><article><div></div></article>")
        for script in ("markdown-it.min.js", "answer.js"):
            page.add_script_tag(path=str(ASSETS / script))
        first, second = page.locator("article").all()

        def render(row, text, evidence):
            row.evaluate("(row, args) => renderAnswer(row.firstChild, ...args)", [text, evidence])

        for text, _, ids in EXAMPLES:
            render(first, text, WEB)
            assert first.locator(".citation-pill").count() == len(ids)
        evidence = WEB + [
            dict(WEB[1], citation_id="E3-12", raw_excerpt="合作细节", source_published_at="2026-02-01"),
            dict(WEB[0], channel="memory", source_url="https://private.example.org"),
            dict(WEB[0], source_url="javascript:alert(1)"),
            dict(WEB[0], citation_id="E3-15", source_url="https://evil.example.org", source_title="<img src=x onerror=alert(1)>"),
        ]
        text = """## 标题

| 项目 | 说明 |
| --- | --- |
| 合作 | **发布[E3-12]** |

---

- *事件*[E3-7]

1. 有序

> 引文[E3-6]

[链接](https://example.org) [危险](javascript:alert(1)) <script>alert(1)</script>
使用**原料（再生）**生产
"""
        render(first, text, evidence)
        render(second, "[E3-6]", WEB)
        for selector in ("h2", "td strong button", "hr", "ul em", "ol", "blockquote button", "p a"):
            assert first.locator(selector).count() == 1
        assert "**" not in first.inner_text()
        assert not first.locator("img, script, a[href^='javascript:'], a[href*='private']").count()
        assert first.locator(".source-row").count() == 6
        assert first.locator(".source-row:visible").count() == 3
        assert first.locator(".cited").count() == 2
        assert first.locator(".source-row a").first.get_attribute("href").endswith("/7")
        first.locator(".answer-sources button").click()
        assert first.locator(".source-row:visible").count() == 6
        assert second.locator(".source-row:visible").count() == 3
        first.locator("td button").click()
        popup = first.locator(".source-popup")
        assert "合作细节" in popup.inner_text() and "2026-02-01" in popup.inner_text()
        page.context.route("https://example.org/**", lambda route: route.fulfill(body="source"))
        with page.expect_popup() as opened:
            popup.locator("a").click()
        assert opened.value.url == "https://example.org/7"
        opened.value.close()
        assert first.locator(".source-popup a").get_attribute("target") == "_blank"
        render(first, "[E3-6]", [dict(WEB[0], source_items=[{"url": e["source_url"]} for e in WEB[:2]])])
        first.locator(".citation-pill").click()
        assert first.locator(".source-popup a").count() == 2
        render(first, "概念解释", [])
        assert not first.locator(".answer-sources, .citation-pill").count()
        check_stream(page)
        browser.close()


def check_stream(page):
    # Exercise the production SSE decoder with controlled event boundaries.
    page.set_content('<body data-page="chat"><div id="messages"></div>'
                     '<form id="questionForm"><textarea id="questionInput"></textarea>'
                     '<button id="sendButton"></button></form></body>')
    page.evaluate("""() => {
      window.fetch = async url => {
        if (url !== "/api/v1/chat") return Response.json({items: []});
        return new Response(new ReadableStream({start(c) { window.stream = c; }}));
      };
    }""")
    page.add_script_tag(path=str(ASSETS / "app.js"))
    page.fill("#questionInput", "合作")
    page.click("#sendButton")

    def event(name, **payload):
        block = f"event: {name}\ndata: {json.dumps(payload)}\n\n"
        page.evaluate("s => stream.enqueue(new TextEncoder().encode(s))", block)

    event("meta", message_id="one", attempt=1)
    event("delta", text="公告[E3-")
    event("delta", text="6]")
    assert not page.locator(".citation-pill").count()
    event("evidence", evidence=WEB[0])
    assert page.locator(".citation-pill").count() == 1
    event("meta", message_id="one", attempt=2)
    assert not page.locator(".source-row, .citation-pill").count()
    event("evidence", evidence=WEB[1])
    event("delta", text="新稿[citation_id: E3-7]")
    assert page.locator(".citation-pill").count() == 1
    event("delta_reset", reason="local_repair")
    event("delta", text="修正[E3-7]")
    event("done", status="done", answer="定稿[E3-7]")
    page.evaluate("stream.close()")
    assert page.locator(".answer-text").inner_text() == "定稿1"
    assert page.locator(".source-row a").get_attribute("href").endswith("/7")

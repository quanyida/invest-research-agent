"""证据可读化：把工具的 JSON 外壳摊平成模型能读的文本。

真实形态来自 iFinD 与 web-search：

- ``{"code":1,"msg":"success","data":"[{\\"公告标题\\":…}]"}``（data 是被转义的 JSON 字符串）
- ``{"provider":"google_news","results":[{…}]}``
"""
from __future__ import annotations

import json

from agent_service.agents.evidence_text import is_empty, readable


def _double_wrapped(rows: list[dict]) -> str:
    return json.dumps(
        {"code": 1, "msg": "success", "data": json.dumps(rows, ensure_ascii=False)},
        ensure_ascii=False,
    )


def test_unwraps_escaped_string_payload():
    raw = _double_wrapped(
        [
            {
                "公告标题": "艾艾精工：要约收购交割完成暨控制权变更的公告",
                "公告片段内容": "2026年12月1日，公司披露…",
                "日期": "2026-12-01",
            }
        ]
    )
    text = readable(raw)
    assert "公告标题: 艾艾精工：要约收购交割完成暨控制权变更的公告" in text
    assert "日期: 2026-12-01" in text
    assert "\\\"" not in text
    assert text.startswith("[1] ")


def test_reads_results_list():
    raw = json.dumps(
        {
            "provider": "google_news",
            "count": 2,
            "results": [
                {"title": "14亿元拿下40%筹码", "source": "Moomoo"},
                {"title": "控制权变更公告", "source": "富途牛牛"},
            ],
        },
        ensure_ascii=False,
    )
    text = readable(raw)
    assert "[1] title: 14亿元拿下40%筹码" in text
    assert "[2] title: 控制权变更公告" in text


def test_keeps_plain_text_untouched():
    raw = "2026-12-08 收盘 57.93 元，涨 2.37%"
    assert readable(raw) == raw


def test_strips_tags_and_collapses_space():
    raw = json.dumps(
        {"results": [{"snippet": "<b>要约收购</b>  结果\n公告"}]}, ensure_ascii=False
    )
    assert readable(raw) == "[1] snippet: 要约收购 结果\n公告"


def test_keeps_markdown_table_line_breaks():
    table = "|证券代码|证券简称|\n|603268.SH|松发股份|"
    raw = json.dumps({"code": 0, "data": {"answer": table}}, ensure_ascii=False)
    text = readable(raw)
    assert "|603268.SH|松发股份|" in text
    assert "\n" in text


def test_empty_list_is_empty():
    assert is_empty(_double_wrapped([])) is True
    assert is_empty(json.dumps({"results": []})) is True
    assert is_empty("") is True


def test_real_rows_are_not_empty():
    raw = _double_wrapped([{"公告标题": "x"}])
    assert is_empty(raw) is False
    assert is_empty(json.dumps({"results": [{"title": "x"}]})) is False


def test_plain_text_is_not_empty():
    assert is_empty("随便一段话") is False


def test_single_object_keeps_field_names():
    raw = json.dumps({"code": 1, "data": {"content": "一段结论"}}, ensure_ascii=False)
    assert readable(raw) == "[1] content: 一段结论"


def test_truncates_long_field():
    raw = json.dumps({"results": [{"title": "啊" * 3000}]}, ensure_ascii=False)
    line = readable(raw)
    assert line.endswith("…")
    assert len(line) < 1400


def test_caps_rows():
    rows = [{"title": f"t{i}"} for i in range(40)]
    text = readable(json.dumps({"results": rows}, ensure_ascii=False))
    assert "[20] title: t19" in text
    assert "[21]" not in text
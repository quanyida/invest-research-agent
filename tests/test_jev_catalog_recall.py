import json
from dataclasses import replace

import httpx
import pytest

from agent_service.core.config import get_settings
from agent_service.tools.akshare import catalog_recall, selector
from agent_service.tools.akshare.official import official_registry
from agent_service.tools.loader import ToolLoader
from tests.test_dynamic_akshare_runtime import bridge, QUOTE, FINANCE
from tests.test_investment_data_mcp import ctx_for


def response(payload, selected=(), *, fine_score=3.8):
    answers = {}
    if "tools" in payload["state"]:
        for i, row in enumerate(payload["state"]["tools"]):
            for dim, _ in selector._DECISION_DIMENSIONS:
                answers[f"q{i}_{dim}"] = {"type": "score", "score": fine_score,
                                         "confidence": .9}
    else:
        for key, question in payload["questions"].items():
            options = question["criteria"]
            pick = next((label for label, desc in options.items() if
                         desc.split(" | ")[0] in selected), "none")
            answers[key] = {"type": "choice", "choice": pick,
                            "probabilities": {label: float(label == pick) for label in options},
                            "confidence": 1.0}
    return {"model": payload["model"], "answers": answers,
            "usage": {"input_tokens": 100, "output_tokens": 20}}


def test_every_verified_interface_in_one_choice_pool():
    verified, _ = official_registry()
    payload, index = catalog_recall._payload("typesafe/jev-latest", "test", [], verified)
    names = [n for _, group in index.values() for n in group.values()]
    assert len(names) == len(set(names)) == len(verified) == 386
    assert set(names) == set(verified)
    assert all(len(q["criteria"]) <= 255 for q in payload["questions"].values())
    assert payload["state"]["question"] == "test"


def test_unknown_missing_or_invalid_probability_rejected():
    p, index = catalog_recall._payload("typesafe/jev-latest", "test", [], {QUOTE: None})
    d = response(p, (QUOTE,))
    key = next(iter(index))
    assert catalog_recall._shortlist(d, p, index, "test", 20)[0] == [QUOTE]
    d["answers"][key]["probabilities"]["fake"] = 0
    with pytest.raises(ValueError):
        catalog_recall._shortlist(d, p, index, "test", 20)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["ok", "empty", "low", "coarse_failure", "fine_failure"])
async def test_catalog_toolkit_registration_and_fallback(bridge, monkeypatch, mode):
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED", "true")
    calls = []
    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def post(self, url, json):
            coarse = "tools" not in json["state"]
            calls.append(coarse)
            status = 400 if (coarse and mode == "coarse_failure" or not coarse and mode == "fine_failure") else 200
            return httpx.Response(status, json=response(json, () if mode == "empty" else (FINANCE,),
                                    fine_score=2.0 if mode == "low" else 3.8),
                                  request=httpx.Request("POST", url))
    monkeypatch.setattr(selector.httpx, "AsyncClient", Client)
    c = ctx_for()
    c.run.question = QUOTE if mode in ("coarse_failure", "fine_failure") else "贵州茅台历史行情"
    c.selector_history = ("prior subject",)
    c.settings = replace(get_settings(), investment_tool_selector_enabled=True,
                         investment_tool_selector_model="typesafe/jev-latest")
    tk = await ToolLoader().toolkit(c)
    d = tk.financial_discovery
    assert not d.active and not d.events and not calls
    await d._discover(QUOTE)
    assert list(d.active) == [QUOTE] and not calls
    # Explicitly exercise retained historical provider protocols outside
    # Run initialization; their result must never activate a live Toolkit.
    verified, _ = official_registry()
    names, groups, _, coarse = await catalog_recall.recall(c, c.run.question, verified, 20)
    if mode == "coarse_failure":
        assert coarse["outcome"] == "technical_failure" and not names
    elif mode == "empty":
        assert coarse["outcome"] == "no_candidates" and not names
        assert calls == [True]
    else:
        assert coarse["outcome"] == "selected"
        selected, info = await selector.select(c, verified, 5, names, need_groups=groups)
        catalog_recall.merge_usage(info, coarse)
        if mode == "ok":
            assert selected == [FINANCE] and info["total_tokens"] == 240
        elif mode == "low":
            assert not selected and info["selection_success"] and not info["fallback_used"]
        else:
            assert not selected and info["fallback_used"] and info["total_tokens"] is None
        assert calls == [True, False]
    assert list(d.active) == [QUOTE]


def test_research_rollout_keeps_existing_precise_benchmark_path(monkeypatch):
    from agent_eval.dynamic_tools.tool_discovery_eval import cases
    settings = replace(get_settings(), investment_tool_selector_model="typesafe/jev-latest")
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_CATALOG_MODE", "research")
    q = "综合某公司的财报和相关机构研报分析未来预期"
    assert catalog_recall.enabled(settings, q)
    assert catalog_recall.enabled(settings, q + "并分析当前股价是否 price in 了预期")
    assert catalog_recall.enabled(settings, "机构研报太少了，你弄多几份交叉验证下", (q,))
    assert not catalog_recall.enabled(settings, "查询 stock_zh_a_hist_em 的结果", (q,))
    assert all(not catalog_recall.enabled(settings, row["question"]) for row in cases())
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_CATALOG_MODE", "all")
    assert all(catalog_recall.enabled(settings, row["question"]) for row in cases())

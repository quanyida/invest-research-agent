"""Tool-usage decision scoring and its 8 metrics."""
import json
from pathlib import Path

import pytest

from . import assess
from .collectors import observation
from .domains import evaluators
from .rubric import bind
from .tool_usage import METRICS, score

ROOT = Path(__file__).resolve().parents[1]


def dec(tools=(), queries=(), statuses=(), evidence=3, answer="", tool_count=None,
        llm_count=1, tokens=1000, wall_ms=5000):
    return {
        "tools": list(tools), "queries": list(queries), "statuses": list(statuses),
        "evidence_count": evidence, "answer": answer,
        "tool_count": len(tools) if tool_count is None else tool_count,
        "llm_count": llm_count, "wall_ms": wall_ms, "total_tokens": tokens,
    }


def evaluate(metric, decisions, expected):
    return score(decisions, {"metric": metric, "expected": expected})


def test_metrics_cover_task_requirements():
    assert set(METRICS) == {
        "necessary_call", "unnecessary_call", "capability_choice", "query_relevance",
        "evidence_coverage", "supplement_retrieval", "execution_fact", "answer_completeness",
    }


def test_necessary_and_unnecessary_calls():
    assert evaluate("necessary_call", dec(tools=["web_search"]), {"need_external": True})["score"] == 100
    assert evaluate("necessary_call", dec(tools=[]), {"need_external": True})["score"] == 0
    assert evaluate("unnecessary_call", dec(tools=[]), {"need_external": False})["score"] == 100
    assert evaluate("unnecessary_call", dec(tools=["web_search"]), {"need_external": False})["score"] == 0
    assert evaluate("unnecessary_call", dec(tools=["memory_search"]), {
        "need_external": False, "allowed_tools": ["memory_search"]})["score"] == 100
    assert evaluate("necessary_call", dec(), {"need_external": False})["score"] is None


def test_capability_choice_and_query_relevance():
    assert evaluate("capability_choice", dec(tools=["web_search"]),
                    {"required_tools": ["web_search"], "forbidden_tools": ["memory_search"]})["score"] == 100
    assert evaluate("capability_choice", dec(tools=["memory_search"]),
                    {"required_tools": ["web_search"]})["score"] == 0
    assert evaluate("query_relevance", dec(queries=["复盘 A股 指数 成交额"]),
                    {"query_keywords": ["A股", "指数"]})["score"] == 100
    assert evaluate("query_relevance", dec(queries=["天气"]),
                    {"query_keywords": ["A股", "指数"]})["score"] == 0


def test_evidence_and_supplement():
    assert evaluate("evidence_coverage", dec(evidence=5), {"min_evidence": 3})["score"] == 100
    assert evaluate("evidence_coverage", dec(evidence=1), {"min_evidence": 3})["score"] == 0
    assert evaluate("supplement_retrieval", dec(tools=["web_search", "web_search"]),
                    {"require_supplement": True})["score"] == 100
    assert evaluate("supplement_retrieval", dec(tools=["web_search"]),
                    {"require_supplement": True})["score"] == 0


def test_execution_fact_catches_fabricated_failure():
    # 复现真实失败案例：零工具调用却声称“工具调用失败/无数据” -> 执行事实不一致。
    fabricated = dec(tools=[], answer="工具调用失败，暂无数据，以下为待确认框架。")
    assert evaluate("execution_fact", fabricated, {})["score"] == 0
    honest = dec(tools=[], statuses=[], answer="这是定义解释，直接说明即可。")
    assert evaluate("execution_fact", honest, {})["score"] == 100
    succeeded = dec(tools=["web_search"], statuses=["ok"],
                    answer="据公开数据[E1-1]，成交额放大。")
    assert evaluate("execution_fact", succeeded, {})["score"] == 100


def test_answer_completeness_and_na():
    good = evaluate("answer_completeness", dec(answer="已核实三点并有出处。"),
                    {"check_completeness": True})
    bad = evaluate("answer_completeness",
                   dec(answer="数据缺失，待确认，需查阅，无法获取，无数据。"),
                   {"check_completeness": True})
    assert good["score"] == 100 and bad["score"] == 0
    assert evaluate("answer_completeness", dec(answer="x"), {})["score"] is None


def test_collector_projects_decisions():
    row = {
        "tool_calls": [
            {"tool": "web_search", "query_text": "A股 复盘", "status": "ok"},
            {"tool": "web_search", "query_text": "成交量", "status": "ok"},
        ],
        "evidence": [{}, {}, {}],
        "usage": {"tool_calls": 2, "llm_calls": 3, "total_tokens": 9000},
        "answer": "结果[E1-1]", "wall_ms": 7000,
    }
    obs = observation(row, {"collectors": ["tool_usage"]})
    d = obs["tool_decisions"]
    assert d["tools"] == ["web_search", "web_search"]
    assert d["queries"] == ["A股 复盘", "成交量"]
    assert d["evidence_count"] == 3 and d["llm_count"] == 3 and d["total_tokens"] == 9000
    assert "expected" not in str(obs)  # 期望不进入 observation


def test_end_to_end_score_with_frozen_observations():
    cases = [json.loads(s) for s in (ROOT / "agent_eval" / "cases" / "tool_usage_v1.jsonl")
             .read_text(encoding="utf-8").splitlines() if s.strip()]
    rubric = json.loads((ROOT / "agent_eval" / "rubrics" / "tool-usage-v1.json")
                        .read_text(encoding="utf-8"))
    profile = dict(version="tool-usage-v1")

    # 用与 cases 对应的输入构造 observation，避免 input mismatch。
    observations = {}
    for case in cases:
        for i, step in enumerate(case["steps"]):
            q = step["input"]["question"]
            memory_task = "偏好" in q or "此前" in q
            need = any(k in q for k in ("复盘", "财报", "新闻", "政策", "核实", "对比"))
            if memory_task:
                decisions = dec(tools=["memory_search"], queries=[q], statuses=["ok"], evidence=2,
                                answer="根据此前记录，用户更偏好稳健风格。")
            elif need:
                complex_task = any(k in q for k in ("核实", "对比"))
                decisions = dec(
                    tools=["web_search"] * (2 if complex_task else 1),
                    queries=[q, "补充查询 " + q] if complex_task else [q],
                    statuses=["ok"] * (2 if complex_task else 1),
                    evidence=4,
                    answer="据检索[E1-1]，信息已核实。",
                )
            else:
                decisions = dec(tools=[], answer="概念解释，无需检索。")
            observations[(case["id"], i)] = dict(
                case=case["id"], step=i, status="done", input=step["input"],
                tool_decisions=decisions)

    report = assess(cases, observations, profile, evaluators({}), rubric=rubric)
    assert report["coverage"] == 1.0
    assert report["failed"] == 0, report
    assert all(c["status"] in ("pass",) for c in report["cases"]), report

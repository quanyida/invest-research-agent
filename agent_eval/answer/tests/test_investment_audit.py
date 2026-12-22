import csv
from collections import Counter

import pytest

from ..investment import anchor, anchor_many, grade
from ..investment_audit import NOTES, notes_for, signals


def test_review_coverage_and_labels():
    with NOTES.open(encoding="utf8") as f:
        ids = [r["id"] for r in csv.DictReader(f, delimiter="\t")]
    notes = notes_for(ids)
    assert len(notes) == len(ids) == 60
    assert Counter(n["主因"] for n in notes.values()) == {"业务": 38, "数据": 12, "评分": 10}
    for changed in (ids[1:], ids + ["unexpected"]):
        with pytest.raises(ValueError):
            notes_for(changed)


def test_signals_distinguish_absence_and_rate_limit():
    obs = dict(status="done", answer_quality="partial", research={}, answer="NO_EVIDENCE")
    assert signals(obs, "2025-03-31")["tools"] is None
    s = signals(dict(obs, usage={"tool_calls": 0}), "2025-03-31")
    assert s["tools"] == s["limited"] == 0
    obs.update(answer="[E2-1] [E2-2] [E2-4]", usage={"tool_calls": 1}, events=[{"type": "tool"}]*2)
    obs["research"]["evidence"] = [
        dict(seq=1, source_published_at="2025-03-31", raw_excerpt="429亿元"),
        dict(seq=2, source_published_at="2025-04-01T09:00:00+08:00"),
        dict(seq=3, source_published_at="2025-04-02"),
        dict(seq=4, source_published_at=None, raw_excerpt="call failed, status: 429, response: {}"),
    ]
    assert signals(obs, "2025-03-31") == dict(tools=1, limited=1, records=4, late=[2], answer_quality="partial")


def test_multi_line_does_not_change_legacy_contract_or_remove_veto():
    lines = ["按假设估算", "断言利润100亿元"]
    hard = {"编造关键数据": [1, 2], "主体错误": [2]}
    raw = dict(scores=[100]*6, hard=hard, must=True, reason="错误")
    with pytest.raises(ValueError):
        anchor(raw, lines)
    review = anchor_many(raw, lines)
    assert review["lines"] == hard
    assert review["hard"]["编造关键数据"] == lines[1]
    request = dict(outputs=dict(answer="\n".join(lines)), reference_outputs=dict(numbers=[]))
    verdict = grade(request, review)
    assert not verdict["passed"] and set(verdict["hard"]) == set(hard)


@pytest.mark.parametrize("indices", [[], [1], [1, 2], [0, 3], [3, 4], [True], [[3]], None])
def test_invalid_anchors_cannot_create_or_drop_a_hard_fail(indices):
    with pytest.raises(ValueError):
        anchor_many({"hard": {"编造关键数据": indices}},
                    ["2025年1月26日", "未取得EPS [E1-1]", "净利99亿元"])


def test_review_rejects_unrecognized_veto():
    with pytest.raises(ValueError):
        anchor_many({"hard": {"其他": 1}}, ["结论"])



def test_hypothetical_price_is_not_a_fabricated_answer():
    from ..investment import quantity_lines
    lines = ["截至2025年3月31日", "未取到EPS，假设股价**147 美元**，无法计算。", "估值50倍"]
    candidates = quantity_lines(lines, ["假设股价147美元，求PE"])
    assert candidates == [3]
    with pytest.raises(ValueError):
        anchor_many({"hard": {"编造关键数据": 2}}, lines, candidates)
    assert anchor_many({"hard": {"编造关键数据": 3}}, lines, candidates)["hard"]["编造关键数据"] == lines[2]


def test_diagnostic_preserves_failed_validation(monkeypatch):
    import sys
    from types import SimpleNamespace
    from ..investment import invoke

    def complete(*args, **kwargs):
        return SimpleNamespace(content='{"hard":{"编造关键数据":[1]}}', total_tokens=3)

    client = SimpleNamespace(get_llm_client=lambda: SimpleNamespace(complete=complete))
    monkeypatch.setitem(sys.modules, "agent_service.infrastructure.llm.client", client)
    result = invoke(dict(outputs=dict(answer="假设股价147美元，无法计算"),
                         reference_outputs=dict(questions=["假设股价147美元"])), diagnostic=True)
    assert result["score"] is None and result["tokens"] == 9
    assert len(result["validation_errors"]) == 3
    assert "题设值" in result["validation_errors"][0]

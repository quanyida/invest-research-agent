from dataclasses import asdict
import json

import pytest

from agent_service.agents.answer_guard import verify_payload
from tests.offline_claim_guard import guard_answer
from agent_eval.self_verification.claim_evidence import bind_claims


def test_claim_boundaries_order_and_status():
    text = (
        "2024年营收为1741.44亿元[E3-1]，同比增长17.9%[E3-1][E3-2]。"
        "盈利能力保持稳定[E3-3]。未来利润或增长。评级维持[E3-2][E3-99]。"
    )
    evidence = [{"id": f"E3-{n}"} for n in range(1, 4)]
    result = guard_answer(text, evidence)
    assert [asdict(c) for c in result.claims] == [
        dict(claim_id="C001", text="2024年营收为1741.44亿元", evidence_ids=["E3-1"],
             verification_status="linked", issues=[]),
        dict(claim_id="C002", text="同比增长17.9%", evidence_ids=["E3-1", "E3-2"],
             verification_status="linked", issues=[]),
        dict(claim_id="C003", text="盈利能力保持稳定", evidence_ids=["E3-3"],
             verification_status="linked", issues=[]),
        dict(claim_id="C004", text="未来利润或增长", evidence_ids=[],
             verification_status="unlinked", issues=[]),
        dict(claim_id="C005", text="评级维持", evidence_ids=["E3-2", "E3-99"],
             verification_status="invalid_reference", issues=["invalid_reference:E3-99"]),
    ]
    assert result.claims == guard_answer(text, evidence[::-1]).claims
    assert result.answer == text.replace("[E3-99]", "")
    payload = json.loads(json.dumps(verify_payload(result.verify, result.answer, evidence,
                                           calculation_checks=result.calculation_checks)))
    assert "claims" not in payload and "claim_checks" not in payload
    assert payload["calculation_checks"] == []


def test_compound_without_a_reliable_boundary_is_not_split():
    [claim] = bind_claims("营收上升，利润下降[E3-2][E3-2]。", {"E3-2"})
    assert claim.text == "营收上升，利润下降"
    assert claim.evidence_ids == ["E3-2"]
    assert claim.issues == ["ambiguous_citation_scope"]
    [english] = bind_claims("Sales rose [E3-1] and margin fell [E3-2].", {"E3-1", "E3-2"})
    assert english.issues == ["ambiguous_citation_scope"]


@pytest.mark.parametrize("text, refs", [
    ("Sales were 1,741.44 [E3-1], profit rose [E3-2]. Demand slowed!", [["E3-1"], ["E3-2"], []]),
    ("营收同比增长1.5%（E3-1，E3-2）；该项目将暂停？", [["E3-1", "E3-2"], []]),
    ("营收增长。[E3-1][E3-2]利润下降。", [["E3-1", "E3-2"], []]),
    ("Revenue rose [E3-1], [E3-2]; margin fell [E3-3]?", [["E3-1", "E3-2"], ["E3-3"]]),
    ("Revenue rose [E3-1][E3-2] and margin fell [E3-3].", [["E3-1", "E3-2", "E3-3"]]),
])
def test_punctuation_and_normalized_tokens(text, refs):
    assert [c.evidence_ids for c in bind_claims(text, {"E3-1", "E3-2", "E3-3"})] == refs


def test_markdown_headings_lists_code_and_table():
    text = """## 总结
来源说明
--------
**要点**
1. **净利润为10亿元**[E3-1]。
- 参考：
- 完成了回购。
~~~py
price = 10 [E3-99]
~~~
`[E3-99]` 是一个示例。
| 科目 | 2024 |
| --- | --- |
| 营收 | 20亿元[E3-2] |
"""
    claims = bind_claims(text, {"E3-1", "E3-2"})
    assert [c.evidence_ids for c in claims] == [["E3-1"], [], [], ["E3-2"]]
    assert claims[0].text == "**净利润为10亿元**"
    assert claims[-1].text == "| 营收 | 20亿元 |"
    assert claims[-1].issues == ["ambiguous_citation_scope"]


def test_only_evidence_namespace_is_valid_even_with_legacy_data():
    evidence = [{"id": "E3-1", "facts": [{"fact_id": "E3-2", "value": 10, "unit": "亿元"}]}]
    guard = guard_answer("利润10亿元[E3-2]。", evidence)
    assert guard.verify.mode == "raw"
    assert guard.claims[0].verification_status == "invalid_reference"
    assert guard.claims[0].evidence_ids == ["E3-2"]


def test_malformed_token_does_not_leak_into_claim_text():
    result = guard_answer("公司发布财报[E3-1secret]。", [{"id": "E3-1"}])
    assert "secret" not in repr(result.claims)
    assert result.claims[0].text == "公司发布财报"
    assert result.claims[0].verification_status == "unlinked"
    assert result.verify.removed_citation_ids == ["invalid_format"]


def test_corrected_execution_statement_is_not_preserved_as_claim():
    result = guard_answer("经检索，未找到公告。利润数据仍待确认。", [], errors=["HTTP_500"])
    assert "经检索" not in repr(result.claims)
    assert any("待确认" in claim.text for claim in result.claims)

def test_retired_fact_label_cannot_bind_an_evidence_id():
    result=guard_answer("公告[obsolete_id: E3-1]。",[{"id":"E3-1"}])
    assert result.verify.removed_citation_ids==["invalid_format"]
    assert result.answer=="公告。"

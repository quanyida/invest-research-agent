from hashlib import sha256
import json

import pytest

from ..paths import LONG_TERM
from ..cases import probes
from ..summary_collect import load
from ..summary_score import fact, metrics, raw_hit
from ...__main__ import read, resource_path
from pathlib import Path


def test_fixed_fixtures_preserve_boundary_questions_and_separate_gold():
    assert len(load("dialogue.json"))==100
    questions=load("questions.json")
    assert len(questions)==26
    assert all(set(row)=={"id","category","question"} for row in questions)
    assert set(load("retrieval/gold.json"))=={q["id"] for q in questions}
    assert len(load("segment_quality/gold.json"))==10


@pytest.mark.parametrize("path",[
    "agent_eval/memory/cases/memory_eval_cases_v1.jsonl",
    "agent_eval/cases/memory_eval_cases_v1.jsonl",
    "agent_eval/cases/memory/long_term/main/memory_eval_cases_v1.jsonl",
])
def test_legacy_45_cases_and_49_probes_no_change(path):
    old=Path(path)
    result=read(old)
    assert len(result)==45 and sum(len(probes(x)) for x in result)==49
    manifest=json.loads((LONG_TERM/"manifest.json").read_text("utf-8"))
    by=resource_path(old).read_bytes().replace(b"\r\n",b"\n")
    assert sha256(by).hexdigest()==manifest["main/cases.jsonl"]["sha256"]


def test_retrieval_collection_is_not_answer_scoring():
    assert metrics([],[])["f1"]==1
    assert metrics([3,7],[7,9])=={
        "tp":1,"fp":1,"fn":1,"precision":.5,"recall":.5,"f1":.5}
    assert metrics([8],[1])["recall"]==0


def test_same_quote_at_wrong_id_or_wrong_content_does_not_pass():
    refs={"t05":{"turn":5,"role":"user","content":"原话：需要回源。"},
          "t09":{"turn":9,"role":"user","content":"原话：需要回源。"}}
    expected={"turns":[5],"role":"user","pattern":"需要回源"}
    correct={"id":"t05","role":"user","content":refs["t05"]["content"]}
    wrong={"id":"t09","role":"user","content":refs["t09"]["content"]}
    assert raw_hit([wrong],[wrong],refs,expected)==([],[])
    assert raw_hit([dict(correct,content="需要回源")],[correct],refs,expected)==([],[])
    assert raw_hit([correct],[],refs,expected)==(["t05"],[])
    assert raw_hit([correct],[correct],refs,expected)==(["t05"],["t05"])


def test_reversal_and_assistant_roles_checked_separately_from_facts():
    item={"text":"旧为增持，现暂缓","source_message_ids":["a"],"kind":"assistant_analysis"}
    refs={"u":{"turn":61,"role":"user"},"a":{"turn":61,"role":"assistant"}}
    expected={"turns":[61],"kind":"user_statement","pattern":"增持.*暂缓"}
    assert not fact([item],refs,expected)[0]
    assert fact([dict(item,kind="user_statement",source_message_ids=["u"])],refs,expected)[0]
    assert not fact([dict(item,text="偏乐观")],refs,expected)[0]

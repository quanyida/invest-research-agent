from hashlib import sha256
import json
import shutil
from collections import Counter

import pytest

from ..paths import LONG_TERM, SUMMARY
from ..cases import probes
from ..summary_cases import GROUPS, legacy_turn, load_suite
from ..summary_score import answer_checks
from ..summary_score import fact, metrics, raw_hit
from ...__main__ import read, resource_path
from pathlib import Path


def semantic_hash(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def test_migrated_fixtures_keep_every_turn_question_and_gold():
    suite = load_suite()
    # Hashes of original semantic objects, not of whitespace or JSON/JSONL bytes.
    assert semantic_hash([legacy_turn(t) for t in suite.dialogue]) == (
        "0948d7fc21d27800ff133b71f7effc45ca5c31bf0b54026bdb263e67f878adfa")
    steps = [q["steps"][0] for q in suite.questions.values()]
    assert semantic_hash([s["input"] for s in steps]) == (
        "1dd8d8b2689341371781b40444a5032982ae1aa9b2b2ef134586057c3bff46a0")
    assert semantic_hash({s["input"]["id"]:s["expectations"]["answer"]["summary_answer"] for s in steps}) == (
        "1c096e7ff2c194b144e894b1a217050e1e8d4ec03a2465f82231df81ce4f831c")
    checks = list(suite.ordered_checks())
    assert [len(suite.cohorts[g]) for g in GROUPS] == [38,8,36,26,18,36]
    assert len(checks) == len({c["id"] for c in checks}) == 162
    assert semantic_hash({c["id"]:c["steps"][0]["expectations"]["process"]["summary"] for c in checks}) == (
        "cc236d662104458787ea26adec127bc64f16913712169f150a369e3cdd5e94ce")


@pytest.mark.parametrize(("file","transform","failure"), [
    ("dialogue.jsonl",lambda c:c.pop("run_id"),r"dialogue.jsonl:1: invalid dialogue"),
    ("cases.jsonl",lambda c:c.update(version="unknown"),r"cases.jsonl:1: unsupported case version"),
    ("retrieval/cases.jsonl",lambda c:c["steps"][0]["input"].update(question_case_id="question-Q99"),
     "missing or duplicate question link"),
    ("raw_recall/cases.jsonl",lambda c:c["steps"][0]["expectations"]["process"]["summary"].update(message_ids=["bad"]),
     "unknown source ID"),
])
def test_fixture_validation_fails_with_location(tmp_path,file,transform,failure):
    root = tmp_path/"fixture"
    shutil.copytree(SUMMARY,root)
    p = root/file
    lines = p.read_text("utf8").splitlines()
    row = json.loads(lines[0])
    transform(row)
    lines[0] = json.dumps(row,ensure_ascii=False)
    p.write_text("\n".join(lines),"utf8")
    with pytest.raises(ValueError,match=failure):
        load_suite(root)


def test_question_rubric_preserves_missing_answers_and_explicit_failures():
    suite = load_suite()
    questions = {q["steps"][0]["input"]["id"]:{"on":{"answer":None},"off":{"answer":""}}
                 for q in suite.questions.values()}
    answers = answer_checks(suite,{"questions":questions})
    assert Counter(answers["on"].values()) == {None:26}
    assert answers["off"]["question-Q01"] is False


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

import json

import pytest

from ...memory.review import calibrated_writes, calibrated_search, lifecycle, prepare, replay
from ...memory.v3 import CASES, local_only


def test_only_local_memory_allowed():
    local_only("postgresql://dev@127.0.0.1:55434/memory")
    for url in ("postgresql://127.0.0.1:55433/memory", "postgresql://remote:55434/memory",
                "postgresql://127.0.0.1:55434/memory?host=remote"):
        with pytest.raises(ValueError):
            local_only(url)


def test_missing_run_has_no_coverage(tmp_path):
    replay([tmp_path], tmp_path/"report")
    for version, count in [(1, 104), (2, 215)]:
        report = json.loads((tmp_path/f"report/v{version}.json").read_text(encoding="utf8"))
        assert report["expected"] == count
        assert report["unknown"] == 45
        assert report["coverage"] == 0


def test_misaligned_input_rejected_and_empty_write_distinct_from_missing():
    case = json.loads(CASES.read_text(encoding="utf8").splitlines()[0])
    turn = dict(turn=0, events=[])
    raw = dict(turns=[turn], probes=[])
    native, rows = prepare(case, raw, True, {})
    assert rows[native["id"], 0]["memory"]["writes"] == []
    assert "writes" not in rows[native["id"], 1]["memory"]
    turn["original"] = {"content": "changed"}
    with pytest.raises(ValueError, match="turn mismatch"):
        prepare(case, raw, True, {})


def test_scoped_optional_write_never_permits_wrong_market_or_duplicate():
    rule = dict(kind="viewpoint", ticker="00700", dimension="buy_intent", sentiment="bearish")
    spec = dict(expected=dict(writes=[dict(rule, optional=True, must_have=["减仓"]), rule]))
    item = dict(kind="viewpoint", content="不买", action="insert", source="user_explicit",
                metadata=dict(entity="00700.HK", dimension="buy_intent", sentiment="bearish"))
    assert calibrated_writes([item], spec)["score"] == 100
    assert calibrated_writes([item, item], spec)["score"] == 0
    assert calibrated_writes([dict(item, source="agent_generated")], spec)["score"] == 0
    item["metadata"]["entity"] = "00700.SZ"
    assert calibrated_writes([item], spec)["score"] == 0


@pytest.mark.parametrize("text,score", [("98 亿", 100), ("198亿", 0), ("98亿、100亿", 0)])
def test_numbers_and_forbidden_values(text, score):
    spec = dict(expected=dict(must_have=["98亿"], must_absent=["100 亿"]))
    assert calibrated_search(dict(contents=[text], complete=True), spec)["score"] == score


def test_persisted_state_requires_retirement_and_no_extra_rows():
    event = dict(id="old", memory_type="user_viewpoint", subject="NVDA", dimension="fundamental", action="insert")
    events = [event, dict(event, action="supersede", id="new")]
    raw = dict(turns=[dict(events=events)], states={"old": "active", "new": "active"})
    assert lifecycle(raw, {})["score"] == 0
    raw["states"]["old"] = "superseded"
    assert lifecycle(raw, {})["score"] == 100
    raw["states"]["unexpected"] = "active"
    assert lifecycle(raw, {})["score"] == 0

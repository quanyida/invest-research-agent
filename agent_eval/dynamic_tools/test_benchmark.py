"""Offline contract checks on the paired fixture/gold protocol."""
from collections import Counter

from jsonschema import Draft202012Validator

from agent_eval.dynamic_tools.benchmark import CASES, SEP, catalog, has_value, read_jsonl
from agent_service.tools.akshare.catalog import GROUP_DESCRIPTIONS, load_definitions


def test_case_matrix_uses_28_distinct_pinned_tools_plus_two_cross_group_cases():
    cases = read_jsonl(CASES)
    corpus = catalog()
    definitions = {d.name: d for d in load_definitions()}
    assert len(cases) == len({c["id"] for c in cases}) == 30
    # Frozen historical benchmark retains its original 14 group labels.
    # Runtime grouping now follows official doc files; no Gold rows changed.
    historical = Counter(c["group"] for c in cases if isinstance(c["group"], str))
    assert len(historical) == 14 and set(historical.values()) == {2}
    assert len(GROUP_DESCRIPTIONS) == 9
    names = set()
    for case in cases:
        names.update(w["name"] for w in case["want"])
        groups = [case["group"]] if isinstance(case["group"], str) else case["group"]
        assert len(set(groups)) == len(case["want"])
        for w in case["want"]:
            entry = corpus[w["name"]]
            assert definitions[w["name"]].group + ".md" == entry["doc_file"]
            assert definitions[w["name"]].name in case["question"] if case["mode"] == "explicit" else definitions[w["name"]].name not in case["question"]
            Draft202012Validator(definitions[w["name"]].parameters_schema()).validate(w["params"])
            defined = {f["name"] for f in entry["response_fields"]}
            assert not defined or w["field"] in defined
            assert str(w["value"]) not in case["question"]
    assert len(names) == 28


def test_fixture_answer_match_keeps_decimal_and_signed_values():
    assert has_value("At -10.253", -10.253)
    assert not has_value("At -10.253", 10.253)
    assert not has_value("At 110.253", 10.253)
    assert has_value("At 1,760.00 [E1-2].", 1760)
    assert SEP.split("At 1.05 [E1-2]. Then at 10.26 [E1-3].")[0] == "At 1.05 [E1-2]"

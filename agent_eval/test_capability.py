from collections import Counter

from .__main__ import default_pack, read
from .capability import CASES, RUBRIC
from .core.assessment import plan


def test_capability_design():
    rubric, = read(RUBRIC)
    cases, checks = plan(read(CASES), rubric, {}, default_pack(suite="answer").registry())
    cells = Counter((c["metadata"]["group"], c["metadata"]["scene"]) for c in cases)
    assert len(cells) == 24 and set(cells.values()) == {2}
    assert Counter(c["metadata"]["group"] for c in cases) == {"A": 16, "B": 16, "C": 16}
    assert len({c["steps"][0]["input"]["question"] for c in cases}) == 48
    for case in cases:
        assert case["domain"] == "answer"
        step, = case["steps"]
        assert set(step["input"]) == {"question", "collectors"}
        (group, key, spec), = checks[case["id"], 0]
        assert (group, key, spec["evaluator"]) == ("answer", "capability", "judge")
        expected = spec["expected"]
        assert expected["group"] == case["metadata"]["group"]
        assert expected["must"] and expected["must"] not in step["input"]["question"]
        assert set(expected["dimensions"]) <= spec["anchors"].keys() == spec["dimensions"].keys()
        assert list(spec["dimensions"].values()) == [20, 15, 15, 10, 15, 15, 10]

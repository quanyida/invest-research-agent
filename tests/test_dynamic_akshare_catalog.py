from collections import Counter
from dataclasses import FrozenInstanceError
import json

import pytest

from agent_service.tools.akshare.catalog import (
    CATALOG_PATH,
    GROUP_DESCRIPTIONS,
    load_definitions,
)


def test_all_pinned_catalog_entries_have_independent_schemas_and_groups():
    rows = json.loads(CATALOG_PATH.read_text(encoding="utf8"))["interfaces"]
    tools = load_definitions()
    assert len(tools) == len(rows) == len({tool.name for tool in tools}) == 392
    assert set(GROUP_DESCRIPTIONS) == {tool.group for tool in tools}
    assert sum(Counter(tool.group for tool in tools).values()) == 392
    for row, tool in zip(rows, tools, strict=True):
        assert tool.name == row["name"]
        assert tool.data_category == row["data_category"]
        assert tool.description
        spec = tool.parameters_schema()
        params = row["parameters"]
        assert list(spec["properties"]) == [p["name"] for p in params]
        assert spec["additionalProperties"] is False
        assert spec["required"] == [p["name"] for p in params if p["required"]]
        for p in params:
            actual = spec["properties"][p["name"]]
            if p["default_known"] and not p["required"]:
                assert actual["default"] == p["default"]
            else:
                assert "default" not in actual
            expected_type = {"str": "string", "int": "integer", "Optional[str]": ["string", "null"]}[p["type"]]
            if isinstance(expected_type, str) and p["default_known"] and p["default"] is None:
                expected_type = [expected_type, "null"]
            assert actual["type"] == expected_type
            if "enum" in actual:
                if "default" in actual:
                    assert actual["default"] in actual["enum"]
                for call in row["example_calls"]:
                    if p["name"] in call["params"]:
                        assert call["params"][p["name"]] in actual["enum"]


def test_documented_choices_use_actual_parameters_and_never_symbolic_dates():
    tools = {tool.name: tool for tool in load_definitions()}
    def parameter(name, key):
        return tools[name].parameters_schema()["properties"][key]

    period = parameter("stock_zh_a_hist_em", "period")
    assert period["default"] == "daily"
    assert period["enum"] == ["daily", "weekly", "monthly"]
    assert parameter("stock_zh_a_hist_em", "adjust")["enum"] == ["", "qfq", "hfq"]
    assert parameter("stock_financial_report_sina", "indicator")["enum"] == [
        "资产负债表", "利润表", "现金流量表"
    ]
    assert parameter("stock_fund_flow_individual_ths", "symbol")["enum"] == [
        "即时", "3日排行", "5日排行", "10日排行", "20日排行"
    ]
    assert "enum" not in parameter("stock_yjbb_em", "date")
    assert "date" in tools["stock_yjbb_em"].uncertain_parameters
    assert "enum" not in parameter("stock_share_hold_change_sse", "symbol")
    assert "enum" not in parameter("stock_report_disclosure", "period")


def test_definitions_and_group_metadata_can_be_cached_without_shared_schema_mutations():
    tool = load_definitions()[0]
    assert load_definitions()[0] is tool
    with pytest.raises(FrozenInstanceError):
        tool.name = "changed"
    with pytest.raises(TypeError):
        GROUP_DESCRIPTIONS[tool.group] = "changed"
    schema = tool.parameters_schema()
    schema["properties"]["injected"] = {}
    assert "injected" not in tool.parameters_schema()["properties"]

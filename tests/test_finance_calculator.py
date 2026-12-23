import pytest

from agent_service.agents.finance_calculator import CalculationError, calculate


def amount(value, unit="CNY"):
    return {"value": value, "unit": unit}


def rate(value, unit="percent"):
    return {"value": value, "unit": unit}


def test_ratio_normalizes_comparable_scales_without_float_rounding():
    assert calculate({"operation": "ratio", "numerator": amount("3", "CNY_10K"),
                      "denominator": amount("0.01", "CNY_100M")})["value"] == {
        "fraction": "0.03", "percent": "3",
    }


def test_percent_change_keeps_exact_delta_and_negative_changes():
    result = calculate({"operation": "percent_change", "prior": amount("0.2", "CNY_10K"),
                        "current": amount("1900.1")})
    assert result["delta"] == amount("-99.9")
    assert result["change"] == {"fraction": "-0.04995", "percent": "-4.995"}


def test_volume_and_price_changes_compound_instead_of_add():
    result = calculate({"operation": "volume_price_change", "volume_change": rate("20"),
                        "price_change": rate("-0.1", "fraction")})
    assert result["revenue_change"] == {"fraction": "0.08", "percent": "8"}


def test_solve_volume_uses_price_factor_and_explicit_rates():
    result = calculate({"operation": "solve_volume", "target_revenue_change": rate("8"),
                        "price_change": rate("-10")})
    assert result["volume_change"] == {"fraction": "0.2", "percent": "20"}


def test_two_period_net_and_signed_base_behavior():
    result = calculate({"operation": "two_period_net",
                        "prior": {"inflow": amount("0.02", "CNY_10K"), "outflow": amount("400")},
                        "current": {"inflow": amount("400"), "outflow": amount("350")}})
    assert result["prior_net"] == amount("-200")
    assert result["current_net"] == amount("50")
    assert result["delta"] == amount("250")
    assert result["change"] is None


@pytest.mark.parametrize(("payload", "code"), [
    ({"operation": "ratio", "numerator": amount("1", "CNY"), "denominator": amount("1", "USD")},
     "INCOMPATIBLE_UNITS"),
    ({"operation": "ratio", "numerator": amount("1"), "denominator": amount("0")}, "ZERO_DENOMINATOR"),
    ({"operation": "ratio", "numerator": amount("1e100000"), "denominator": amount("1")}, "INVALID_ARGUMENTS"),
    ({"operation": "ratio", "numerator": amount(0.1), "denominator": amount("1")}, "INVALID_ARGUMENTS"),
    ({"operation": "ratio", "numerator": amount("1"), "denominator": amount("1"), "market": "CNY"},
     "INVALID_ARGUMENTS"),
    ({"operation": "solve_volume", "target_revenue_change": rate("50"), "price_change": rate("-100")},
     "ZERO_DENOMINATOR"),
    ({"operation": "volume_price_change", "volume_change": rate("-100.1"), "price_change": rate("10")},
     "INVALID_RATE"),
    ({"operation": "percent_change", "prior": amount("-2"), "current": amount("1")}, "NONPOSITIVE_BASE"),
    ({"operation": "divide", "expression": "1+1"}, "INVALID_ARGUMENTS"),
])
def test_rejects_invalid_or_undefined_inputs(payload, code):
    with pytest.raises(CalculationError) as e:
        calculate(payload)
    assert e.value.code == code


@pytest.mark.asyncio
async def test_skill_discovery_flag_schema_and_local_tool_entrypoint(monkeypatch):
    import json
    from types import SimpleNamespace

    from jsonschema import Draft202012Validator
    from packages.local_skills import local_skills

    from agent_service.agents.budget import Budget
    from agent_service.agents.evidence_collector import EvidenceCollector
    from agent_service.agents.finance_calculator import tool_request_schema
    from agent_service.skills.http import functions

    monkeypatch.delenv("FINANCE_CALCULATOR_ENABLED", raising=False)
    assert all(path.name != "finance-calculator" for path, _, _ in local_skills())
    monkeypatch.setenv("FINANCE_CALCULATOR_ENABLED", "1")
    _, _, operations = next(row for row in local_skills() if row[0].name == "finance-calculator")
    name = "calculate_financial_metrics"
    assert operations[name]["parameters"] == tool_request_schema()
    payload = {"calculation":{"operation":"solve_volume", "target_revenue_change":rate("8"),
                              "price_change":rate("-10")}}
    Draft202012Validator(operations[name]["parameters"]).validate(payload)
    ctx = SimpleNamespace(allowed_tools={name}, allowed_permissions={"read"}, operations=operations,
                          settings=SimpleNamespace(), budget=Budget(timeout_seconds=5,max_tools=1),
                          collector=EvidenceCollector(turn=1))
    tool, = list(functions(ctx))
    assert tool.name == name
    result = json.loads((await tool(**payload)).content[0].text)
    assert result["result"]["volume_change"]["percent"] == "20"
    assert json.loads((await tool(**payload)).content[0].text)["status"] == "budget_exhausted"
    ctx.allowed_tools = set()
    assert json.loads((await tool(**payload)).content[0].text)["status"] == "forbidden"

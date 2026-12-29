"""Reproduce the pinned discovery coverage and optional real platform smoke."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4


SMOKE_CASES = (
    ("历史行情", "stock_zh_a_hist_em", {"symbol": "600519", "period": "daily",
                                       "start_date": "20241202", "end_date": "20241206"}),
    ("利润表", "stock_profit_sheet_by_report_em", {"symbol": "SH600519"}),
    ("现金流量表", "stock_cash_flow_sheet_by_report_em", {"symbol": "SH600519"}),
    ("估值", "stock_hk_indicator_eniu", {"symbol": "hk00700", "indicator": "市盈率"}),
    ("资金流", "stock_fund_flow_concept_ths", {"symbol": "即时"}),
    ("股东数据", "stock_zh_a_gdhs", {"symbol": "20230930"}),
)


def audit():
    import socket
    from collections import Counter
    from unittest.mock import patch
    import akshare as ak
    from agent_service.tools.akshare.catalog import CATALOG_PATH, load_definitions
    from agent_service.tools.akshare.official import official_registry

    def denied(*args, **kwargs):
        raise AssertionError("unexpected network access during local API audit")

    names = [d.name for d in load_definitions()]
    catalog = {r["name"]: r for r in json.loads(CATALOG_PATH.read_text("utf8"))["interfaces"]}
    with patch.object(socket, "getaddrinfo", denied), patch.object(socket, "create_connection", denied):
        allowed, refused = official_registry()
        rows = []
        for name in names:
            exact = ak.search(name, limit=1)
            try:
                info = ak.interface_info(name)
            except ValueError:
                info = {}
            params = {p["name"]: p["type"] for p in info.get("params", []) if p["name"] not in ("", "-")}
            outputs = info.get("outputs", [])
            rows.append({
                "name": name,
                "exact_search": not exact.empty and exact.iloc[0]["接口名"] == name,
                "metadata": info.get("name") == name,
                "eligible": name in allowed,
                "reason": refused.get(name),
                "output_names_and_types_documented": bool(outputs) and all(
                    all(o.get(k) not in (None, "", "-") for k in ("name", "type")) for o in outputs
                ),
                "type_differences": [{"parameter": item["name"], "official": params.get(item["name"]),
                                      "catalog": item["type"]} for item in catalog[name]["parameters"]
                                     if params.get(item["name"]) != item["type"]],
            })
        result = ak.search("A股 历史 日线行情", limit=5)
    return {
        "akshare_version": ak.__version__,
        "catalog_size": len(names),
        "exact_search": sum(row["exact_search"] for row in rows),
        "metadata": sum(row["metadata"] for row in rows),
        "verified": len(allowed),
        "output_names_and_types_documented": sum(r["output_names_and_types_documented"] for r in rows),
        "refusals_by_reason": dict(Counter(refused.values())),
        "search_columns": list(result.columns),
        "search_example": result.to_dict("records"),
        "interface_info_example": ak.interface_info("stock_zh_a_hist_em"),
        "interfaces": rows,
    }


async def smoke(url):
    from agentscope.agent import Agent
    from agentscope.credential import OpenAICredential
    from agentscope.message import ToolCallBlock
    from agentscope.model import OpenAIChatModel
    from agent_service.agents.run_context import build_run_context
    from agent_service.tools.loader import ToolLoader

    os.environ.update(
        INVESTMENT_DATA_MCP_ENABLED="true", INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="true",
        INVESTMENT_DATA_MCP_URL=url, INVESTMENT_DATA_MCP_TOKEN="", WEB_SEARCH_ENABLED="false",
        AKTOOLS_MCP_ENABLED="false",
    )
    output = []
    for category, name, params in SMOKE_CASES:
        ctx = build_run_context(
            SimpleNamespace(run_type="chat", question=name),
            SimpleNamespace(tool_allowed_permissions=("read",), tool_max_calls_per_run=8),
        )
        toolkit = await ToolLoader().toolkit(ctx)
        discovery = getattr(toolkit, "financial_discovery", None)
        if not discovery or name not in discovery.active:
            output.append({"category": category, "name": name, "status": "not_exposed"})
            continue
        agent = Agent(name="audit", system_prompt="", toolkit=toolkit,
                      model=OpenAIChatModel(credential=OpenAICredential(api_key="unused"), model="not-called"))
        block = ToolCallBlock(id=uuid4().hex, name=name, input=json.dumps(params, ensure_ascii=False))
        result = [part async for part in toolkit.call_tool(block, agent.state)][-1]
        output.append({
            "category": category, "name": name, "params": params, "state": str(result.state),
            "records": [{"status": rec.status, "error_code": rec.error_code,
                         "evidence_id": (rec.evidence or {}).get("id"),
                         "source_interface": (rec.evidence or {}).get("source_interface"),
                         "latency_ms": rec.latency_ms,
                         "empty_result": (rec.evidence or {}).get("empty_result", False)}
                        for rec in ctx.collector.records],
        })
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--smoke-url", choices=("http://127.0.0.1:18936/mcp",))
    args = p.parse_args()
    report = audit()
    if args.smoke_url:
        report["live_platform"] = asyncio.run(smoke(args.smoke_url))
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()

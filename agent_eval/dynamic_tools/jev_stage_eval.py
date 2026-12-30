"""Live Jev-only acceptance: official recall -> Decisions -> native Toolkit.

No main model, data retrieval, database writes, or changes to existing Gold.
Use a running read-only financial MCP platform for tool discovery only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace


def load_model_env(path):
    for line in path.read_text("utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and re.fullmatch(r"LLM_[A-Z_]+", key.strip()):
            os.environ[key.strip()] = value.strip().strip(chr(34) + chr(39))


async def evaluate(args):
    load_model_env(args.model_env)
    os.environ.update(INVESTMENT_DATA_MCP_ENABLED="true", INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="true",
                      INVESTMENT_DATA_MCP_URL=args.platform_url, INVESTMENT_DATA_MCP_TOKEN="",
                      AKTOOLS_MCP_ENABLED="false", WEB_SEARCH_ENABLED="false", OBSERVABILITY_ENABLED="false",
                      MEMORY_SERVICE_URL="", INVESTMENT_DATA_TOOL_INITIAL_LIMIT="6", INVESTMENT_DATA_TOOL_MAX_ACTIVE="14",
                      INVESTMENT_TOOL_SELECTOR_ENABLED="true", INVESTMENT_TOOL_SELECTOR_MODEL="typesafe/jev-latest",
                      INVESTMENT_TOOL_SELECTOR_TOP_K="5", INVESTMENT_TOOL_SELECTOR_CANDIDATES="20",
                      INVESTMENT_TOOL_SELECTOR_TIMEOUT="5", INVESTMENT_TOOL_SELECTOR_MIN_SCORE="70")
    from agent_eval.dynamic_tools.tool_discovery_eval import cases
    from agent_service.agents.run_context import build_run_context
    from agent_service.core.config import get_settings
    from agent_service.tools.akshare.selector import _statement_role, metadata
    from agent_service.tools.loader import ToolLoader

    catalog = {row["name"]: row for row in metadata()}
    settings = get_settings()
    probes = [{"id": f"broad-{i+1}", "question": "综合绿的财报和相关机构研报分析下未来预期", "needs": []}
              for i in range(args.broad_repeats)]
    if not args.broad_only:
        probes.extend(case for case in cases() if not args.case_id or case["id"] in args.case_id)
    if args.out.exists():
        raise ValueError("Do not overwrite evidence")
    with args.out.open("x", encoding="utf8") as stream:
        for case in probes:
            started = perf_counter()
            ctx = build_run_context(SimpleNamespace(run_type="chat", turn=1, question=case["question"],
                                                     tenant_id="selector-probe", user_id="selector-probe",
                                                     conversation_id=case["id"]), settings)
            row = {"id": case["id"], "required": [n["correct_interface"] for n in case["needs"]]}
            try:
                toolkit = await ToolLoader().toolkit(ctx)
                schemas = {x["function"]["name"] for x in await toolkit.get_tool_schemas()}
                discovery = toolkit.financial_discovery
                info = discovery.selector
                registered = list(discovery.active)
                assert len(registered) <= 5 and set(registered) <= schemas
                assert registered == info["registered"]
                assert len(info["recall"]) <= 20
                eligible = [x[0] for x in info.get("rankings", []) if x[1] >= 70 and x[2] >= 70]
                if info["selection_success"]:
                    assert set(registered) <= set(eligible)
                row.update(status="completed", selector=info, registered=registered,
                           eligible=eligible, roles=sorted({role for n in registered if (role := _statement_role(catalog[n]))}),
                           gold_recalled=[n for n in row["required"] if n in {item["name"] for item in info["recall"]}],
                           gold_registered=[n for n in row["required"] if n in registered])
            except Exception as exc:
                row.update(status="probe_error", error_type=type(exc).__name__)
            row["elapsed_ms"] = round((perf_counter() - started) * 1000)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            info = row.get("selector", {})
            print(json.dumps({"id": row["id"], "status": row["status"], "outcome": info.get("selection_outcome"),
                              "registered": row.get("registered"), "roles": row.get("roles"),
                              "gold": row.get("gold_registered"), "required": row["required"],
                              "usage": info.get("total_tokens"), "ms": info.get("duration_ms"),
                              "error": row.get("error_type")}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-env", type=Path, required=True)
    parser.add_argument("--platform-url", default="http://127.0.0.1:8093/mcp")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--broad-repeats", type=int, default=3)
    parser.add_argument("--broad-only", action="store_true")
    parser.add_argument("--case-id", action="append", default=[])
    asyncio.run(evaluate(parser.parse_args()))


if __name__ == "__main__":
    main()

"""Paired dynamic-Tool benchmark: real Agent/model, one isolated fixture MCP."""
from __future__ import annotations
import argparse
import asyncio
from collections import Counter
from dataclasses import replace
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import time
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "agent_eval/cases/dynamic_akshare/cases_v1.jsonl"
CATALOG = ROOT / "services/investment-data-platform/app/providers/catalog.json"


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]


def catalog():
    return {row["name"]: row for row in json.loads(CATALOG.read_text("utf-8"))["interfaces"]}


def dump(row):
    return json.dumps(row, ensure_ascii=False, default=str)


def serve(args):
    # Run with the data platform's venv/PYTHONPATH. Only the upstream fixture
    # and cold-cache behavior are injected here, never in the Agent process.
    import pandas as pd
    import uvicorn
    from app import data
    from app.server import build_app
    from app.data_contract import assess

    wanted = {}
    for case in read_jsonl(args.cases):
        for item in case["want"]:
            n = item["name"]
            if n in wanted and item != wanted[n]:
                raise ValueError(f"Conflicting fixtures for {n}")
            wanted[n] = item
    schemas = catalog()
    # Both arms always get the same cold cache state, including when interleaved.
    data.Cache.get = lambda *a: None
    data.Cache.put = lambda *a: None

    class FixtureProvider:
        def prepare(self, entry, params):
            spec = wanted.get(entry["name"])
            if not spec:
                raise data.DataError("FIXTURE_NOT_FOUND", "No frozen row for this interface")
            known = {p["name"]: p for p in entry["parameters"]}
            if set(params) - known.keys():
                raise data.DataError("INVALID_ARGUMENTS", "Unexpected parameter")
            effective = {k: p["default"] for k, p in known.items() if p["default_known"]}
            effective.update(params)
            if any(effective.get(key) != value for key, value in spec["params"].items()):
                raise data.DataError("FIXTURE_SCOPE_MISMATCH", "No frozen row for these identifiers or periods")
            cols = {f["name"]: None for f in entry["response_fields"]}
            cols.update(spec["labels"])
            cols[spec["field"]] = spec["value"]
            shape = pd.DataFrame([cols])
            assess(entry, shape, effective)  # validate shape can traverse the production contract
            return lambda **_: shape.copy(), params, effective

    assert len(wanted) == 28 and set(wanted) <= schemas.keys()
    uvicorn.run(build_app(args.root, provider=FixtureProvider()), host="127.0.0.1", port=args.port,
                workers=1, access_log=False)


NUMBERS = re.compile(r"(?<![\d.])[+-]?\d+(?:\.\d+)?(?![\d.])")
SEP = re.compile(r"[\u3002\uff1b;\n]+|(?<!\d)\.(?=\s|$)")


def has_value(text, value):
    if isinstance(value, str):
        return value in text
    target = Decimal(str(value))
    try:
        return any(Decimal(num) == target for num in NUMBERS.findall(text.replace(",", "")))
    except InvalidOperation:
        return False


def selected_interface(call):
    name = call.get("tool", "")
    if name == "mcp__investment_data__get_data":
        return call.get("args", {}).get("name"), call.get("args", {}).get("params", {})
    return name, call.get("args", {})


def score(case, result, tool_starts, rounds):
    from packages.citations import CITATION_RE, mask_code
    from agent_service.tools.akshare.catalog import load_definitions
    direct = {d.name: d for d in load_definitions()}
    active = {n for round_ in rounds for n in round_["tool_names"]}
    groups = {direct[n].group for n in active.intersection(direct)}
    sources = {}
    for ev in result.evidences:
        name = ev.get("source_interface")
        if name and not ev.get("empty_result") and (ev_id := ev.get("citation_id") or ev.get("id")):
            sources.setdefault(name, []).append(str(ev_id))
    text = mask_code(result.answer or "")
    exact_citations = CITATION_RE.findall(text)
    diag = []
    for w in case["want"]:
        matched = [row for row in result.tool_audits if selected_interface(row)[0] == w["name"]]
        defaults = {k: item.get("default") for k, item in direct[w["name"]].parameters_schema()["properties"].items() if "default" in item}
        params = any(all((defaults | selected_interface(row)[1]).get(k) == v for k, v in w["params"].items()) for row in matched)
        succeeded = any(row.get("status") == "ok" for row in matched)
        evidence = sources.get(w["name"], [])
        cited = any(
            has_value(clause, w["value"]) and bool(set(CITATION_RE.findall(clause)).intersection(evidence))
            for clause in SEP.split(text)
        )
        diag.append({
            "interface": w["name"], "group": direct[w["name"]].group,
            "group_active": direct[w["name"]].group in groups, "interface_offered": w["name"] in active, "selected": bool(matched),
            "selected_direct": any(row["tool"] == w["name"] for row in matched),
            "parameters_correct": params, "successful": succeeded, "evidence_ids": evidence,
            "value_correct": has_value(text, w["value"]), "cited_with_value": cited,
        })

    searched = [row for row in result.tool_audits if row.get("tool", "").endswith("__search_interfaces")]
    described = [row for row in result.tool_audits if row.get("tool", "").endswith("__describe_interface")]
    first_successful_direct = next((i for i,r in enumerate(result.tool_audits) if r.get("tool") in direct
                                   and r.get("status") == "ok"), None)
    redundant_discoveries = sum(i > first_successful_direct for i,r in enumerate(result.tool_audits)
        if first_successful_direct is not None and r.get("tool", "").endswith(("__search_interfaces","__describe_interface")))
    fallback_calls = [row for row in result.tool_audits if row.get("tool", "") == "mcp__investment_data__get_data"]
    # A compatibility call when the exact same desired direct interface was offered in a prior model request.
    incorrect_fallback = sum(selected_interface(row)[0] in active for row in fallback_calls)
    totals = Counter(tool_starts)
    return {
        "status": result.status, "answer": result.answer, "facts": diag, "citation_ids": exact_citations,
        "calculation_checks": result.meta.get("verify",{}).get("calculation_checks", []),
        "tool_functions": tool_starts, "tool_count": len(tool_starts), "reset_calls": totals["reset_tools"],
        "search_calls": len(searched), "describe_calls": len(described),
        "post_direct_discovery_calls": redundant_discoveries,
        "fallback_calls": len(fallback_calls), "fallback_interface_also_offered": incorrect_fallback,
        "audits": [{"tool": row.get("tool"), "args": row.get("args"), "status": row.get("status"),
                    "error_code": row.get("error_code"), "latency_ms": row.get("latency_ms")}
                   for row in result.tool_audits],
        "activation": result.meta.get("dynamic_tool_groups"), "rounds": rounds,
        "model_rounds": len(rounds), "input_tokens": result.usage.get("prompt_tokens") or None,
        "output_tokens": result.usage.get("completion_tokens") or None,
        "total_tokens": result.usage.get("total_tokens") or None, "elapsed_ms": result.elapsed_ms,
        "answer_score": 100 * sum(d["value_correct"] for d in diag) / len(diag),
    }


async def evaluate(args):
    for line in args.model_env.read_text("utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and re.fullmatch(r"LLM_[A-Z_]+", key.strip()):
            os.environ[key.strip()] = value.strip().strip(chr(34) + chr(39))
    os.environ.update({
        "INVESTMENT_DATA_MCP_ENABLED": "true",
        "INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED": str(args.arm == "treatment").lower(),
        "INVESTMENT_DATA_MCP_URL": f"http://127.0.0.1:{args.port}/mcp",
        "INVESTMENT_DATA_MCP_TOKEN": "", "AKTOOLS_MCP_ENABLED": "false", "WEB_SEARCH_ENABLED": "false",
        "OBSERVABILITY_ENABLED": "false", "MEMORY_SERVICE_URL": "",
    })
    from agent_service.agents.agentscope_runtime import AgentScopeRunner

    cases = read_jsonl(args.cases)
    if args.limit:
        cases = cases[:args.limit]
    already = {row["id"] for row in read_jsonl(args.out)} if args.out.exists() else set()
    if already and not args.resume:
        raise ValueError("Output already contains rows; resume explicitly")
    limit = asyncio.Semaphore(args.jobs)
    output = asyncio.Lock()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    async def one(case):
        if case["id"] in already:
            return
        async with limit:
            start = time.monotonic()
            row = {"id": case["id"], "arm": args.arm, "mode": case["mode"], "commit": sha, "group": case["group"]}
            maker = AgentScopeRunner()
            maker.settings = replace(maker.settings, memory_service_url="", user_profile_enabled=False)
            if not maker.settings.llm_api_key:
                raise RuntimeError("Configured real model credentials not available")
            real_model = maker._model()
            original = real_model._call_api
            rounds = []

            async def measured(model_name, messages, tools=None, tool_choice=None, **kwargs):
                schemas = tools or []
                rounds.append({
                    "tool_names": [s.get("function", {}).get("name") or s.get("name") for s in schemas],
                    "schema_count": len(schemas),
                    "schema_bytes": len(dump(schemas).encode("utf-8")),
                    "schema_tokens": None, "schema_token_status": "unavailable",
                })
                return await original(model_name, messages, tools=tools, tool_choice=tool_choice, **kwargs)

            object.__setattr__(real_model, "_call_api", measured)
            maker._model = lambda: real_model
            run = SimpleNamespace(question=case["question"], run_type="chat", conversation_id=uuid4(),
                                   message_id=uuid4(), request_id=uuid4(), run_id=uuid4(), user_id=uuid4())
            chat = SimpleNamespace(scope_messages=lambda: [], history_source="benchmark",
                                   history_complete=True, history_pages=0, recent_turns=[])
            delivered, calls = [], []

            async def deliver(result):
                delivered.append(result)
                return False

            try:
                async with asyncio.timeout(args.timeout):
                    async for event, payload in maker.stream(run, chat=chat, deliver_result=deliver):
                        if event == "tool_start":
                            calls.append(payload["tool"])
                row.update(score(case, delivered[-1], calls, rounds))
                row["model"] = maker.settings.llm_model
            except Exception as exc:
                row.update(status="benchmark_error", error_type=type(exc).__name__, elapsed_ms=round((time.monotonic()-start)*1000),
                           rounds=rounds, model_rounds=len(rounds), tool_functions=calls)
            async with output:
                with args.out.open("a", encoding="utf-8") as handle:
                    handle.write(dump(row) + "\n")
                print(row["id"], row["arm"], row["status"], row.get("answer_score"), flush=True)

    await asyncio.gather(*(one(case) for case in cases))


def summarize(args):
    expected = read_jsonl(args.cases)
    data = {arm: {row["id"]: row for row in read_jsonl(path)}
            for arm, path in (("baseline",args.baseline),("treatment",args.treatment))}
    paired = set(data["baseline"]).intersection(data["treatment"])
    groups = sorted({c["group"] for c in expected if isinstance(c["group"], str)})
    output = {"scheduled": len(expected), "paired": len(paired), "arms": {}, "groups": {}}

    def mean(rows, key):
        nums = [row[key] for row in rows if isinstance(row.get(key),(float,int))]
        return {"mean": statistics.mean(nums) if nums else None, "observed": len(nums)}

    def metrics(rows, expectations):
        rows = [dict(row, tool_count=row.get("tool_count", len(row.get("tool_functions", [])))) for row in rows]
        facts = [f for row in rows for f in row.get("facts", [])]
        audited = [a for row in rows for a in row.get("audits", [])]
        n = sum(len(c["want"]) for c in expectations)
        by_id = {row["id"]: row for row in rows}
        targets = [(target["name"], by_id[c["id"]].get("rounds") or [])
                   for c in expectations if c["id"] in by_id for target in c["want"]]
        stats = {
            "cases": len(rows), "facts_expected": n,
            "status": dict(Counter(row.get("status") for row in rows)),
            "group_active": sum(f["group_active"] for f in facts),
            "interface_selected": sum(f["selected"] for f in facts),
            "selected_direct": sum(f["selected_direct"] for f in facts),
            "parameters_correct": sum(f["parameters_correct"] for f in facts),
            "tool_success": sum(f["successful"] for f in facts),
            "audited_tool_calls": len(audited),
            "audited_tool_success": sum(a["status"] == "ok" for a in audited),
            "evidence_complete": sum(bool(f["evidence_ids"]) for f in facts),
            "answer_values_correct": sum(f["value_correct"] for f in facts),
            "cite_complete": sum(f["cited_with_value"] for f in facts),
            "strict_answer_eval": sum(f["value_correct"] and f["cited_with_value"] for f in facts),
            "answer_eval_numeric_score": 100*sum(f["value_correct"] for f in facts)/n if n else None,
            "interface_offered": sum(any(name in r.get("tool_names", []) for r in wire)
                                     for name, wire in targets),
            "interface_offered_on_first_request": sum(bool(wire and name in wire[0].get("tool_names", []))
                                                      for name, wire in targets),
            "tool_schema_bytes": mean(
                [{"value": sum(x["schema_bytes"] for x in r["rounds"])}
                 for r in rows if r.get("rounds") and all("schema_bytes" in x for x in r["rounds"])], "value"),
            "tool_schema_tokens_status": "unavailable",
            "per_request_schema_count": mean(
                [{"value": x["schema_count"]} for r in rows for x in r.get("rounds", []) if "schema_count" in x],
                "value"),
            "discovery_ms": mean(
                [{"value": e["elapsed_ms"]} for r in rows for e in (r.get("activation") or {}).get("discovery_events", [])],
                "value"),
            "discovery_candidates": mean(
                [{"value": e["candidate_count"]} for r in rows for e in (r.get("activation") or {}).get("discovery_events", [])],
                "value"),
            "schema_rounds": sum(len(r.get("rounds",[])) for r in rows),
        }
        timings = sorted(r["elapsed_ms"] for r in rows if r.get("elapsed_ms") is not None)
        if timings:
            stats.update(p50_ms=statistics.median(timings), p95_ms=timings[math.ceil(.95*len(timings))-1])
        for key in ("input_tokens","output_tokens","total_tokens","tool_count","model_rounds","reset_calls",
                    "search_calls","describe_calls","post_direct_discovery_calls","fallback_calls","fallback_interface_also_offered"):
            stats[key] = mean(rows,key)
        return stats

    for arm, rows in data.items():
        output["arms"][arm] = {
            "completed_attempts": len(rows),
            "missing": [c["id"] for c in expected if c["id"] not in rows],
            "paired_metrics": metrics([rows[c["id"]] for c in expected if c["id"] in paired],
                                      [c for c in expected if c["id"] in paired]),
            "failed_cases": [{"id": key,"status": r["status"],"error_type":r.get("error_type")}
                             for key,r in rows.items() if r["status"]!="done" or r.get("answer_score",0)<100
                             or not all(f["cited_with_value"] for f in r.get("facts",[]))],
        }
    for group in groups + ["cross_group"]:
        subset = [c for c in expected if c["id"] in paired and (c["group"]==group or
                  (group=="cross_group" and isinstance(c["group"],list)))]
        output["groups"][group] = {arm:metrics([rows[c["id"]] for c in subset],subset) for arm,rows in data.items()}
    complete_usage = [key for key in sorted(paired) if all(
        data[arm][key].get("total_tokens") is not None for arm in data
    )]
    output["complete_pair_usage"] = {"pairs": len(complete_usage), "arms": {
        arm: {metric: mean([rows[k] for k in complete_usage], metric)
              for metric in ("input_tokens", "output_tokens", "total_tokens", "elapsed_ms", "tool_count", "model_rounds")}
        for arm, rows in data.items()
    }}
    args.out.write_text(dump(output)+"\n",encoding="utf-8")
    print(dump({k:v for k,v in output.items() if k!="groups"}),flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("fixture")
    s.add_argument("--cases",type=Path,default=CASES)
    s.add_argument("--root",type=Path,required=True)
    s.add_argument("--port",type=int,default=18933)
    s.set_defaults(run=serve)
    r = sub.add_parser("run")
    r.add_argument("--cases",type=Path,default=CASES)
    r.add_argument("--out",type=Path,required=True)
    r.add_argument("--model-env",type=Path,required=True)
    r.add_argument("--arm",choices=("baseline","treatment"),required=True)
    r.add_argument("--timeout",type=float,default=90)
    r.add_argument("--jobs",type=int,choices=(1,2,3,4),default=2)
    r.add_argument("--port",type=int,default=18933)
    r.add_argument("--limit",type=int,default=0)
    r.add_argument("--resume",action="store_true")
    r.set_defaults(run=lambda args: asyncio.run(evaluate(args)))
    s = sub.add_parser("summarize")
    for arg in ("baseline","treatment","out"):
        s.add_argument(f"--{arg}",type=Path,required=True)
    s.add_argument("--cases",type=Path,default=CASES)
    s.set_defaults(run=summarize)
    args=p.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()

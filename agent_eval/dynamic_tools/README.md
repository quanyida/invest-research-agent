# Dynamic AKShare paired benchmark

## Protocol

- A fixed 30-task matrix: two tasks for each of the 14 groups (one exact interface, one inferred from the question), plus two cross-group tasks.
- Run both arms on the same AgentScopeRunner, model configuration, and isolated loopback copy of the production MCP server. The upstream provider returns synthetic frozen rows with pinned official column names. The fixture disables cache reads/writes in its own process; all requests have the same cold state. It never calls a live financial datasource. Non-fixture interfaces intentionally return a non-success code rather than inventing data.
- Baseline exposes the original 8 MCP tools. Treatment enables the dynamic setting. Other prompts, settings, model calls, Evidence collector, and Claim Checker use the exact same installed code and configuration. Do not run half the benchmark against a different checkout. Cases explicitly ask for a fact with a source in both arms, but never supply the expected value or citation ID. Tool exposure differences include group/fallback guidance.
- This replays public-stock prompts with synthetic test values, not live research claims. Endpoint accuracy uses a fixed target interface per data point; a plausible alternative is scored separately as a failed target selection (the fixture has one response per intended endpoint), not proof it is unsuitable in production. Dates, labels, and unit conventions in rows are illustrative.
- Claim/value scoring is deterministic exact normalized numeric / text matching against the fixture. Strict citation scoring requires a recognized final citation to the matching source on the same clause or row. Does not independently judge reasoning, prose, or convert units; Chinese digit grouping, English decimals, and qualified text can still be ambiguous. Benchmark Answer Eval refers to this same deterministic rubric, not a separate LLM judge or the historical offline suite.
- Group accuracy is N/A for baseline. Treatment calls can activate extra groups; expected group recall and per-request group inventories are separate. Fallback with the same direct interface visible anywhere in the run is a diagnostic, not automatic evidence of erroneous choice; also inspect the tool audit order.
- Schema token counts use AgentScope 2.0.12's documented JSON UTF-8 byte count divided by 4 with nearest-integer rounding. They are estimates and are not added on top of actual provider input counts. Provider token absence is null. Failed attempts are retained; they do not count as successful facts.

## Reproduce

From the repository root (PowerShell example; use the two installed repository environments):

```powershell
# Terminal 1: independent server; no credentials loaded here
$env:PYTHONPATH = "$PWD/services/investment-data-platform"
& $platformPython -m agent_eval.dynamic_tools.benchmark fixture --root "$env:TEMP/akshare-benchmark-fixture" --port 18934

# Terminals 2 and 3: choose --arm baseline or --arm treatment and a separate output file
$env:PYTHONPATH = "$PWD;$PWD/services/agent-service;$PWD/services/api-service"
& $agentPython -m agent_eval.dynamic_tools.benchmark run --arm baseline --model-env <local-env> --port 18934 --jobs 2 --timeout 90 --out <baseline.jsonl>
& $agentPython -m agent_eval.dynamic_tools.benchmark run --arm treatment --model-env <local-env> --port 18934 --jobs 2 --timeout 90 --out <treatment.jsonl>
& $agentPython -m agent_eval.dynamic_tools.benchmark summarize --baseline <baseline.jsonl> --treatment <treatment.jsonl> --out <summary.json>
```

Run output is append-only, with resume by case ID available for the same arm, code, configuration and corpus. Do not use resume across code changes. Limit parallelism on provider contention. The artifact is synthetic data with public securities identifiers, bounded tool-call arguments and a tool-name list, not credentials or complete system prompts.

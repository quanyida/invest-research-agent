# Dynamic AKShare paired benchmark

## Protocol

- A fixed 30-task matrix: two tasks for each of the 14 groups (one exact interface, one inferred from the question), plus two cross-group tasks.
- Run both arms on the same AgentScopeRunner, model configuration, and isolated loopback copy of the production MCP server. The upstream provider returns synthetic frozen rows with pinned official column names. The fixture disables cache reads/writes in its own process; all requests have the same cold state. It never calls a live financial datasource. Non-fixture interfaces intentionally return a non-success code rather than inventing data.
- Baseline exposes the original 8 MCP tools. Treatment enables the dynamic setting. Other prompts, settings, model calls, Evidence collector, and Claim Checker use the exact same installed code and configuration. Do not run half the benchmark against a different checkout. Cases explicitly ask for a fact with a source in both arms, but never supply the expected value or citation ID. Tool exposure differences include independent discovery and fallback guidance. Install the pinned Agent extra for treatment.
- This replays public-stock prompts with synthetic test values, not live research claims. Endpoint accuracy uses a fixed target interface per data point; a plausible alternative is scored separately as a failed target selection (the fixture has one response per intended endpoint), not proof it is unsuitable in production. Dates, labels, and unit conventions in rows are illustrative.
- Claim/value scoring is deterministic exact normalized numeric / text matching against the fixture. Strict citation scoring requires a recognized final citation to the matching source on the same clause or row. Does not independently judge reasoning, prose, or convert units; Chinese digit grouping, English decimals, and qualified text can still be ambiguous. Benchmark Answer Eval refers to this same deterministic rubric, not a separate LLM judge or the historical offline suite.
- Interface visibility is measured on the actual model wire; legacy group labels only summarize business categories. Fallback with the same direct interface visible anywhere in the run is a diagnostic, not automatic evidence of erroneous choice; also inspect the tool audit order.
- Serialized schema bytes and number of schemas are recorded separately from provider input/output tokens. The provider does not expose schema-only token usage, so it is marked unavailable; no byte-to-token conversion is used. Compare actual totals on complete-usage pairs as well as per-arm availability. Failed attempts are retained; they do not count as successful facts.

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

## Skill runtime paired evaluation (REQ-AGENT-038)

The legacy 30-question Gold and selector evaluator are **frozen** historical
protocols; run them against the pinned baseline rather than interpreting
runtime-only results as initial recall. The new matrix
`agent_eval/cases/dynamic_akshare/skill_workflow_v1.jsonl` contains 20 scored
user questions (5 each single/company/followup/cross-domain, 39 target facts).
It reuses historical fixture rows without altering their Gold and adds an
explicitly synthetic other-category row. The 5 context cases also execute a
real first Run and feed its actual completed answer through ChatContext;
a failed prior Run is counted as a failed case, never silently substituted.

Run the exact merged baseline `a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32`
and the candidate checkout with the same actual project .env and frozen
loopback platform, the latter using the existing evaluator provider.
Baseline uses the previously requested research-only coarse mode by default,
with actual Jev usage in the totals (use explicit mode if comparing other
previous configuration). All failures remain in denominators. Skill precision
and recall are defined by the official documented target endpoint groups,
not the retired custom 14 groups; baseline did not have nine domain Skills,
so these two baseline metrics are N/A. The rubric keeps original value and
same-clause citation assertions, and additionally checks original returned
scope/field/value. Skill activation, successful Evidence and endpoint
registration are separately counted. No LLM Judge is added.

```powershell
# Use a separate, isolated platform process and test cache; not production.
$env:PYTHONPATH = "$candidate/services/investment-data-platform"
& $platformPython "$candidate/agent_eval/dynamic_tools/skill_eval.py" fixture --checkout "$candidate" --root "$env:TEMP/akshare-skill-fixture" --port 19108

# Run in separate processes, configuration comes from the same private .env
# The optional trace port must point to an isolated local Trace Viewer, not the live store.
& $agentPython "$candidate/agent_eval/dynamic_tools/skill_eval.py" run --checkout "$baseline" --arm baseline --model-env "$projectEnv" --port 19108 --jobs 2 --out "$reportDir/baseline.jsonl" --trace-port 19109
& $agentPython "$candidate/agent_eval/dynamic_tools/skill_eval.py" run --checkout "$candidate" --arm skill --model-env "$projectEnv" --port 19108 --jobs 2 --out "$reportDir/skill.jsonl" --trace-port 19109
& $agentPython "$candidate/agent_eval/dynamic_tools/skill_eval.py" summarize "$reportDir/baseline.jsonl" "$reportDir/skill.jsonl" --out "$reportDir/paired-summary.json"
```

First run a small smoke (`--case-id K01 --case-id K11` with separate output files).
Only the actual provider model is called; no mock model/receipt replaces a
failed call. Fixture data is synthetic, not live market evidence or a claim of
financial accuracy. Benchmark outputs are append-only, preserve token usage
availability, actual timeline, Evidence and errors; don't commit private key
or full model prompt. An actual upstream data smoke is a separate verdict.

For optimized Skill candidates, each scored run additionally records `stage_payload_rounds` from the real model request, with content payload bytes for skill metadata/body, reference, discovery input/output, dynamic tool schema and financial results. Provider usage has no per-fragment split; do not estimate tokens from bytes. Keep raw evaluation paths separate and never overwrite earlier paired evidence.

# PR #56 review 5: Jev evidence-dimension scoring closure

Date: 2026-12-30 (UTC+08). Baseline: `33936ee5d58f0a13ae6629b6ae65dc8684d21c03`. Scope: official recall, Jev scoring, rank and native initial registration only. No Agent Loop, live financial data retrieval, answer generation, Evidence/Guard/Claim Checker, provider, catalog, database, runtime extension, thresholds, timeout, or production deployment changes.

## Actual root cause

- Real local question `综合绿的财报和相关机构研报分析下未来预期`: official search recalled six Eastmoney profit/balance/cash-flow statement variants. All were rejected by Jev (60.1–64.0 aggregate), not a transport failure. Initial independent tool count was zero. The loop subsequently registered ten via three runtime discoveries; only two were used.
- The Decisions branch did not use the chat-completion `PROMPT`. Each scoring question had only the short name of its rating dimension. Full-question coverage and uncertainty about a company alias, ticker or undocumented response fields could be reflected in low relevance. These are plausible mechanisms supported by controlled prompt interventions, not access to provider-internal reasoning.
- All six catalog entries have undeclared return-field lists. Missing metadata means unknown; it is not evidence that a statement has no fields, nor permission to assert field-level fit.
- `rank()` preserved at most one representative of the single broad need pool, then only distinct catalog categories. A financial-statement category is not an interchangeable evidence dimension.

## Implementation

`selector.py`: the four Decisions instructions evaluate the contribution to a requested component rather than the whole question. For comprehensive financial-report analysis only, the request exposes `state.requested_evidence_dimensions` (income/profit, balance sheet, cash flow). A clearly identified statement candidate is scored against the matching required evidence dimension. Unresolved ticker/period/field declarations are suitability uncertainty, not automatically a dataset-relevance mismatch; explicit incompatible market/dataset is still penalized. The conservative lexical broad-intent predicate does not expand a single-field/explicit-statement lookup. This adds no new LLM call or endpoint; all scores are genuine Jev 0–4 ratings normalized to 0–100, weights 40/30/20/10, combined score AND relevance >=70, same top-five and timeout 5s. Candidate scope and official contract remain unchanged.

Ranking first preserves the representatives of explicit need pools; only remaining slots in broad statement pools are available for uncovered independent statement roles. Role comes from existing catalog category/description, not an interface-name whitelist; an annual/report-period alternative within a role is not a new dimension. No missing role is manufactured, and no low-scoring candidate is promoted. Ordinary exact questions retain the original rank behavior. Existing technical-fallback behavior remains unchanged (including possible report/annual duplicates); a valid all-low output does not fall back.

`tests/test_financial_tool_selector.py`: cap 1/2/3/5, one per distinct report role, proof that combined and relevance thresholds remain binding, explicit need priority, precise question/field guards, actual official recall + native registration and Decisions payload checks. Existing tests are retained.

`agent_eval/dynamic_tools/jev_stage_eval.py`: reproducible read-only stage acceptance using existing fixed 30-case gold for comparison only, real official AKShare registry/search, actual configured Jev, native AgentScope Toolkit and live MCP tool discovery. No primary model or financial data query, evaluation database writes, or fake receipts. Output is append-only, separate from existing end-to-end reports. Run `python -m agent_eval.dynamic_tools.jev_stage_eval --model-env <local .env> --out <new JSONL>` with local read-only financial platform available; `--broad-only`, `--broad-repeats`, and repeatable `--case-id` isolate probes.

## Controlled experiments and iteration evidence

The first A/B comparison used the identical six candidate IDs, actual metadata projection, model, four dimensions, weights, threshold and query. Three repetitions each: original eligible 0/18, expanded component rubric 14/18; mean score 60.26 -> 72.32, coverage 46.17 -> 79.56, suitability 44.50 -> 62.67. Two mixed-candidate rounds eliminated unrelated interfaces and two precise-question rounds only qualified income-statement variants. All 14 requests succeeded. Mean original broad Jev usage 2,514 tokens; verbose rubric 4,050; no change to production at that time.

Subsequent end-to-end **Jev stage only**: lengthy instructions repeatedly timed out under the same 5s budget; compact instructions gave three broad successes with all roles, two timeouts. Two additional valid compact runs each missed one role. A broad supplementary rubric improved necessity but still gave one-role and all-low outputs. These batches are retained; none are counted as final acceptance. A separate actual direct endpoint diagnostic recovered a normal old response and a normal new response; subsequent old request timed out at 10s and a new response returned after 9.184s, demonstrating variability without changing the product deadline.

The final evidence-dimension request and scoring instructions were verified via direct production `select()` on identical candidates five consecutive normal runs: all three report-period interfaces selected, mean aggregate across all six candidates 92.37, mean relevance 98.0, necessity 89.83, coverage 96.47, suitability 69.27. Token usage 3,736 per broad request. This is not a fabricated fact check; evidence dimensions are the required dataset roles and individual fields remain unverified until actual retrieval. Mixed-candidate control added financial indicators, valuation, HK financial indicators, new-third-board registration and Beijing exchange quotes; only the three report roles selected, the latter three irrelevant scores 12.3/5.8/10.9. The narrow annual-revenue question qualified the two income-statement alternatives and selected one, no other report role.

## Final live Toolkit results

Five actual production-code runs of the original question: four normal Jev completions, all 4/4 registered exactly one tool in each income/balance/cash-flow role; 1/5 external request timeout and original technical fallback, still covered all three roles but via five registered candidates. No normal all-low fallback. Across five direct normal runs and four Toolkit normal runs, 9/9 independently scored selections contain all three roles; do not combine the two test layers into a claim of 100% service availability. Native Toolkit successful broad mean aggregate 92.32 (minimum 90.2), usage 3,736, normal median 2.85s; all-attempt median 2.85s, nearest-rank P95 5.013s including timeout. Compared with old 2,514 tokens, broad scoring cost +48.6%; network variability remains. In three of four normal Toolkit runs all three report-period variants were chosen, one chose annual balance rather than report-period because that was its legitimate score-ranked alternative.

| Attempt | Outcome | Registered |
|---|---|---|
| 1 | timeout / technical fallback | 5, 3 distinct roles |
| 2 | selected | cash flow report, profit report, balance report |
| 3 | selected | profit report, cash flow report, balance report |
| 4 | selected | cash flow report, profit report, balance annual |
| 5 | selected | profit report, cash flow report, balance report |

The original 30 questions do not match the broad-report predicate. Their compact Decisions payload and rank path are byte-for-byte unchanged by the final broad-specific calibration. Real native stage run: 30/30 completed; official recall 60/60, registered target needs 60/60. Normal Jev: 25 cases, 47/47 required targets; 5 technical timeouts (S11/S13/S19/S27/S29) still registered 13/13 via fallback. Independent retry (preserved separately) recovered S11/S13/S19/S29, 10/10 additional targets; S27 timed out again, 3/3 fallback; after the full suite its third production-budget attempt also timed out, 3/3 fallback. A separate direct production `select()` diagnostic with a 10s test-only deadline returned all three target IDs in 3.303s, 9,609 actual tokens; no live registration asserted for that diagnostic. Thus actual normal scores have been seen for all 60 target needs across initial/retry/diagnostic, but normal native registration is 57/60 across the initial and retries, and the first-pass result remains 47/60. No replacement of first-run results. Prior C4 30 full Agent runs and S18/S19 forced-gap evidence are unchanged. This stage does not execute financial tools or main LLM, so answer correctness, evidence satisfaction, unnecessary runtime discovery and end-to-end tokens are NOT newly measured. Selector-only usage for 25 known normal original cases averages 4,406.96; all-case P50 3.231s/P95 5.028s including timeout; normal P50 2.946s. No estimated usage for timeouts.

## Evidence files

- `review5-jev-ab.jsonl`: first 14 real raw comparisons (verbose candidate rubric vs baseline).
- `review5-jev-precheck-long.jsonl`, `review5-jev-precheck-long2.jsonl`: precheck and interrupted six-run attempt, including technical failures.
- `review5-jev-precheck-compact.jsonl`, `review5-jev-final.jsonl`, `review5-jev-retry.jsonl`: compact rubric, original 30+5 broad and independent retries; broad-only rubric refined afterward, ordinary cases unchanged.
- `review5-jev-calibrated.jsonl`: unsuccessful intermediate broad rubric, retained.
- `review5-jev-role-probe.jsonl`: actual direct final role-based score experiment, including mixed/narrow controls.
- `review5-jev-role-final.jsonl`: five final actual native Toolkit runs.
- `review5-jev-S27-last.jsonl`, `review5-jev-S27-diagnostic.jsonl`: third production-budget timeout and successful isolated direct score diagnostic, separately retained.

## Limits / unchanged boundaries

- Broad financial-report recognition is conservative lexical logic, not general intent parsing or guarantee that all relevant data can be obtained. It does not expand unknown roles or narrow fact questions. The six-candidate official recall in the original trace still does not recall financial ratios or valuation interfaces; this PR fixes the Jev-stage weakness only.
- 70 score and 70 relevance thresholds preserved. No unconditional top-K fallback for valid low scores; no changes to AKShare search, 392 catalog, governance, runtime discovery, production environment, or answer scoring.
- Jev service timing is external; a timeout remains a technical failure. All raw unsuccessful iterations are retained.

Full Windows + isolated PostgreSQL 16 regression: **1,241 passed, 1 existing warning in 174.25 seconds**. The pre-calibration targeted suite passed 79; the final full suite includes the additional narrow-scope and role-calibration assertions. The isolated database instance was stopped afterward; the existing business instance and live PR #56 runtime were not restarted.

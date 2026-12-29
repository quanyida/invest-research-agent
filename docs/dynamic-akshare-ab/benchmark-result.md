# Dynamic AKShare paired trial

- Cases: 30 per arm, 30 pairs; 14 groups plus two cross-group cases, 32 target data points per arm.
- Real model: DeepSeek V4.1 Flash 1214, temperature 0.6, max output 8,192, thinking on, model deadline 45s, per-tool deadline 30s, context 278,528. Per-case cap 90s, at most 2 concurrent cases per arm.
- Same pinned 392-interface catalog and isolated production MCP app; synthetic frozen provider, forced cold cache for both arms; web, memory and old AKTools disabled. AgentScopeRunner and Evidence/Guard/Claim Checker execute normally; no deployed API, Worker or order service was exercised by this benchmark.
- Answer Eval here is exact, deterministic fixture value matching and same-clause evidence ID attachment, not the separate historical Answer Eval or an LLM judge. Sparse rows may leave non-target fields null. Unrecorded alternative interfaces intentionally return a fixture error, not evidence of production unavailability. A timeout counts as a failed target, not a complete answer.
- Case rows and outcome diagnostics: [baseline](baseline.jsonl), [treatment](treatment.jsonl), [machine-readable summary](summary.json). Schema counts/estimates are distinct from provider usage. Timings include failed/time-limited attempts. Provider usage is unavailable where not returned or where a timed-out run did not finalize.
- Normalized case-set SHA-256: `447757e0905a6fc3a636888c24b36edba1ec789b332749ee824ddce9081de08c`.

| Metric | Baseline (8 MCP) | Treatment (dynamic) |
|---|---:|---:|
| Expected interface selected | 28/32 | 26/32 |
| Exact direct function selected | 0/32 | 19/32 |
| Expected parameters matched | 28/32 | 26/32 |
| Target query successful | 28/32 | 26/32 |
| Target evidence present | 28/32 | 26/32 |
| Fixture value correct (Answer Eval) | 27/32 | 26/32 |
| Correct citation attached to target value | 24/32 | 24/32 |
| Answer Eval strict (correct value + matching citation) | 24/32 | 24/32 |
| Expected group exposed | N/A | 19/32 |
| Audited tools successful (completed audits only) | 104/117 | 65/85 |
| Actual tools per attempt | 6.03 (n=30) | 5.57 (n=30) |
| Model requests per attempt | 5.50 (n=30) | 5.70 (n=30) |
| Native group resets | 0.00 (n=27) | 1.35 (n=26) |
| search_interfaces | 1.37 (n=27) | 0.69 (n=26) |
| describe_interface | 1.26 (n=27) | 0.65 (n=26) |
| Discovery after earlier direct success | 0.00 (n=27) | 0.04 (n=26) |
| Legacy generic get_data | 1.70 (n=27) | 0.27 (n=26) |
| Generic plus same direct exposed in same run | 0.00 (n=27) | 0.00 (n=26) |
| Tool-schema tokens / attempt (UTF-8 estimate) | 9,663.50 (n=30) | 36,113.20 (n=30) |
| Provider input tokens / attempt | 25,137.74 (n=27) | 42,477.35 (n=26) |
| Provider output tokens / attempt | 1,084.74 (n=27) | 1,072.65 (n=26) |
| Provider total tokens / attempt | 26,222.48 (n=27) | 43,550.00 (n=26) |
| p50_ms | 20,686.50 | 24,898.00 |
| p95_ms | 90,015.00 | 90,016.00 |

### Interpretation

The fixture trial does not demonstrate lower overall cost. Treatment called fewer tools, but made slightly more model requests, sent wider schemas, used more available provider tokens, and had a worse median. Baseline timed out on D02, D14, D29; treatment timed out on D01, D28, D29, D30. In particular, the live model did not finish either cross-group case in treatment at the fixed deadline; native group functionality is tested separately.

Exact-score sensitivity: D15 baseline expressed the same official fixture date as "2022" + Chinese year/month/day units (April 17, 2022) rather than "2022-04-17", with the correct E1-3 citation on the same sentence. Manual semantic review therefore adds one correct value and one correctly cited target to baseline (28/32 and 25/32), without rewriting the recorded exact-match metrics. Group exposure/direct selection in the summary only awards finalized target records; the per-round lists retain exposure observed before a timeout.

## Groups

Cell metrics: expected interface / expected params / successful target / evidence / correct value / cited target. Denominator is target points, not total calls.

| Group | Target points per arm | Baseline | Treatment | Treatment group exposed |
|---|---:|---:|---:|---:|
| stock_announcement | 2 | 2 / 2 / 2 / 2 / 1 / 1 | 2 / 2 / 2 / 2 / 2 / 2 | 1/2 |
| stock_board | 2 | 1 / 1 / 1 / 1 / 1 / 1 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| stock_company | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 0/2 |
| stock_financial_indicator | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| stock_financial_statement | 2 | 2 / 2 / 2 / 2 / 2 / 1 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| stock_flow | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 1 | 2/2 |
| stock_holder | 2 | 2 / 2 / 2 / 2 / 2 / 1 | 2 / 2 / 2 / 2 / 2 / 1 | 2/2 |
| stock_issuance | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| stock_market_events | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 0/2 |
| stock_market_statistics | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 1/2 |
| stock_other | 2 | 2 / 2 / 2 / 2 / 2 / 1 | 1 / 1 / 1 / 1 / 1 / 1 | 0/2 |
| stock_quote | 2 | 1 / 1 / 1 / 1 / 1 / 1 | 1 / 1 / 1 / 1 / 1 / 1 | 1/2 |
| stock_research | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| stock_valuation | 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 / 2 / 2 | 2/2 |
| cross_group | 4 | 2 / 2 / 2 / 2 / 2 / 2 | 0 / 0 / 0 / 0 / 0 / 0 | 0/4 |

## Case-level failures

### baseline
- D02: benchmark_error / TimeoutError; unfinalized
- D03: done; stock_zcfz_em: interface=True, params=True, value=True, citation=False
- D11: done; stock_zh_a_gbjg_em: interface=True, params=True, value=True, citation=False; audit errors: INVESTMENT_DATA_UPSTREAM_ERROR
- D14: benchmark_error / TimeoutError; unfinalized
- D15: done; stock_yysj_em: interface=True, params=True, value=False, citation=False
- D27: done; stock_board_concept_summary_ths: interface=True, params=True, value=True, citation=False
- D29: benchmark_error / TimeoutError; unfinalized

### treatment
- D01: benchmark_error / TimeoutError; unfinalized
- D09: done; stock_hsgt_hist_em: interface=True, params=True, value=True, citation=False
- D12: done; stock_hsgt_stock_statistics_em: interface=True, params=True, value=True, citation=False
- D28: benchmark_error / TimeoutError; unfinalized
- D29: benchmark_error / TimeoutError; unfinalized
- D30: benchmark_error / TimeoutError; unfinalized

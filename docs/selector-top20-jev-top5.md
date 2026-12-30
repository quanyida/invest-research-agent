# PR #56 — AKShare Top 20 / Jev Top 5

## 中文结论

90 次真实模型运行已完成。目标 C 组比 A 的严格答题通过率提升 24/30 → 26/30，Evidence 完整率均为 57/60。初始化平均 6 → 1.97 个接口；每次最多 5，重复注册 0。真实 Jev 平均 2.49s、10,071.76 Token，P95 4.12s、10,552 Token；29/30 次耗时 ≤5s，12/29 次真实 Token ≤10K。相比上一轮全目录评分约 224,316 Token/次下降 95.5%，但 10K 目标**未完全达标**。23 道三组均完整且有真实 Usage 的同题比较，C 总 Token 均值 33,315 vs A 21,819，增加约 52.7%，没有证明端到端 Token 节省。C 必要工具缺口补齐 10/12（83.3%），低于 A 15/16，未达到 100%。结论：保留 Draft、默认关闭；暂不建议合并。

## Source and architecture

Base main: `df48a9b13614050acfeac839cda0cbb100a0fcd3`. Work on existing `feature/llm-financial-tool-selector` only; no main modification or deployment.

- Previous: all 392 catalog entries → TypeSafe Decisions 4 × 392 scores → up to 10 registered tools. The historical full-catalog experiment remains in [typesafe-decisions-validation.md](typesafe-decisions-validation.md).
- New: AKShare official search → current immutable official registry intersection → at most 20 distinct ranked candidates → Jev four-dimensional scores → deterministic weighted ranking/duplication/coverage and threshold → at most 5 tools → cached official contract membership check and native Toolkit.add_tool() → real AgentScope ReAct. Runtime discover_financial_tools retains the existing search/extension cap and does not invoke Jev.
- AKShare pinned 1.21.1 local installed source, registry.py: `search(query: str, limit: int = 20, category: Optional[str] = None, documented_only: bool = False) -> pandas.DataFrame`. Verified columns: 接口名, 类目, 描述, 有无文档, 匹配分. Raw official match scores are not percentages (may exceed 100). Existing discover() combines exact endpoint, clause, full query, relative score thresholds and category diversity; implementation unchanged. Top20 is a cap, never supplemented from outside returned relevant pools; broad official keyword recall can still contain false positives, which Jev filters. Record best native matching score per candidate plus actual recall order, not a synthesized probability.
- Official registry is built/cached from the 392 pinned catalog functions and validates actual signature, parameter types, names, defaults and enumerations. 386 are eligible, 6 rejected. This check runs before recall to exclude unusable interfaces; recheck chosen names against the same immutable contract mapping after ranking, without repeating expensive official introspection per Run. No arbitrary model-generated schema, provider, implementation, version or API changes.
- Jev native gateway remains POST existing base URL + /decisions with existing API KEY and `typesafe/jev-latest`. Typed Score returns ordered 0–4 rubric position, mapped to integer 0–100 using round(score × 25). Provider-specific JSON answers are strictly verified, then locally calculated weighted score (4R + 3N + 2C + S)/10. Minimum relevance and composite score default 70. No free-form explanation or hidden reasoning required; reasons are deterministic exclusions, not fabrications. Docs: [Jev provider](https://lean.shengsuanyun.com/apidocs/api/decisions/jev-api), [TypeSafe](https://docs.typesafe.ai/introduction/quickstart.md).
- Remote payload has precisely the five candidate fields (name, description, category, parameters_summary, return_fields). Description preview max120 chars, parameter descriptions max32, at most16 actual returned field names (question-mentioned field names promoted), full Catalog fields are kept locally for duplicate detection. Never transmits whole schemas or code. Current question and at most three recent user questions clarify scope; raw messages are not traced. Model receives only the recalled verified candidates. No whole-catalog scoring or padding. One request with at most80 typed questions; malformed complete response may be retried once within total deadline. Timeout default5s, maximum initial registration hard cap5, candidate cap20; selector remains opt-in.
- Fallback for missing/invalid response, timeout, zero eligible scores or invalid selection uses the same already verified official search candidates in original recall order, at most five. No extra search/bypass. Dynamic extensions continue using original per-Run limits and no repeated registration.
- Trace: root invest_run → tool_discovery (phase initial) → akshare_search, jev_selector, tool_deduplication, official_contract_validation and dynamic_tool_registration; invoke_agent sibling contains actual model/tool calls. During runtime discovery the phase is extension, under native tool tracing, no Jev call. Trace sanitized before async export, plus receiver validation; candidate names/rank/score are checked, no raw prompt/question/history, API Key, full schema or data. Search question length and existing root tags are the privacy-safe summary. Selection span reports model selection, actual successful registration is measured in its separate span. Real status and genuine tokens only. Tiny spans may share Windows clock granularity.

## Real UI evidence

[Actual Jev screenshot](selector-eval/selector-top20-jev-trace.png) and [actual search screenshot](selector-eval/selector-top20-search-trace.png). [Sanitized stored Trace](selector-eval/top20-trace-example.json), Trace ID 9d21739f2affd110cbccac9afc1a02df. Actual search 20 candidates in 228.51ms; first `stock_sy_profile_em`, native matching score 103.2. Jev 20 × 4, one request, 7,971 input + 1,244 output = **9,215 total**, 1,958.51ms, no fallback. Weighted result **99.4** (100/100/97/100). Other top scores 25.7, 23.7, 23.2, 19.2; all below threshold, only one selected/registered, 0 duplicates, 0 contract failures. This is an observed example, not a guarantee for every query. Native calls, LLM spans, measured status shown in same tree. [Runtime extension screenshot](selector-eval/selector-top20-runtime-extension.png) and [stored extension Trace](selector-eval/top20-trace-extension.json), ID 4c1c339a7e010789507fd666df7f8959: native execute_tool discover_financial_tools → tool_discovery phase=extension → akshare_search and dynamic_tool_registration; no second Jev call. The enclosing Trace has an unrelated failed call, not an extension failure.


## 30 cases × 3 live model arms (all 90 attempts)

Actual AgentScope 2.0.12 loop and the configured DeepSeek model; fixed synthetic stock facts via a real isolated HTTP MCP platform, no Mock LLM, same case/fixture and evidence rules. Agent run timeout 120s. A: existing keyword top6 + runtime expansion; B: candidate20 → Jev top5, extension disabled; C: same as B plus original runtime discovery. Evaluator requires expected value and a matching citation to the successful exact interface/parameters. Missing records are not passes. B/C fallback included in intention-to-treat, separately counted. These cases include explicit interface names and short combined market/sector questions; not a generalization to unrestricted deep research. Runs overlap on one Windows host (A concurrency 2, B/C 1 each); latency and timeouts are observed measurements, not a controlled isolated performance guarantee. Two independent setup preflights used 10,139 selector tokens each (2.917s and 1.945s), excluded from per-case averages; every actual B/C Run independently calls Jev. Missing true Usage is excluded, not estimated. Selector timeout may still consume billed tokens unknown to the caller.

| Metric | A | B | C |
|---|---:|---:|---:|
| Completed Run | 29/30 | 27/30 | 29/30 |
| Strict answer pass | 24/30 (80.0%) | 19/30 (63.3%) | 26/30 (86.7%) |
| Initial target coverage | 44/60 (73.3%) | 48/60 (80.0%) | 48/60 (80.0%) |
| Missing-target schema recall | 15/16 (93.8%) | 0/12 (0.0%) | 10/12 (83.3%) |
| Evidence completeness | 57/60 (95.0%) | 41/60 (68.3%) | 57/60 (95.0%) |
| Runtime discover calls | 15 | 0 | 15 |
| Duplicated registrations | 0/240 (0.0%) | 0/59 (0.0%) | 0/116 (0.0%) |
| Initial registered mean / max | 6 / 6 | 1.97 / 5 | 1.97 / 5 |
| Jev successful selection | 0/30 | 29/30 | 29/30 |
| Jev fallback | 0 | 1 | 1 |
| Initial official search mean ms | 454.36 (n=30) | 375.71 (n=30) | 378.42 (n=30) |
| Selector mean seconds (observed) | - | 2.59 (n=30) | 2.49 (n=30) |
| Selector <=5s | 0/0 | 29/30 | 29/30 |
| Selector <=10K tokens | - | 11/29 | 12/29 |
| Main Agent mean tokens | 29437.38 (n=29) | 21172.33 (n=27) | 29000.10 (n=29) |
| Selector mean tokens | 0.00 (n=29) | 10082.69 (n=29) | 10071.76 (n=29) |
| Total mean tokens (observed) | 29437.38 (n=29) | 31523.27 (n=26) | 39678.32 (n=28) |
| First actual data mean seconds | 5.23 (n=30) | 7.69 (n=29) | 9.63 (n=30) |
| End-to-end P50 / P95 seconds | 12.23 / 56.45 | 15.62 / 120.05 | 18.86 / 96.94 |

Matched completed cases with true total usage in all arms: 23/30, mean total tokens A/B/C = 21818.91/28893.96/33315.39. No billing claim; differing model prices are not inferred from token count.

Fallback/error diagnostics: A: {}; run error {'TimeoutError': 1}; B: {'timeout': 1}; run error {'TimeoutError': 3}; C: {'timeout': 1}; run error {'TimeoutError': 1}.

Scenario strict pass: A: {'single': [7, 10], 'company': [9, 10], 'comparison': [4, 5], 'complex': [4, 5]}; B: {'single': [10, 10], 'company': [4, 10], 'comparison': [5, 5], 'complex': [0, 5]}; C: {'single': [8, 10], 'company': [8, 10], 'comparison': [5, 5], 'complex': [5, 5]}.

| Case | A strict / status | B strict / status / selector tokens | C strict / status / selector tokens |
|---|---|---|---|
| S01 | FAIL / done | PASS / done / 10434 | FAIL / benchmark_error / 10434 |
| S02 | FAIL / done | PASS / done / 10139 | PASS / done / unavailable (fallback) |
| S03 | FAIL / done | PASS / done / 9611 | PASS / done / 9611 |
| S04 | PASS / done | PASS / done / 9215 | PASS / done / 9215 |
| S05 | PASS / done | PASS / done / 9899 | PASS / done / 9899 |
| S06 | PASS / done | PASS / done / 10238 | PASS / done / 10238 |
| S07 | PASS / done | PASS / done / unavailable (fallback) | FAIL / done / 9822 |
| S08 | PASS / done | PASS / done / 9338 | PASS / done / 9338 |
| S09 | PASS / done | PASS / done / 10144 | PASS / done / 10144 |
| S10 | PASS / done | PASS / done / 10301 | PASS / done / 10301 |
| S11 | PASS / done | PASS / done / 10484 | PASS / done / 10484 |
| S12 | PASS / done | FAIL / done / 10276 | PASS / done / 10276 |
| S13 | PASS / done | PASS / done / 9758 | PASS / done / 9758 |
| S14 | PASS / done | FAIL / done / 10479 | PASS / done / 10479 |
| S15 | FAIL / done | PASS / done / 10209 | PASS / done / 10209 |
| S16 | PASS / done | PASS / done / 9620 | PASS / done / 9620 |
| S17 | PASS / done | FAIL / benchmark_error / 10552 | PASS / done / 10552 |
| S18 | PASS / done | FAIL / done / 10358 | FAIL / done / 10358 |
| S19 | PASS / done | FAIL / done / 9642 | FAIL / done / 9642 |
| S20 | PASS / done | FAIL / benchmark_error / 10669 | PASS / done / 10669 |
| S21 | FAIL / benchmark_error | PASS / done / 10434 | PASS / done / 10434 |
| S22 | PASS / done | PASS / done / 10443 | PASS / done / 10443 |
| S23 | PASS / done | PASS / done / 10513 | PASS / done / 10513 |
| S24 | PASS / done | PASS / done / 10406 | PASS / done / 10406 |
| S25 | PASS / done | PASS / done / 10428 | PASS / done / 10428 |
| S26 | PASS / done | FAIL / done / 9513 | PASS / done / 9513 |
| S27 | PASS / done | FAIL / done / 10043 | PASS / done / 10043 |
| S28 | FAIL / done | FAIL / done / 9379 | PASS / done / 9379 |
| S29 | PASS / done | FAIL / done / 9978 | PASS / done / 9978 |
| S30 | PASS / done | FAIL / benchmark_error / 9895 | PASS / done / 9895 |

Raw [A](selector-eval/top20-A.jsonl), [B](selector-eval/top20-B.jsonl), [C](selector-eval/top20-C.jsonl), [computed metrics](selector-eval/top20-abc-summary.json). All earlier evidence files preserved.

## Acceptance

C strict vs A: 26/30 vs 24/30. Evidence C vs A: 57/60 vs 57/60. Necessary missing-target recall C: 10/12. Initial maximum C: 5. Selector results and latency goals are shown with actual denominators; do not claim a gate passed if numbers fall short. The feature stays opt-in, not merged or deployed.


## Failure attribution and follow-up (actual data)

- C S18/S19: explicit target was stock_sy_jz_em, individual goodwill impairment details. It was absent from the original Top20 in both cases, not rejected by Jev. The selector instead selected stock_sy_yq_em (goodwill impairment *forecast*). S18 called that irrelevant endpoint twice (bad_request) and did not expand. S19 expanded for stock_jgdy_tj_em (successful), still retried stock_sy_yq_em and never offered stock_sy_jz_em. Local direct AKShare 1.21.1 query “个股商誉减值明细” returned correct stock_sy_jz_em first, raw score 35.1 vs stock_sy_em 15.8 and stock_sy_yq_em 15.3; existing discover() returned the correct first result. Thus the actual gap lies in multi-requirement recall/targeted rediscovery, not interface availability or solely the Jev threshold. Next smallest change: separate explicit data requirements from answer-format phrases and give each a bounded official-search pool; use the existing error/discovery guidance to encourage alternate endpoint specifically on a missing required dimension. Do not hardcode these test questions, change official library or lower grading criteria. Not implemented in this round; rerun the same held-out cases after improvement.
- C S01 timed out after multiple successful exact stock_zh_a_hist_em queries interleaved with invalid fixture scopes and reset_tools/fallback queries; the initial target was selected with score 99.5. This is not a selector failure; fixed fixture scope and model behavior are confounded. B S17/S20/S30 and A S21 timed out at 120s; retained. C S02 and B S07 Jev timeout fell back to verified keyword candidates, actual Usage unavailable for timed-out call. No false zero or fake retry.
- Example C S13 genuine Jev weighted Top5 operation returned four tools (not padded): stock_lrb_em 82.9, stock_sy_jz_em 78.1, stock_profit_sheet_by_quarterly_em 72.9, stock_profit_sheet_by_report_em 72.6. All four were actually registered, 9,758 tokens, 1.904s. Some alternatives with distinct time/parameter schemas survive conservative dedup; no claim of perfect functional dedup.
- The timeout control shares remaining Run budget. Ordinary response near 5s may include local processing overhead. 10K is a measured target, not a fabricated provider hard limit. 29/30 selection success in B and C, total 2/60 fallback (one each). Known selector usage across B/C 584,479 tokens for 58/60, plus preflights and smoke calls excluded from per-case metrics; unknown billed usage of timeouts cannot be inferred.
- Frontend final build and all four tests passed. Earlier intermediate 11 failed tests were caused by an initialization-order bug (fixed before formal experiments); targeted final run passed 61/62, with isolated Windows child-process MemoryError during concurrent real eval. Stop isolated test services before full suite, preserve results and report final full regression separately.

- Paired strict pass changes: C improved S02/S03/S15/S21/S28, regressed S07/S18/S19, both failed S01. S02 C is fallback, not evidence that Jev caused improvement. S07 exact target stock_zh_a_gbjg_em was present and succeeded twice with Evidence E1-1/E1-6; subsequent alternate calls returned fixture-scope errors, and final answer incorrectly claimed no verifiable result. This is evidence-use/model-loop behavior following successful retrieval, not missing selector recall. No Answer Guard/Evidence/Agent Loop modifications were made. One sample per case, no superiority/significance claim.

## Final regression and delivery

- Windows + isolated PostgreSQL 16.10 (port 55518; no production DB), BLAS/OMP/MKL single-thread, after stopping isolated MCP/Trace Viewer: **1,180 passed, 1 existing warning in 183.78s**. Isolated PG stopped. Final front end: 4/4 passed, TypeScript/Vite production build passed (existing bundle-size warning). Public fixed synthetic fixtures and real model, no API Key or private dialogue persisted in staged evidence; new files scanned against actual configured credential values, no new match. Existing historical experiment files untouched.
- No merge, deployment, local main or .env change. No catalog, official AKShare search, data platform, AgentScope version, Agent Loop, EvidenceCollector, Claim Checker, or database changes.

### Changed/new files

- `.env.example`
- `agent_eval/dynamic_tools/selector_eval.py`
- `docs/selector-eval/selector-top20-jev-trace.png`
- `docs/selector-eval/selector-top20-runtime-extension.png`
- `docs/selector-eval/selector-top20-search-trace.png`
- `docs/selector-eval/top20-A.jsonl`
- `docs/selector-eval/top20-B.jsonl`
- `docs/selector-eval/top20-C.jsonl`
- `docs/selector-eval/top20-abc-summary.json`
- `docs/selector-eval/top20-trace-example.json`
- `docs/selector-eval/top20-trace-extension.json`
- `docs/selector-top20-jev-top5.md`
- `services/agent-service/agent_service/agents/otel_tracing.py`
- `services/agent-service/agent_service/core/config.py`
- `services/agent-service/agent_service/tools/akshare/selector.py`
- `services/agent-service/agent_service/tools/akshare/toolkit.py`
- `services/agent-service/agent_service/tools/loader.py`
- `tests/test_financial_tool_selector.py`
- `tools/trace-viewer/backend/app/parser.py`
- `tools/trace-viewer/backend/tests/test_receiver.py`
- `tools/trace-viewer/frontend/src/components/SpanDetail.vue`

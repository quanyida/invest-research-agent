# PR56 consolidated delivery — 2026-12-31

The user requested a single PR before merging main. All code is in PR56; PR57 is included as an actual merge parent, and the local no-pruning change is cherry-picked. No main merge or deployment is performed by this integration.

## Included changes

- PR56 through cb59d483b15d1da1e5c97245d8aad1019c9c1fdf: official AKShare dynamic registration, Jev four-dimensional selection, full verified-catalog experiment with research-scoped opt-in. See [review 6](selector-review6-catalog.md). All 30 original Gold and experimental traces retained; unrestricted catalog mode is not a proven improvement, so default remains disabled and the local opt-in is research-only.
- PR57 original commit 09149ca62d6d24b1c4ca5eee7a6817bdac8109bc: verified subject-specific URLs, conservative fail-closed historic presentation, original PDF/web paths unchanged; see [source-link repair](financial-source-url-repair.md).
- Cancelled unconditional runtime tool-result pruning: remove ContextPruningMiddleware from the serving Agent registration and leave the historical helper/test available but unused. Native AgentScope token-threshold compaction and Handoff persistence/CAS/fencing are preserved. Serving meta records tool_payload_pruning_enabled=false and zero pruning counts. The new genuine AgentScope loop regression verifies six tool results remain unchanged through final reasoning below the native threshold. Older versioned docs describing four-result pruning are historical, not the new serving behavior.

## Integration checks

- Tested code commit: 59816e98e83d479a9e0d296245d0a457e46742f6. The tracked Git tree prior to adding this report exactly equals local running 5fb08f1021d348cd0d4b73ddf4abda595f0a8d02 (tree 7c023ce93a971a37aa965aca5f64cd8ce0ce9258). Local-only registry/Skill overlay is not included. Existing main and live PostgreSQL/cache/documents are unchanged.
- Windows + isolated PostgreSQL 16 Agent/API full regression: **1,255 passed, 1 known Starlette deprecation warning** (141.52s).
- Financial Data Platform full regression: **859 passed** (25.05s), all 392 independent interface tests retained.
- No credentials from the local configuration in the combined-only code diff. No database migration added.
- Real-model research trial results and failures remain documented in review 6. The combined full regression is deterministic; do not present it as a new live LLM answer benchmark.

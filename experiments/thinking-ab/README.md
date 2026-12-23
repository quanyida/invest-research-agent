# DeepSeek V4.1 Flash Thinking A/B (experiment only)

Use the Windows project virtual environment from the repository root.
Use isolated new output directories. Do not commit .env or service logs.

1. Run preflight.py with --env-file and --out. Only continue on success.
   It checks both real adapter request flags, an OFF response with explicit zero
   reasoning usage, and an ON response with observed reasoning and positive
   reasoning tokens. Reasoning text is never persisted by the gateway observer.
2. Run run_http.py with --env-file, --memory-env, --pg-bin, --focus-repeats 3
   and --out. The two real service stacks must use equivalent fixtures and
   independent tenants/databases. Primary repetition 1 includes Q01–Q26 and a
   non-history control; repetitions 2–4 repeat the five focus questions.
3. Run prepare.py --input RAW --preflight PRE/preflight.json --out NORMALIZED.
   This joins each outgoing tool call ID to a tool result present on a later
   model request, keeps the original wire output and normalizes only IDs for
   frozen fixture comparison. The final answer comes from the terminal HTTP run,
   not the proxy's incremental model text. It validates the model route, wire
   flags, sampling, activation, and fixture remaps. Missing wire evidence is N/A.
4. Run report.py --off NORMALIZED/off-1.json --on NORMALIZED/on-1.json
   --repeat-off NORMALIZED/off-2.json NORMALIZED/off-3.json NORMALIZED/off-4.json
   --repeat-on NORMALIZED/on-2.json NORMALIZED/on-3.json NORMALIZED/on-4.json
   --out REPORT. Add --audit REVIEW.json to include manually checked semantic
   labels (see AUDIT.md). In a partial experiment pass only matching existing
   repeat pairs; the report does not substitute historical or Mock results.

Answers and tool score conditions use the unchanged v2 evaluator. Tool length
counts include requested calls even if a result was not subsequently seen by
the model; the raw server audit is preserved separately. Termination status
is the persisted HTTP status and not a claim about hidden model state. The
report separates primary pairs, repeated focus trials, and legacy reference
claims. Exact L1 match and micro averaging are independently shown. Mean token
usage covers only complete metering per case, with explicit observed/total
denominators. No published or reported USD amount means actual cost is N/A.

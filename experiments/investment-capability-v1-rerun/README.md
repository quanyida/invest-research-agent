# investment_capability_v1 · real DeepSeek rerun

Main was pinned at 5320e0970f3682c3c67054b9fc720cb02bb08d5c, containing merged PR #21.
This branch contains only experiment code, summary, and a sanitized paired ledger.
Full native captures and judge evidence are kept separately; they are not pushed to the public branch.

From repo root using the project's Python. Use new scratch output paths and unused localhost ports.
Use existing original .env only as an input file; it is never copied into the worktree.

    python experiments/investment-capability-v1-rerun/run_live.py --env-file <project .env> --memory-env <memory .env> --pg-bin <Postgres bin> --out <scratch>
    python experiments/investment-capability-v1-rerun/judge_paired.py --live <scratch>/live --scores <scratch>/scores --memory-env <memory .env>
    python experiments/investment-capability-v1-rerun/summarize.py --live <scratch>/live --scores <scratch>/scores --protocol <scratch>/protocol.json --out <new output>

The original collection helper pins its answer model to the historical rubric's Qwen model. To
honor the user's later DeepSeek instruction without modifying that pin, run_live uses the same
native collectors and baseline tool/prompt, with DeepSeek in both answer arms, and verifies that
route. The frozen qwen3.6-flash judge stays unchanged. The production treatment runs API, Agent
API, Worker and Memory against disposable PostgreSQL. The old in-process baseline does not get
Memory, history, or domain instructions; both use the same actual Tavily web_search implementation.
Three case shards only alter scheduling; each native collection uses the same one-case context.
The experiment never modifies main, Gold, rubric, or any production setting.

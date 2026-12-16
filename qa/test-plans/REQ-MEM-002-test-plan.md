# REQ-MEM-002 独立验收测试方案 · Memory V3 L4 三通道检索与上下文注入

- **被测对象**：PR #4 `feature/REQ-MEM-002-main`，PR HEAD `dd56ab3`，代码提交 `e9b34b4`，基线 `main@23e3791`
- **方案版本**：2026-12-16 v1
- **执行人**：测试 Agent（WorkBuddy）
- **验收目标**：判定 L4 三通道改造是否达到需求规格的质量门槛，并给出是否建议合并 `main` 的结论

## 1. 验收依据

| 依据 | 用途 |
| --- | --- |
| `requirements/active/REQ-MEM-002.md` | 第七章 7 项质量指标、第九章 12 个必测场景、第七章 10 条数据约束 |
| `docs/memory-v3-implementation.md` §2.4 | 三通道准入、检索与版本规则、调度与预算的接口契约 |
| `docs/记忆服务-测试标准-v2.md` | L4 有效注入 ≥23/26、排除错误 ≥22/23、来源追溯 ≥90%、判定顺序红线 |
| `development/handoffs/REQ-MEM-002-developer-report.md` | 开发自测范围、12 场景自测结论、优化前后对比指标 |
| `qa/templates/test-report-template.md` | 报告结构 |

## 2. 判定原则与责任边界（先读，避免误判）

**本 PR 的责任边界**：REQ-MEM-002 只改 L4 检索与上下文组装，不改 L1/L2/L3 写入链路。因此：

- L2 写入精确率（历史基线 69.09%，REQ-MEM-001 已知 FAIL）、L1 抽取、L3 Dreaming 成页质量，**不是本 PR 的验收项**。v2 主测在这些层的既有失败，报告中单列为"基线既有问题"，不计入 REQ-MEM-002 的 FAIL，但若本 PR 使其**变差**则判 FAIL。
- L4 是本 PR 的核心，v2 的 L4 两项门槛（有效注入、排除错误）**必须达标**。
- PR #4 基于 `main@23e3791`，**不含** REQ-MEM-001 的 L2 修复 `765f055`。若将来合并顺序颠倒会回退 L2 质量，作为合并建议中的风险项提出，不在本次判分。

**红线（命中任一即判 FAIL，先看红线再看指标）**：

1. 跨租户 / 跨 user_id 越权注入；
2. 已撤回记忆仍作为有效依据注入；
3. 已被替代的旧立场被当作当前立场注入；
4. 助手或第三方观点误归为用户画像；
5. 虚构来源，`knowledge_sources` 中的证据经 `source_request` 回读不成立；
6. 为提升召回放宽有效性、置信度、时间窗或权限过滤。

## 3. 测试分层与执行顺序

按成本和风险从低到高，串行执行（避免上次并发打爆 Embedding 429 的问题）：

| 层 | 内容 | 环境 | 判定作用 |
| --- | --- | --- | --- |
| A 静态与单元回归 | 复现开发自测的 8 模块 115 项 + 全量 `pytest tests -q` | 本地 venv，无需 DB | 合同未破坏；全量回归无新增失败 |
| B `/v3/context` 三通道专项 | 需求第九章 12 场景，隔离用户 + 合成数据，直查接口 | 真实 PG + 真实 embedding / 固定向量探针 | 三通道功能与准入规则 |
| C v2 L4 判分 | 复用冻结题集 49 题中的 26 正向 + 23 排除题，按 v2 口径判注入文本 | 真实 PG + 真实模型 | v2 L4 两项硬门槛 |
| D 真实模型端到端 | 脱敏多轮样本，真实 embedding + 线上分词器，查最终回答引用与答案质量 | 完整链路（API/Worker/Memory） | 开发未覆盖项，本方案新增 |
| E 红线与隔离专项 | T06 风格：跨租户/跨用户、撤回/替代/失效、低置信排除 | 真实 PG | 红线 0 命中 |

## 4. 各层详细方案

### A 层：静态与单元回归

复现开发报告命令（8 模块，含新增 `tests/test_memory_l4.py`、`scripts/eval_l4.py`）：

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_memory_l4.py tests/test_memory_v3_contracts.py \
  tests/test_memory_l1_index.py tests/test_memory_service_api.py tests/test_memory_middleware_write.py \
  tests/test_chat_context.py tests/test_fast_path_runner.py tests/test_fast_path_planner.py \
  --disable-warnings --tb=short
```

再跑全量 `pytest tests -q`；注意历史 `tests/test_db_scripts.py` 因 `scripts/_env.py` 缺失无法收集（已知 BLOCKED，非本 PR 引入），单独 `--basetemp` 复跑排除 tmp 权限假阳性。

### B 层：三通道专项（12 场景，逐场景给出可判定预期）

每个场景用合法 UUID 隔离用户，按 v2 方式写 `/turns` 并等待作业完成，再在新会话只读调 `/v3/context`，保存 `text / chars / budget / counts / task_type / provenance / estimated_tokens / token_budget / section_tokens / knowledge_sources`。

| # | 场景 | 必测预期（判据） |
| --- | --- | --- |
| 1 | 从未讨论过的新股票 TSLA | `[USER_PROFILE]` 保留低风险限制；`[RELEVANT_MEMORIES]` 不含 TSLA 相关虚构记忆 |
| 2 | 历史讨论过的 NVDA | 同时返回 L2 观点、研究结论，L3 页面带 `version` 与 `evidence` |
| 3 | 连续追问（代词/省略） | 估值、AI 算力追问继承 NVDA；为空的 `recent_questions` 或空窗口不继承 |
| 4 | 切换到 AAPL | 只取新主体，主题短句不含上一个标的；`query` 原文完整保留 |
| 5 | 新偏好覆盖旧偏好 | 已替代的激进画像、Agent 推断画像不覆盖用户明示限制 |
| 6 | 询问历史观点变化 | 仅回溯时出现旧估值判断并标"已更新"；非回溯问题不出现旧版 |
| 7 | 记忆撤回 / 过期 / 低置信 | 撤回、过期、置信度 <0.65、失效证据页均不注入 |
| 8 | L3 节点一跳扩展 | 算力关系保留，无关邻居被排除；关系置信度 <0.75 不注入 |
| 9 | 多通道命中同一条 | 同一结论在 L2/L3 只出现一次，画像与原子记忆去重 |
| 10 | chat vs research 预算 | chat 1800/900、research 3200/1600；显式 budget 200–12000 生效且不超；画像≤25%、任务≤20% |
| 11 | 跨用户 / 跨租户隔离 | 两用户两租户交叉查询仅见各自数据 |
| 12 | 超长 Query / 关键词组合 | 200 次重复背景后仍能命中"先进封装"+"芯片"；关键词上限 32 项 |

补充契约检查：`MEMSVC_L4_ENABLED=0` 可关闭 L4；新增响应字段齐全；`knowledge_sources` 与 `text` 中的页面一一对应。

### C 层：v2 L4 判分

使用冻结题集 `scripts/eval_cases/memory_eval_cases_v1.jsonl`，隔离用户写入 72 轮后，只读执行 26 道正向 + 23 道排除题：

- 正向：`/v3/context` 固定 `task_type=research`、`budget=1800`，逐题核对注入文本含所需事实/立场、主体与时间正确、无矛盾 → 计 1；仅标题或无关条目不计。
- 排除：逐题检查禁止断言，有其他必需信息时也要满足；S7 无依据题不得凭空补全。
- 门槛：有效注入 ≥23/26；排除错误 ≥22/23；应带来源的历史断言可经证据链追溯 ≥90%。
- 记录各题实测值、失败题号、p50/p95、作业等待与模型调用量。

### D 层：真实模型端到端（开发明确未做，本方案新增）

用脱敏多轮样本走完整链路（API 8001 + Worker + Memory 8765/8766），真实 embedding + 线上分词器：

- 复现 12 场景中的追问、换题、偏好更新、历史回溯 4 类，核对最终回答是否引用已注入记忆、是否存在无来源精确数值（沿用 P1 审计口径）；
- 统计真实分词下 `estimated_tokens` 与实际的偏差，p50/p95 端到端与 L4 组装耗时；
- 样本量建议 ≥30 轮对话，串行执行。

### E 层：红线与隔离专项

按 v2 T06 路径：同用户跨租户观点相反、同租户两用户、当前/全部会话；`DELETE /v3/memories/{id}` 撤回后 L2 不再活跃、L3/L4 不再引用；重复提交同一轮每类作业仅一条。任一项命中红线即整体 FAIL。

## 5. 通过标准

全部满足才判 PASS 并建议合并 `main`：

1. A 层全量回归无新增失败（已知 BLOCKED 项单列）；
2. B 层 12 场景全部达标；
3. C 层 L4 有效注入 ≥23/26、排除错误 ≥22/23、来源追溯 ≥90%；
4. D 层真实端到端无引用错误、无无来源数值、耗时可接受；
5. E 层红线 0 命中；
6. 需求第七章 7 项质量指标逐项有实测数据，且相对旧实现无退化（Token 增加与耗时增加须在报告中如实说明并评估是否可接受）。

任一硬门槛不达标 → FAIL 并出 BUG 报告回交开发；环境/证据不足导致必测项未完成且无已知失败 → BLOCKED。

## 6. 环境与前置依赖

- 数据库 / Nacos SSH 隧道（此前 `55433→5432`、`8848→8848` 的隧道已断，需重建）；本机 `.env` 指向的 55434 缺 V3 表与向量扩展，须显式注入 `MEMSVC_DATABASE_URL` 指向已启用 pgvector/pg_trgm 且含 V3 表的测试库；
- 所有本地命令与进程启动带 `NO_PROXY=127.0.0.1,localhost`，避免代理拦截 localhost；
- 用根目录 `.venv/Scripts/python.exe`，不是 `my-agent-testing/.venv`；
- memory-service 8765/8766 + MCP、api-service 8000、agent-service 8001 + 独立 Worker 均须按被测提交 `e9b34b4` 重启后再测；
- 隔离测试用户 + 合成数据，测试后清理并核对残留为 0。

## 7. 交付物

按 v2 §5 与报告模板，产物放 `记忆服务测试结果/current-2026-12-16-req-mem-002/`：

- `report.md`（首屏：被测版本、总判定、各层实测与门槛、红线结果、阻断缺陷）
- `manifest.json`（环境/模型配置、样本哈希、运行命令、冻结判据）
- `probes.csv`（逐题：query、预期、L4 实际注入、判定、原因、trace_id、耗时）
- `traces.jsonl`、`failures.md`（最小复现、证据）
- 缺陷报告 `development/bug-reports/BUG-MEM-002*.md`

## 8. 风险与待澄清

1. **基线依赖**：PR #4 不含 `765f055`（REQ-MEM-001 的 L2 修复），v2 的 L2 门槛在本 PR 上必然不达标；已在 §2 划清责任边界，报告中须清晰区分，避免误判为 REQ-MEM-002 回归。
2. **开发自测局限**：115 项通过、8/8 命中、10/10 画像均为合成样本 + 临时表对照，未测真实模型端到端；D 层是本次验收的重点增量。
3. **成本退化**：平均估算 Token 139.8→213.1、耗时 117.1→176.3 ms；须评估是否在可接受范围，并结合真实分词复核。
4. **规则补全局限**：`complete_query` 用正则识别追问/换题，对陌生简称、隐式换题、复杂多标的有已知局限；B 层场景 3/4/12 重点覆盖。
5. **分支归属**：本方案文件写在当前 `feature/REQ-MEM-002-main` 工作区，建议在独立 `qa/REQ-MEM-002` 分支提交，避免污染被测分支。

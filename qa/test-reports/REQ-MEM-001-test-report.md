# 测试报告：REQ-MEM-001 记忆服务 V3 L2 误写与重复修复

- **REQ-ID**：REQ-MEM-001
- **被测 Commit SHA**：`765f055bebdf10dd9a486fb1e7ff2a2230a04ae9`（与开发报告一致）
- **Diff 基线**：`23e3791d9c3ed44bf0b1ab85da288057e1980b84`
- **测试结论**：**FAIL**（冻结口径 L2 精确率 69.09% < 90% 门槛；详见缺陷 BUG-MEM-001）

## 测试环境

- 仓库/分支：`qa/REQ-MEM-001`（基于被测 SHA 创建，已跟踪文件干净）
- 服务：memory-service 8765（**用被测 SHA 重启加载**，17:41:58 起）、MCP 8766、API 8000、Agent 8001/Worker
- DB：memory `127.0.0.1:55433/memory`、api `127.0.0.1:55432/invest_api`
- 模型：LLM `qwen3.6-flash`、Embedding `Qwen3-Embedding-8B`（端点可达，版本取自 memory-service/.env）
- Python：3.12.12，本地 `.venv`（agentscope/mcp/yaml 齐全）
- 冻结题集：`scripts/eval_cases/memory_eval_cases_v1.jsonl`（45 案例 / 72 轮 / 49 题）
- QA 独立 batch：`qa-req-mem-001-20261215`，tenant uuid5 派生，与历史批次隔离
- 证据目录：`my-agent-testing/runs/qa-req-mem-001-20261215/`、`.../qa-req-mem-001-s01-20261215/`

## 版本核对（入口要求）

- `git rev-parse HEAD` = `765f055...`，QA 分支基于该 SHA；已跟踪 `git diff` 为空；
- 需求规格 / 开发报告 / 验证记录 / QA 入口均读自 feature/handoff 两分支原文；
- 未引用开发自测或历史分数代替本 SHA 独立结果；`label-proposal.json` 未经审定，不作门槛依据。

## 测试统计

| 项 | 结果 |
|---|---|
| PASS | 定向 mock 回归 65/65；全量 suite 686 passed（含独立复跑 71）；L1 24/26≥21；L2 召回 38/46=82.61%≥80%；L2 生命周期 15/16；L4 有效注入 24/26≥23 |
| FAIL | **L2 精确率 38/55=69.09% < 90%**；L4 排除错误 21/23 < 22；专项 **T01 观点反转不通过**、主测 L2 生命周期 15/16（s5-period-correct old_version_exited=false）；L3 在 Dreaming 等待窗口内 0/6；失败探针 4 |
| BLOCKED | S01 DB 断言超时（Embedding 端点 429 限流致 11 个 job pending，非代码缺陷，建议串行重跑）；T07/T08 未执行；全量 suite 的 `tests/test_db_scripts.py`（历史 `scripts/_env.py` 被 0fea73c 误删，非本次改动）；全仓 suite 一次性跑时 20 个 pytest tmp 权限假阳性，独立复跑 71/71 通过 |

## 测试用例明细

| 编号 | 测试项 | 结果 | 证据 |
|---|---|---|---|
| P1 | 比较事实方向/主体、独立事实不误删 | PASS | 开发 mock 回归独立复跑 65/65（含 `test_comparison_does_not_become_an_opinion_about_either_company`） |
| P2 | 不买≠看空、持有≠加仓、双语义、加仓/更正生效 | PASS | mock 回归 4 项参数化用例通过 |
| P3 | 无主体复述不建空记忆；新主体/新理由/助手结论保留 | PASS | mock 回归 5 项参数化用例通过 |
| P4 | 同 request 改写/别名/重叠不重复；旧内容键重放不复活 | PASS | mock 回归 + repository 去重断言通过 |
| P5/P6 | 冻结 45 案例/72 轮/49 题，L2 精确率≥90% / 召回≥80% | **FAIL** | `main_results.json`: L2 precision 0.6909、recall 0.8261 |
| P6 | L1 原文命中≥21/26、L2 生命周期、L3 整理、L4 注入/排除 | 混合 | L1 24 PASS；生命周期 15/16；L3 0/6 FAIL；L4_pos 24 PASS；L4_neg 21 FAIL |
| P7 | 专项 T01–T09（已跑部分） | T01 FAIL / T02–T06,T09 PASS | `special_results.json`：T01 观点反转不通过；T02 减半/消歧、T03 多维分离、T04 报告期、T05 无依据不补全、T06 隔离、T09 预算全通过 |
| P7 | 专项 T07 静默窗口 / T08 故障注入 | BLOCKED | 需专门脚本 + 1800s 真实窗口，本轮未执行 |
| P7 | S01 端到端 15 轮 | BLOCKED（环境） | 15 轮跑完、judge 未执行；Embedding 429 限流致 11 job pending，DB 断言 150s 超时；`.../qa-req-mem-001-s01-20261215/` |
| P8 | 全量 `pytest tests -q` | 部分 BLOCKED | 686 passed；1 模块因历史 `_env.py` 缺失无法收集 |

## 关键分析：修复有效但未达标

| 指标 | 旧代码基线（fixes-retest，23e3791 前） | 被测 SHA 765f055 | 门槛 | 判定 |
|---|---|---|---|---|
| L1 top5_hit | 15/26 | **24/26** | ≥21 | 大幅改善，达标 |
| L2 精确率 | 31/52 = 59.6% | **38/55 = 69.1%** | ≥90% | 改善但仍未达标 |
| L2 召回率 | 31/46 = 67.4% | **38/46 = 82.6%** | ≥80% | 达标 |

误报样本抽查显示**存在真实过度写入**（非纯标注争议）：
- `s6-ambiguous-code-01`：用户「000001 我打算长期拿着，股息率还行」，gold 仅期望 1 条 buy_intent，实际写入 3 条（多出「股息率还行」观点、长期持有 fact）；
- `s1-dimension-split-01`：用户「长期看好英伟达，AI 算力这波至少还能走两年」，实际额外写入主体「AI算力」的观点（主体错误）。

## 失败用例复现步骤

见 `development/bug-reports/BUG-MEM-001.md`（含完整命令、环境、分子分母、误报样本、观点反转回归、证据路径）。缺陷 ID：**BUG-MEM-001**，被测 SHA `765f055...`，回交 Codex。含两个子问题：① L2 精确率 69.09% 未达标（真实过度写入）；② 观点反转/报告期更正的 supersede 失效（专项 T01 + 主测 lifecycle 15/16）。

## 日志摘要

- 主测输出：`{"turns":72,"job_failures":0,"dream_completed":false,"L1":24,"L2_precision":0.6909,"L2_recall":0.8261,"L2_lifecycle":"15/16","L3":"0/6","L4_pos":24,"L4_neg":21,"failed_probes":4}`
- 72 轮原文写入成功、144 job 全 done、0 job 失败；Dreaming 在 20 分钟窗口内 pending_events 始终 63，超时后 cursor 于 18:27 才完成（`done` 晚于 L3 采样，属调度时序，非抽取回归）。
- 全量 suite：615 passed + 20 tmp 权限假阳性（独立 `--basetemp` 复跑 71/71 通过）；`test_db_scripts.py` 因历史 `_env.py` 缺失 BLOCKED。

## 回归测试结果

- 定向回归 65/65 PASS（被测 SHA 独立复跑）；
- 全量 suite 686 passed / 0 代码失败 / 1 历史模块 BLOCKED；
- S01 见下（完成后补入）。

## 最终结论

**FAIL**。理由：被测 SHA 在冻结口径下 L2 精确率 69.09% 未达 ≥90% 门槛，L4 排除错误 21/23 未达 ≥22，专项 T01 观点反转失效（新请求更正未生成新版本），核心验收标准 A3 未满足；缺陷 BUG-MEM-001 含真实过度写入与 supersede 回归两个子问题。虽相对旧代码基线有明显改善（召回 67%→83%、L1 15→24），但**不建议合并 main**，回交 Codex 修复后须针对新 Commit 全新复测。

补充：S01 与 T07/T08 因环境限流/时长未形成有效结论（BLOCKED，非代码 FAIL），重跑时建议串行避开 Embedding 429。全量 suite 686 passed、定向 65/65 通过，说明基础合同未破坏，问题集中在 L2 抽取质量与更正语义。

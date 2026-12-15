# 缺陷报告：REQ-MEM-001 修复后 L2 冻结精确率仍未达标

- **BUG-ID**：BUG-MEM-001
- **关联 REQ-ID**：REQ-MEM-001
- **严重程度**：P0（阻断验收/发布）
- **被测 Commit SHA**：`765f055bebdf10dd9a486fb1e7ff2a2230a04ae9`
- **报告人**：WorkBuddy（独立 QA）

## 问题描述

在被测 SHA 上全新执行冻结主测（45 案例 / 72 轮 / 49 题，真实模型 qwen3.6-flash + Embedding Qwen3-Embedding-8B + 真实 PG），L2 写入精确率 **38/55 = 0.6909（69.09%）**，低于验收门槛 ≥90%；虽然相比旧代码基线（fixes-retest 31/52=59.6%）有改善，但仍未达标。同时 L4 排除错误 21/23 < 22 门槛、L3 在 Dreaming 超时窗口内 0/6。

## 环境信息

- 服务：memory-service 8765（被测 SHA 重启加载，17:41:58 启动）、MCP 8766、API 8000、Agent 8001
- DB：memory 127.0.0.1:55433、api 127.0.0.1:55432
- 模型：LLM qwen3.6-flash（token-plan.maas.qianwenaiapi.com）、Embedding Qwen3-Embedding-8B（api.scnet.cn）
- 冻结数据：QA 独立 batch `qa-req-mem-001-20261215`，tenant `a78d4aa0-...`，题集 `memory_eval_cases_v1.jsonl`（45/49）
- 证据：`my-agent-testing/runs/qa-req-mem-001-20261215/`

## 复现步骤

```sh
# 1. 检出被测 SHA（已加载 8765）
git checkout 765f055bebdf10dd9a486fb1e7ff2a2230a04ae9
# 2. 准备冻结数据
.venv/Scripts/python.exe my-agent-testing/runs/qa-req-mem-001-20261215/scripts/prepare_frozen.py
# 3. 全新跑主测（72 轮 + 49 探针，约 45 分钟）
.venv/Scripts/python.exe my-agent-testing/runs/qa-req-mem-001-20261215/scripts/run_main_eval.py
# 4. 重评分
.venv/Scripts/python.exe my-agent-testing/runs/qa-req-mem-001-20261215/scripts/rescore_main.py
```

## 预期结果

L2 写入精确率 ≥ 90%（冻结口径，label-proposal 未经审定不替代）。

## 实际结果

```
{"probes": 49, "L1": 24, "L2_precision": 0.6909, "L2_recall": 0.8261,
 "L2_lifecycle": "15/16", "L3": "0/6", "L4_pos": 24, "L4_neg": 21, "failed": 4}
```

- L2_write：expected_total=46, actual_user_attributed=55, matched=38 → precision=38/55=0.6909、recall=38/46=0.8261；
- 典型误报（真实过度写入，非纯标注争议）：
  - `s6-ambiguous-code-01`：用户「000001 我打算长期拿着，股息率还行」，gold 仅期望 1 条 buy_intent，实际写入 3 条，多出「股息率还行」观点与长期持有 fact；
  - `s1-dimension-split-01`：用户「长期看好英伟达，AI 算力这波至少还能走两年」，实际额外写入主体为「AI算力」的观点（主体错误）；
- L2 生命周期 15/16：`s5-period-correct-01` 的 supersede 后 `old_version_exited=false`；
- L4 排除错误 21/23 < 22，`s7-near-miss-01:0` 失败；
- L3 在 20 分钟 Dreaming 等待窗口内 0/6（cursor 在 18:27 才 last_success，晚于评分采样）。

## 日志与证据

- 主测结果：`my-agent-testing/runs/qa-req-mem-001-20261215/main_results.json`
- 轨迹：`.../traces_main.jsonl`（72 turns_post + 72 jobs_done + 30 dream_wait 采样）
- 重评分：`.../rescore_main.py` 输出
- 对照基线：`记忆服务测试结果/fixes-retest-2026-12-14-01/main_results.json`（precision 0.5962 / recall 0.6739）

## 关联缺陷二：观点反转/报告期更正的 supersede 失效（同一根因）

专项 T01「坚定看多 600519 → 茅台我看空了」失败：反转后 current/history 均只有看多版本，`old_versions=[]`、`versions=[]`，看空新版本从未写入（`chain=False, events=False, texts=False`）。主测 L2 生命周期 `s5-period-correct-01` 同样 `old_version_exited=false`（15/16）。

证据：`my-agent-testing/runs/qa-req-mem-001-20261215/special_results.json` 的 T01、`main_results.json` 的 `layers.L2_lifecycle`。

疑因（供 Codex 定位）：`repository.py` 新增的旧内容键兼容查询按 `(user_id, tenant_id, logical_key, source_request)` 匹配；`extraction.py` 将 `identity` 改为 `viewpoint-slot-v1|source`。两者叠加可能使"新请求的更正"被误判为同 request 重放而返回 duplicate，跳过 supersede。开发 mock `test_new_request_can_still_supersede_an_existing_viewpoint` 以固定 fetchone 序列通过，未覆盖真实 PG 下两查询交互。

## 环境类阻塞（非代码缺陷，不并入本 BUG）

- S01 15 轮跑完但 DB 断言超时：8765 日志显示 Embedding 端点持续 429 `Request Rate Reaches Maximum Limit`（并行跑主测+专项+S01 触发限流），5 个 memory_extract + 6 个 turn_index job 停留 pending（attempts=0、无 last_error，排队中）。属测试环境限流，建议串行重跑确认，不作为代码 FAIL。
- T07（1800s 静默窗口）、T08（故障注入）需专门脚本与更长时间窗口，本轮未执行。

## 修复状态

未修复，回交 Codex。

## 修复 Commit

待填。

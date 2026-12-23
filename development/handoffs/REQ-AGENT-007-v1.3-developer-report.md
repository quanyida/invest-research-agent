# REQ-AGENT-007 v1.3 · Memory Eval 交接

- 基线：`85f27c54e9e0b0ebad5867009a45255436cec4e7`（PR #17 合并）
- 分支：`feature/REQ-AGENT-007-v1.3`；验收 commit 见 PR。
- 范围：只改 `agent_eval` 数据、入口、报告、测试和文档；不改业务、摘要、长期记忆或生命周期。

## 目录前后

```text
之前: agent_eval/memory/cases/
      ├─ memory_eval_cases_v1.jsonl, memory_calibration.json
      ├─ memory.jsonl, seeded.jsonl
      └─ memory_trace.jsonl, trace.jsonl

现在: agent_eval/cases/memory/
      ├─ long_term/
      │  ├─ main/      6 个原始资产中的 4 个
      │  ├─ trace/     2 个原始 Trace 文件
      │  └─ special/   原有 T01–T09 专项规范，原始历史证据未搬迁
      └─ conversation_summary/
         ├─ segment_quality/  ├─ overview_quality/  ├─ overview_rebuild/
         ├─ retrieval/        ├─ raw_recall/        └─ token_efficiency/
```

6 个原始资产均为 Git R100 移动，保留旧路径解析。原有 S1–S8 45 个病例、49 个检索探针；单独复用原冻结的 45 例 V3 记录回放，重构前后 v1（27/45 通过）和 v2（42/45 通过）报告文件逐字节一致。历史 9 项专项原始定义和历史结果不变；现有仓库没有统一跑这 9 项的程序，本次不宣称重做真实时钟、故障注入或删除专项。不恢复 LongMemEval-S/S01。

## 文件

- 迁移：`memory_eval_cases_v1.jsonl`、`memory_calibration.json`、`memory.jsonl`、`seeded.jsonl` 进入 `long_term/main/`；`memory_trace.jsonl`、`trace.jsonl` 进入 `long_term/trace/`。
- 新增：`long_term/manifest.json`（逐文件指纹）、`long_term/special/scenarios.md`、原 100 轮和 26 道问题、各分类独立 gold、Mock wire 数据。
- 入口和采集：`agent_eval/memory/__main__.py`、`paths.py`、`summary_pg.py`、`summary_collect.py`。
- 评分和测试：`summary_score.py` 用共享 `assess`，`test_summary_eval.py` 校验旧数据、匹配、归属和回源；仅迁移旧测试的路径；Answer Eval 代码/数据不变。
- 文档：`agent_eval/README.md` 说明三条命令、费用、兼容性和历史专项边界。

## 本机验收

- 全量 pytest：843 通过 / 1 跳过。该跳过是默认禁用的旧 PostgreSQL 门控测试；新增 Mock、Live 都另起临时 PostgreSQL 实际运行。单跑 Memory Eval + Answer Eval 单测 114 通过。
- 每种摘要模式 162 个独立检查：L1 38、L2 8、历次重建 36、分段检索 26、L0 18、Token 36。语义评判是固定夹具的规则/正则，不是通用事实裁判。
- Mock：分段检索 26/26、L0 12 通过 / 6 未触发而未知；L1 37/38、L2 6/8、重建 33/36；不是实际模型质量。6 类故障均能被识别，其中错误短 ID 走真实 Worker 校验，其余为评分器反例，不混进正常清单统计。
- Live（qwen3.6-flash，正式统一 CLI）：10/10 L1 和 10/10 L2，1 次结构拒绝后由紧凑重试恢复；分段 24/24（Prec/Rec/F1 均 100%）、L0 12 通过 / 6 未触发、回答有/无摘要 24/26 对 4/26。Q19、Q24 已选对分段但回答仍说无记录。L1 36/38（两项语义归属）；L2 5/8、逐版本 32/36，后续版本漏腾讯待办及第 100 轮开仓门槛。最终上下文 P50 1389.5 对 306 token；历史摘要召回 P50/P95 12.11 / 16.92 ms。首次独立试跑第 80 轮两次因来源引用拒绝，只有 9 段、7 个总览，Q18/Q19 召回落空，答对 23/26；未用成功重跑覆盖该证据。

## 局限

- 真正的长上下文结果受模型结构输出波动影响，缺失版本、无证据与未触发回源分开，不把检索成功当回答正确。
- 组件 Token 由服务商在单消息、同封装基线上报告；最终 Token 用真实 Agent 请求 usage，不能用这些组件相加。Mock token 使用独立词表。独立双库只用于夹具；时延不代表生产。
- 原评测只做冻结回放，旧专项未统一在线重跑。摘要无在线外部工具、L4、用户历史等变量；仅证明固定任务覆盖。

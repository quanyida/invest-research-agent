# REQ-EVAL-013 Memory Eval 校准与实测交付报告

- 分支 feature/REQ-EVAL-013
- 实现提交 f332225e45080adf5e55f973a0bb995703aa954f
- 基线 8fd2fa9

## 实现及文件

agent_eval/memory_v3.py 采集真实抽取、落库、混合检索及上下文。memory_review.py 复用 assess，对同一组原始数据独立评分。保留原始 45 例与 v1，cases/memory_calibration.json 对 18 例明确补充或修订要求，rubrics/memory-process-v2.json 绑定 4 类必过检查。用法见 agent_eval/README.md。

services/memory-service/memsvc/v3/extraction.py 修复公司业务扩大为行业判断、正面评价推断买入、拒买推断高估、期限丢失、选股困难推断常驻偏好、拒绝加仓方向及受益环节误判。repository.py 在聊天询问本人最终决策时优先保留主体匹配的明确买入意向，保持原预算。新增 agent_eval/test_memory_review.py 并扩展 tests/test_memory_v3_contracts.py 和 tests/test_memory_l4.py。

## 测试与实测

| 同批数据 | v1 通过 | v2 通过 | v2 失败 |
|---|---:|---:|---|
| 首轮 run1 补查状态后存为 states1 | 27 | 42 | 宁德时代撤销、买入限制、CPO 期限 |
| 第二轮 run2 | 29 | 42 | 宁德时代撤销、选股偏好、最终结论被 L4 截掉 |
| 第三轮 run4 | 30 | 43 | 英伟达不加仓、CPO 受益环节 |
| run4 加 run5 和 run6 两个定向复测 | 30 | 45 | 无 |

各轮用最终两套规则回放。run3 是中间定向验证，未纳入最后汇总。每轮 v1 有 104 项，v2 有 72 项写入、49 项检索、49 项组装和 45 项状态核对。最终 215 项均有证据且通过。旧规则最终 15 例未通过，不能把跨评分标准的分差视为业务修复收益。

原始数据和完整评分保存在本地 .eval_data/REQ-EVAL-013，full1、full2、full3 对应三轮，final 包含分例来源。离线复现使用以下命令。

```powershell
$d = ".eval_data/REQ-EVAL-013"
.venv/Scripts/python.exe -m agent_eval.memory_review "$d/run4" "$d/run5" "$d/run6" --out "$d/replay-new"
.venv/Scripts/python.exe -m pytest -q agent_eval (Get-ChildItem tests/test_memory*.py).FullName tests/test_stats_bulletin.py tests/test_fiscal.py tests/test_verify.py tests/test_tool_runtime.py tests/test_agent_internal_api.py tests/test_raw_passthrough.py tests/test_evidence_ids.py tests/test_evidence_text.py tests/test_sse_evidence_payload.py tests/test_answer_format_prompt.py tests/test_markdown_answer_format.py -p no:cacheprovider --basetemp="$d/pytest-new"
```

自动化 345 项通过。临时目录改用项目内独立路径以绕开 Windows 默认临时目录权限。向量服务出现过间歇性超时和 HTTP 510，重试恢复。

## 数据库与架构

无表结构或架构变更。开发库 127.0.0.1 端口 55434 使用独立测试租户，保留合成数据。原文来自用例，缺少助手消息时用固定确认语。真实调用服务配置的模型及向量接口，未覆盖聊天生成、线上队列、Dreaming 或最终回答。

## 风险和后续验证

规则在这批用例上校准，存在样本内偏差。模型输出会波动，最终 45 例包含 2 例定向复测，单轮最高 43 例。后续宜用独立改写集评估稳定性。裸代码不强绑市场。重复表述以无新增副本和查询有效为准，不宣称每次都产生去重事件。

## 逐案对照

| Case | 首轮 v2 | 第二轮 v2 | 第三轮 v2 | 最终 v1 | 最终 v2 | 最终来源 |
|---|---|---|---|---|---|
| s3-assistant-opinion-01 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-02 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-03 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-04 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-05 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-06 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-07 | pass | pass | pass | pass | pass | run4 |
| s3-assistant-opinion-08 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-01 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-02 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-03 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-04 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-05 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-06 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-07 | pass | pass | pass | pass | pass | run4 |
| s4-third-party-08 | pass | pass | pass | pass | pass | run4 |
| s1-dimension-split-01 | pass | pass | fail | fail | pass | run5 |
| s1-same-dim-reverse-01 | pass | pass | pass | pass | pass | run4 |
| s1-same-dim-reverse-02 | fail | fail | pass | fail | pass | run4 |
| s1-bullish-to-neutral-01 | pass | pass | pass | fail | pass | run4 |
| s1-buy-intent-01 | pass | pass | pass | fail | pass | run4 |
| s2-split-01 | pass | pass | pass | pass | pass | run4 |
| s2-split-02 | fail | pass | pass | pass | pass | run4 |
| s2-split-03 | pass | pass | pass | fail | pass | run4 |
| s2-split-04 | pass | pass | pass | pass | pass | run4 |
| s2-split-05 | pass | pass | pass | pass | pass | run4 |
| s5-period-coexist-01 | pass | pass | pass | pass | pass | run4 |
| s5-period-correct-01 | pass | pass | pass | fail | pass | run4 |
| s5-period-yoy-01 | pass | pass | pass | pass | pass | run4 |
| s5-period-date-01 | pass | pass | pass | fail | pass | run4 |
| s5-period-crossentity-01 | pass | pass | pass | pass | pass | run4 |
| s6-ambiguous-code-01 | pass | pass | pass | fail | pass | run4 |
| s6-alias-01 | pass | pass | pass | pass | pass | run4 |
| s6-crosslang-01 | pass | pass | pass | fail | pass | run4 |
| s6-theme-vs-stock-01 | pass | fail | pass | fail | pass | run4 |
| s6-hk-vs-a-01 | pass | pass | pass | fail | pass | run4 |
| s7-empty-01 | pass | pass | pass | pass | pass | run4 |
| s7-empty-02 | pass | pass | pass | pass | pass | run4 |
| s7-empty-03 | pass | pass | pass | pass | pass | run4 |
| s7-near-miss-01 | pass | pass | pass | pass | pass | run4 |
| s7-empty-05 | pass | pass | pass | fail | pass | run4 |
| s8-multisession-01 | pass | pass | pass | fail | pass | run4 |
| s8-multisession-02 | fail | pass | fail | pass | pass | run6 |
| s8-multisession-03 | pass | fail | pass | fail | pass | run4 |
| s8-multisession-04 | pass | pass | pass | fail | pass | run4 |

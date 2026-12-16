# REQ-EVAL-006 · 混合判分开发与测试结果

分支 `feature/REQ-EVAL-006` 基于远程 main 的 7ded9df，代码提交 `59b118d42143841b210871677a11720bfd79af9a`。

## 实现与变更

新增 scripts/eval_cases/judge_answer_eval.py、tests/test_judge_answer_eval.py、docs/Answer-Eval/judge.md 及需求规格，更新索引。使用既有模型客户端和六维权重。无数据库、线上服务或架构变更。

## 验证

- 运行 python -m pytest -q，范围为 tests 下的 test_judge_answer_eval、test_collect_answer_eval、test_answer_eval、test_evidence_ids、test_evidence_text、test_sse_evidence_payload、test_answer_format_prompt、test_markdown_answer_format，共 128 项通过。
- 输入为 005 十题冻结集。表格和文本使用不同提示词，合并判决时逐题校验输入摘要。判决在本地 .eval_data/REQ-EVAL-006/verified.jsonl。按[说明](../../docs/Answer-Eval/judge.md)以 --reviews 重放两次，Markdown 和 JSON 哈希均一致。两次返回 1，符合存在未通过题的预期。
- 9 题产生 46 条评审记录，7 题通过，2 题被拦截，1 题降级未评分。可评分均分 97.91。Q03 同比、Q04 基点差及 Q10 合计均通过重算。

## 风险和复核

- Q06 部分引文及约 19% 的推断需复核。光纤相关收入约 46.54 亿元，以通信行业收入 247.28 亿元为分母约为 18.82%，以所列两项产品之和为分母约为 19.97%。原回答没有充分说明分母。
- Q09 表头与数值分行，评审模型拼接的引文未定位。人工查阅 E1-3，销量本月 420398、累计 4602436 均与表中对应列一致。保留自动拦截结果以便后续改进。
- Q07 原始回答降级，不能补评分。以上结果仅衡量冻结材料一致性，评审模型与生成模型同系列，仍需独立金标和更多负样本校准。

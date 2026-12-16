# 开发交付报告 · 独立参考基准

- REQ-ID REQ-EVAL-007
- 开发分支 feature/REQ-EVAL-007
- Commit SHA e863593de838b360564cbb55052659736aaacbb3

## 实现内容与修改文件

新增 scripts/eval_cases/answer_benchmark_v1.jsonl（九类 60 题）、check_benchmark.py（离线核对）和 tests/test_answer_benchmark.py。修改 collect_answer_eval.py，首轮读完 SSE 后复用会话。规格、需求台账、docs/Answer-Eval/benchmark.md 记录范围及命令。

## 数据库变更与架构决策

无结构、线上接口或架构修改。实测使用 55434 本地库，API 注册独立测试账户。

## 测试情况

python -m pytest -q tests/test_{answer_benchmark,judge_answer_eval,collect_answer_eval,answer_eval,evidence_ids,evidence_text,sse_evidence_payload,answer_format_prompt,markdown_answer_format}.py（展开文件列表运行）共 139 通过。

本地 API 对照题贵州茅台复现 HTTP 409，修复后同会话 turn 1 → 2。最终实测见 .eval_data/REQ-EVAL-007/final/frozen.jsonl。B57、B59 同会话进入第二轮，均返回 digest。B58、B60 首轮降级，未继续追问。离线核对 2 unavailable、2 context_failed、56 missing，未计算正确率。

## 已知问题与风险

来源集中在三份公开资料。单位按题面严格匹配，方向、因果、同文多值和禁止项需要语义复核。末轮用量不含首轮。未跑全量。

## 下一步建议

排查上述降级的工具返回、回答修订和证据覆盖，再跑全量并逐题核验。

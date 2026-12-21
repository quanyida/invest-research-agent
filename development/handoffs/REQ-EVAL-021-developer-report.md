# 开发交付报告 · 投研专业能力对照实验

- [REQ-EVAL-021](../../requirements/active/REQ-EVAL-021.md) · feature/REQ-EVAL-021 · DEV_DONE
- 开发 Commit SHA 为 `070117d5a144cf91db99d5f5af358fa58cb6913d`，基线为 `7222496919dc7f976df62a7515c2ec2bc8a449b1`。用 `git diff 7222496..070117d -- agent_eval requirements` 检查实现，报告与脱敏结果另行提交。
- [实测过程与结论](../../docs/Answer-Eval/Investment-Capability-Eval-Report.md) · [配对记录](../../docs/Answer-Eval/investment_capability_v1.jsonl)

## 实现内容与修改文件

| 文件 | 变更 | 对应验收 |
|---|---|---|
| requirements/backlog.md、active/REQ-EVAL-021.md | 修改、新增 | 分配编号、界定范围与验收 |
| agent_eval/cases/investment_capability_v1.jsonl、rubrics/investment_capability_v1.json | 新增 | 48 道题，8 场景 × 3 组 × 2 题，题设要求隔离，七维权重 |
| agent_eval/capability.py | 新增 | 标准 Answer 采集，普通组用同一聊天模型与搜索操作，不加载投研 Skill |
| agent_eval/capability_review.py、capability_report.py | 新增 | 匿名逐题判决、缺失归因、标准评分、配对导出与离线复算 |
| agent_eval/test_capability.py、README.md | 新增、修改 | 定向测试与在线、离线命令 |
| docs/Answer-Eval/Investment-Capability-Eval-Report.md、investment_capability_v1.jsonl | 新增 | 本地服务、费用计量、逐题明细、原文校验与结论 |

## 数据库与架构

无数据库结构变更，无需迁移或回滚。沿用现有 API、队列和标准评估框架，未修改 Core、生产 Agent、历史用例或 Memory Eval。通过本地聊天注册测试账号并写入会话，启动 Worker 时既有保留策略清理了 1,240 条过期事件。没有修改清理策略。停止了本轮三个服务进程，保留原 PostgreSQL。

## 测试情况

1. 既有测试首次因 Windows 默认 pytest 临时目录拒绝访问而有 41 项错误。指定独立的 --basetemp 后基线 205 项通过。
2. `python -m pytest agent_eval/test_capability.py -q -p no:cacheprovider` 及独立临时目录，6 项通过。检查权重、检索与缺失、缓存绑定、配对、URL 脱敏和 B 题的无关字段。
3. `python -m pytest agent_eval -q -p no:cacheprovider --basetemp=.eval_data/REQ-EVAL-021/final-tmp` 共 211 项通过。仅有 pytest-asyncio 默认循环作用域弃用提示。
4. 按 [README](../../agent_eval/README.md) 的专业能力命令实跑 96 份回答和 82 次搜索。正式评分 96/96，两个结果集单独用 --verdicts 重放，results.jsonl 字节一致。公开记录通过 capability_report 复算。B03、B11 的首次判决因无关字段失败，修复后仅对两份原始回答重判。链接脱敏异常经测试覆盖。
5. 按需求由 Codex 本地验证，不涉及独立 QA 签字或合并。

## 已知问题、风险与建议

投研组 89.41 分，普通组 89.92 分。受同源裁判、网页漂移、跨组主体重复和运行开销差异限制。投研组混合题有 5 份漏答题设、2 份计算或口径错误。后续优先检查最终文本是否保留工具调用前的计算及引用来源，不依据本次均分调整生产提示。原始记录保留在本地 .eval_data/REQ-EVAL-021/，公开文件只支持算术复核与来源索引，无法替代完整材料复审。

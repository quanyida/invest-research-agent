# 开发交付报告 · Answer Eval

- REQ-ID 为 REQ-EVAL-004
- 开发分支为 feature/REQ-EVAL-004，基于 main 的 b3b2ab9
- Commit SHA 为 cf1ba60be9f6eda61aa129765bb2566e0dcee1c4

## 实现内容

五类共 20 题。逐条核验标准值、证据、推理、覆盖、时间和追溯，支持模拟校准、文件回放、本地只读回放。输出逐题硬错误、六维分数、四项比率和题型汇总。

## 修改文件

|文件|变更类型|说明|
|---|---|---|
|requirements/backlog.md、active/REQ-EVAL-004.md|修改、新增|登记与验收标准|
|scripts/eval_cases/run_answer_eval.py、answer_eval_cases_v1.jsonl、answer_eval_samples_v1.jsonl|新增|判分、题库、模拟记录|
|tests/test_answer_eval.py|新增|校准、反例和 CLI 测试|
|docs/Answer-Eval/README.md、calibration-v1.md|新增|操作说明与校准结果|

## 数据库变更

无。三个本地数据库连接已验证。回放只读 invest_agent，未修改持久数据。

## 架构决策

独立离线评测脚本，无线上架构变更。

## 测试情况

- `.venv/Scripts/python.exe scripts/eval_cases/run_answer_eval.py --samples --out "$env:TEMP/ae004"` 模拟校准 20/20。另测 A1、D1 与文档单题示例通过。
- `.venv/Scripts/python.exe -m pytest -q tests/test_answer_eval.py tests/test_answer_format_prompt.py tests/test_evidence_ids.py tests/test_evidence_text.py tests/test_markdown_answer_format.py tests/test_sse_evidence_payload.py -p no:cacheprovider --basetemp "$env:TEMP/$([guid]::NewGuid())"` 共 95 项通过。使用独立目录避开默认缓存及临时目录权限问题。
- 本机 55434 只读回放不存在的任务，按预期拒绝。单独事务用临时表复制实际表结构并注入 20 组模拟记录和跨用户、跨租户干扰证据，查询及隔离通过，已回滚。

## 已知问题

检查时 run_results 和 evidence 均为空，未测真实模型表现。规则适用于有结构化事实、单日快照和明确表述的回答。

## 风险

自由改写可能误判。来源可定位不保证上游数据本身正确。真实报告可能含业务数据。

## 下一步建议

WorkBuddy 用独立标注的本地成功任务验收，重点复核跨日期、口径冲突、漏引和拒答误判。

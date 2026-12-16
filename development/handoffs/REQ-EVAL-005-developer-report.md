# REQ-EVAL-005 · 真实聊天采集与验证报告

开发分支 `feature/REQ-EVAL-005`，基线 `83506b9`，代码提交 `e72faaae710e04d5a4b9f09bd77891de31134963`。

## 实现内容与文件

|路径|变更|
|---|---|
|scripts/eval_cases/collect_answer_eval.py、answer_live_v1.jsonl|新增双入口、十题、冻结记录和离线导出|
|scripts/eval_cases/run_answer_eval.py|复用只读连接和事实转换，按事务设置回放作用域|
|tests/test_collect_answer_eval.py|新增 HTTP、隔离、失败、超时与离线测试|
|requirements、docs/Answer-Eval|登记需求和操作说明|

## 数据库与架构

沿用已有接口，不修改服务、表结构或数据库权限。全部连接本机 55434，真实运行产生测试任务和证据等业务记录。测试完成后关闭本次启动的临时进程。

## 开发与测试结果

2026-12-16 使用 [操作说明](../../docs/Answer-Eval/live.md) 中的 agent 路径，采集十道真实单轮问题。队列十题完成，回答九题正常，一题降级。共 404015 Token，运行用量记录工具调用 16 次，工具日志 32 行，模型日志 27 行，平均每题耗时 17.6 秒。47 条证据均有原文，无结构化事实。正常回答的 38 处引用均能定位编号，未验证语义、事实准确性。

- 逐题与数据库二次快照核对回答、用量、证据、工具和模型记录一致。切换为 Q01 身份查询 Q02 的结果和证据，均不可见。
- 9 题正常回答的旧版数据库回放与离线结果一致。完整回放按预期返回 1，保留 Q07 降级和全部原文。测试数据在本机 .eval_data/REQ-EVAL-005/verified/frozen.jsonl，输出在同级 replay 目录。
- `.venv/Scripts/python.exe -m pytest -q tests/test_collect_answer_eval.py tests/test_answer_eval.py tests/test_evidence_ids.py tests/test_evidence_text.py tests/test_sse_evidence_payload.py tests/test_answer_format_prompt.py tests/test_markdown_answer_format.py -p no:cacheprovider --basetemp "$env:TEMP/$([guid]::NewGuid())"` 共 112 项通过。

## 已知问题、风险与下一步

- 外部 API 注册实测返回 500。当前本地 auth_register 由 invest_api 持有，写 tenants 被 FORCE RLS 拒绝，与 infra/sql/api/004_auth_owner.sql 的预期角色配置不同。未擅自改权限。注册、Cookie 和 SSE 仅通过模拟测试，需修复本地认证配置后复测外部路径。
- Q07 三未信安未披露题取得 21 条证据，修订轮未形成完整回答，结果为 degraded，原因为 digest。需独立分析回答生成。
- 可选 web-search MCP 连接失败。当前数据来自已可用的工具。后续应优先从 raw_excerpt 提取可验证断言，并核验引用是否真正支持结论。

## 认证修复后复测

2026-12-16 在本地认证修复后执行 --live api --only Q01。8000 注册、Cookie 会话、聊天 SSE、Worker 和数据库回放链路已跑通，1/1 正常完成，有证据，用时 18718 ms，36027 Token。先前注册故障已解除。此为独立冒烟测试，不计入十题基线。

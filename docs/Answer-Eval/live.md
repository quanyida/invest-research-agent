> 历史文档。旧版独立脚本已移除，当前命令及用例见 [Agent Eval 使用说明](../../agent_eval/README.md)。

# REQ-EVAL-005 · 真实聊天采集与离线回放

从仓库根目录运行，使用项目 Python 3.12 虚拟环境。题库 [answer_live_v1.jsonl](../../scripts/eval_cases/answer_live_v1.jsonl) 含 10 道单轮问题。它没有独立标准答案，不能和 004 的模拟题库混合判分。

## 采集

按[本地服务拓扑](../项目信息-服务与数据库拓扑.md)启动服务。先确认根目录 .env 与 services/memory-service/.env 均指向本机 55434。采集器只读 invest_agent，API、Worker 和记忆服务会按正常流程写入本地业务记录。模型和工具可能产生费用。只使用公开投研问题，不向外部模型发送私密材料。

```powershell
$python = ".venv/Scripts/python.exe"
$batch = ".eval_data/answer-" + (Get-Date -Format yyyyMMdd-HHmmss)
& $python -m scripts.eval_cases.collect_answer_eval --live agent --out $batch
```

- `--live agent` 通过 8001 内部接口创建聊天任务，逐题生成随机租户、用户、会话、消息和幂等请求 ID。覆盖队列、真实 Worker、工具、模型和持久化。没有注册、登录和用户会话历史，不能代替外部入口验收。内部令牌取服务相同的本地开发配置。
- `--live api` 通过 8000 注册随机测试账号，凭 Cookie 发起聊天，从 SSE 读取消息标识。每题独立账号，注册成功后账号和聊天数据会留在本地。两种入口均不会自动切换或重发。首次联调建议加 `--only Q01`。
- `--cases` 可指定每行含 id 和 question 的 UTF-8 JSONL。用 `--only Q01,Q03` 筛选。并发上限 2，每题默认等待 240 秒，可用 `--timeout` 修改。超时结束本地等待，已入队任务可能继续执行。
- 输出须为新目录。采集完成返回 0，出现失败、超时、空答或降级时返回 1。无证据会单独统计。队列完成不等于回答成功，以 run_results 的终态为准。

## 离线导出

```powershell
& $python -m scripts.eval_cases.collect_answer_eval --replay "$batch/frozen.jsonl" --out "$batch-replay"
```

离线导出不读取服务或数据库。每题终态写入 frozen.jsonl 并刷新，包含问题、回答、原始证据行、工具和模型调用记录、时间与用量。异常中断后可导出已写完的记录，分母只含所选文件中的记录。

|文件|用途|
|---|---|
|answers.jsonl|仅正常非空回答，含结构化 facts 与原文 evidence。原文不自动当成已验证事实|
|runs.jsonl|对应任务与作用域，004 的 --runs 可配同题号、同问题的独立 gold 使用|
|summary.json|逐题结果、耗时、Token、未解析引用编号和缺失用量|
|report.md|阅读用汇总。工具调用取 usage，日志行数单独统计|

在本机保管这些文件。原文和工具参数可能包含敏感信息，默认建议放在 Git 忽略的 .eval_data 下。引用解析只检查编号能否定位到本轮记录，不能判断语义支撑关系。

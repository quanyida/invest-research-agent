# REQ-AGENT-023：工具审计和上下文消息管理

- 基线：`5c4cda3`（PR #36 已合并的 main）
- 分支：`fix/req-agent-023-context-tool-trace`
- 实现 Commit：`2bb6e857a61edc4ba2e0fce7d4967dbc74f53613`
- 无数据库迁移。未变更 AgentScope 2.0.12、模型配置、工具契约、前端、API Service 或原工作目录的未提交改动。

## 根因与修改

1. **AKTools 参数**：原来是 `await tool.call(**args)`，但执行结果和失败都传入空字典。现在仍用原参数执行，只把脱敏后的副本传给成功和失败的 EvidenceCollector；现有持久化链路将其写入 JSONB，正常取数参数不变。敏感字段和识别到的认证字符串不进入审计；哈希以脱敏后的值计算。
2. **原问题重放**：原来 `on_model_call` 在当前 reply 含 tool_call 且问题长度 ≤600 字符时再次追加 `UserMsg`。删除追加，保留框架正常维护的用户消息与原生工具消息。仅保留原有出站草稿文字清理，不影响 AgentScope 状态。核对执行入口和历史窗口：本轮原问题从 `reply_stream` 进入，之前真实对话是独立的历史消息。
3. **项目内部补查提示**：框架 `message/_block.py:110` 定义 HintBlock，Agent 在 `agent/_agent.py` 中注入原生时间提醒；`formatter/_openai_formatter.py` 和 `_deepseek_formatter.py` 将 HintBlock 序列化为 `role=user`，不是用户输入。项目原来在每轮出站追加自己的 execution HintBlock。现在不再追加或改挂 system，不新增角色；取证状态仍由已有 Tool Result 表达。保留框架时钟 HintBlock 和项目 system 内的剩余时限。查询数只用于调试，用 `(tool, args_hash)` 去重，忽略错误、非 web 和空结果，不将次数误当覆盖度。

```diff
- ctx.collector.add_outcome(tool.name, {}, outcome, ...)
- ctx.collector.add_error(tool.name, {}, code, ...)
+ ctx.collector.add_outcome(tool.name, audit_args, outcome, ...)
+ ctx.collector.add_error(tool.name, audit_args, code, ...)
- messages.append(UserMsg(name="user", content=question))
- messages.append(AssistantMsg(name="execution", content=[HintBlock(hint=hint)]))
```

## Windows 实测：模型最终 HTTP payload（仅结构）

使用本地 .env 的 DeepSeek V4.1 Flash（Thinking 开启）、真实 AKTools；模型请求出站拦截只提取结构，不保留推理、系统全文或凭证。两次复核，其中最简一次：

| 请求 | 修改前 | 修改后 |
| --- | --- | --- |
| 1 | system → 原问题 → 框架时间 → 项目补查提示 | system → 原问题 → 框架时间 |
| 2 | 同前缀 → A call → A result → 重放原问题 → 项目补查提示 | 同前缀 → A call → A result |
| 3 | 同前缀 → A call/result → B call/result → 重放原问题 → 项目补查提示 | 同前缀 → A call/result → B call/result |

修改前 4/7/9 条，修改后最简运行 3/5/7 条。修改后复测模型主动加了一次接口描述，变成 3/6/8 条（3 次工具调用、3 个对应结果，2 次有效取数），每轮仍只有一份原问题、一个框架时间提醒、零项目补查 Hint。每个 tool_call_id 与对应结果匹配。

| 查询 | 真实参数与审计公用 | 修改后 args_hash | 2026-12-25 收盘（工具返回） |
| --- | --- | --- | --- |
| 上证指数 | name=index_zh_daily_sina, params.symbol=sh000001, offset=-2, max_rows=2 | 0e22dc2b5dc6e108 | 3557.737 |
| 沪深300 | name=index_zh_daily_sina, params.symbol=sh000300, offset=-2, max_rows=2 | e113bb669a5909b5 | 3902.842 |

修改前同一测试的两条审计均为 `{}`、哈希相同。修改后两条参数及哈希通过实际 ORM 映射在 PostgreSQL 会话临时表写入、读回一致；事务回滚，没有把测试数据写入正式表。最终回答引用两条取数结果，分别给出两个日期的收盘价。该验证通过 Agent worker 使用的 `AgentScopeRunner.stream` 入口，不替代浏览器或完整 CFQA 基准。

## 文件与测试

- `.env.example`：调试开关 `AGENT_MESSAGE_TRACE_ENABLED=false`。打开后输出入口、每轮请求、工具调用/返回和最终回答的消息结构；只记录类型、ID、状态或参数数量，不记录原文、参数值、工具输出正文、推理正文。
- `agents/{agentscope_runtime,turn_delivery}.py`：记录结构并删除重放和项目提示。
- `tools/mcp/providers/aktools.py`：审计传入实际业务参数，执行参数及返回契约仍然不变。
- `tests/{test_aktools_mcp,test_turn_delivery_wire,test_execution_quality}.py`：成功/失败参数、哈希、持久化映射、完整双工具 ReAct、OpenAI/DeepSeek 格式和出站草稿保证。
- Windows 全仓 `pytest -q`：**955 passed, 2 skipped**。真实 DeepSeek + AKTools、PostgreSQL 临时表读回额外实测通过。

未改变模型的工具选择策略，未添加去重缓存或调用上限。此修复使重复调用可审计，并移除误导提示；不代表模型绝不会重复查询，也不修复上游缺数据或服务限流。

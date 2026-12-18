# 开发交付报告 · 执行状态与回答质量解耦

- REQ-ID 为 [REQ-AGENT-003](../../requirements/active/REQ-AGENT-003.md)，[原始需求](../../docs/Answer-Eval/降级回答优化.md)
- 分支 `feature/REQ-AGENT-003`，状态 DEV_DONE，待 WorkBuddy 独立验收
- 开发 Commit SHA 为 `e060642bf8d043815b9b05cf03e4bfcff636d2e9`，基线为 `dfee9cb5b2bab04c56cb3cc85651e4da0c5a3407`
- 复核范围用 `git diff dfee9cb e060642bf8d043815b9b05cf03e4bfcff636d2e9`，本报告单独提交

## 实现内容

原链路由 AgentScope 生成回答，Guard 依赖公开证据、按数字匹配改引文、剥离记忆数字，短回答及部分校验异常会触发再生成。二次校验或超时可用证据摘要覆盖正文，消息降级还会计入失败用量。

现链路由 AgentScope 完成回复，取最后一次工具调用后的正文，检查终止原因、空白及明显截断，局部规范或移除本轮引用，写入 Agent DB。记忆服务仅在持久化成功后登记请求索引，原文仍按请求号回读。SSE 修复时重置草稿，done.answer 与入库一致。API 按请求号对账，历史只接受 done。失败或取消可重试，成功可重新生成。主动取消使用租户、用户、消息和请求号条件更新，并在同事务撤销 Worker 所有权、发布清空及取消事件。关闭浏览器不等于取消。

- 生命周期为 queued、running、done、failed、cancelled。模型或整轮超时、异常中断、空白和无正文均不提交成功结果。AgentScope 步数耗尽后仍有框架收尾调用，只有交付有效正文才接受。
- meta.answer_quality 取 normal、partial、unverified、insufficient_evidence。取数失败或空结果且无公开证据优先记证据不足，引用或数值疑点其次，存在部分缺口记 partial，其余为 normal。quality_issues 保留并发原因。normal 只代表规则未发现明确问题。
- Tavily HTTP 默认提供原文和证据编号。Raw 只检查编号，识别到带金融单位的数字记录未核验，不删除数字。Fact 模式在有结构化事实时校验单位、符号及显示精度，直接引用冲突附核对提示，不按数值改绑。引用存在与事实支持度分别处理。
- 移除 Guard 的知识/记忆特例、数字白名单、自动改绑和改符号、80 字门槛、修订 Agent、二次成文提示、超时与无证据摘要。没有增加服务、跨库事务或模型评分。保留工具错误码、证据数、校验结果、修复与再生成标记、模型计数、Token 和耗时。公开 memory_context 仅含长度，本地显式开启的评测探针才读取注入文本。

## 数据库变更

沿用 JSONB meta 和文本状态字段。chat_runs 原本只持久化生命周期。API 的 `013_answer_quality.sql` 和 Agent 的 `012_answer_quality.sql` 各在所属库由表所有者执行，把旧 degraded 转为 done、error 转为 failed，保留 legacy_status_003 用于回滚。历史记录缺少新诊断时评测显示 unknown。迁移事务内临时解除 FORCE RLS 后恢复。升级前备份，暂停写入及旧 Worker，分别在两库运行对应脚本，随代码统一切换。回滚先停新写入，分别运行各库 rollback 同名脚本，再切回旧版本。只还原有迁移标记的行。业务库未操作。旧拆库脚本改用服务环境变量，修复缺失 _env 导致的测试收集失败。

## 架构决策

按需求第三至六节调整运行状态和后处理。既有服务边界不变。接口见 [服务契约](../../docs/service-contracts.md)，执行和记忆时序见[架构](../../docs/architecture.md)。

## 测试情况

- 新运行时场景先在旧实现重现 12 失败、2 通过，首轮修复后连同 Worker 定向 16 通过。最终在 Windows、Python 3.12 执行 `.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q --tb=short --basetemp=.cache/pytest003-reg5 tests agent_eval`，685 通过，1 条 Starlette 弃用警告，22.20 秒。指定独立临时目录解决系统 pytest 目录权限问题。`node --check static/assets/app.js` 与 `git diff --cached --check` 通过。
- 场景 1–3 和 7–14 由 test_timeout_fallback、test_run_worker_finalize、test_session_events_batching、test_agent_internal_api 等覆盖。场景 4–6、9、17 由 test_raw_citations、test_paren_citations、test_verify、test_http_skills 及冻结对照覆盖。场景 15 检查历史、重试、重新生成、对账、记忆登记和旧 Worker 写入围栏。场景 16 见下方两套离线评测。
- 隔离 PostgreSQL 16.10 校验两份迁移及回滚，Agent 使用项目表，API 使用最小 messages 测试表。取消覆盖 queued、running、done、错误用户、过期请求、重复取消、租约撤销与事件回读。普通聊天和深研分别用真实 AgentScope、固定模型、隔离 Agent 库做冒烟检查，模型各调用 1 次，局部清理后 SSE 与 run_results 一致。临时数据库已停止清理。
- 7 例受控对比使用同一固定模型和实际 AgentScope，模拟概念、记忆、追问、有引用、错引、空检索和工具超时。旧版 done 1/7，6 条被替换，新版 done 7/7，0 条被替换，均按允许清理无效引用比较。模型调用 9→7，单轮平均约 103→62 ms。仅单次本地无网络对照，包含启动抖动，未模拟真实 Token 或模型延迟。
- REQ-EVAL-014/full 的 110 条历史终稿作为 Guard 输入，原状态 83 done、27 degraded。旧 Guard 再处理改写 14 条，新版 0 条。两版引用编号有效率均 537/537。新诊断 87 unverified、23 normal，未补造工具失败记录。历史终稿不能恢复被旧版拦截的原始草稿。
- 使用 `python -m agent_eval score` 和冻结报告内的原 Rubric、原判决离线重评。REQ-EVAL-012/final-memory 共 45 例，17 通过、28 失败。REQ-EVAL-014/final 共 100 例，37 通过、54 失败、9 未知。各组分数和计数均与原报告一致。产物在本地 `.eval_data/REQ-AGENT-003/`，未提交含评测明细的数据。

## 已知问题与风险

未调用真实 LLM、Tavily、线上记忆服务或新裁判，未做浏览器人工联调、生产负载和真实两库升级。真实完成率、错误拦截率、误拦截率、事实准确率、Token 和延迟变化无法据此推断。离线失败仍保留，不能视为全量业务通过。Raw 数值标记偏保守，结构化近邻匹配无法证明币种、主体、报告期、派生公式或来源支持度。无法识别所有表面完整的截断。失败调用无供应商用量时无法补算 Token。取消会阻止旧 Worker 提交，正在进行的上游调用可能要到下次租约检查才停止。

## 下一步建议

WorkBuddy 在隔离环境复验前端取消、立即重试、断线重放、跨会话记忆和真实检索，使用同版本题库与新采集回答独立复核事实支持和费用。未合并 main。

## 修改文件

按开发提交列出全部文件，测试场景随契约迁移，未修改评测题库、期望答案和评分阈值。

| 文件 | 类型 |
|---|---|
| `README.md` | 修改 |
| `agent_eval/README.md` | 修改 |
| `agent_eval/api.py` | 修改 |
| `agent_eval/collectors.py` | 修改 |
| `agent_eval/investment_audit.py` | 修改 |
| `agent_eval/investment_report.py` | 修改 |
| `agent_eval/test_api.py` | 修改 |
| `agent_eval/test_investment.py` | 修改 |
| `agent_eval/test_investment_audit.py` | 修改 |
| `agent_eval/test_judge.py` | 修改 |
| `agent_eval/test_reference.py` | 修改 |
| `agent_eval/trace.py` | 修改 |
| `docs/Answer-Eval/降级回答优化.md` | 新增 |
| `docs/architecture.md` | 修改 |
| `docs/service-contracts.md` | 修改 |
| `infra/sql/agent/012_answer_quality.sql` | 新增 |
| `infra/sql/agent/rollback/012_answer_quality.sql` | 新增 |
| `infra/sql/api/013_answer_quality.sql` | 新增 |
| `infra/sql/api/rollback/013_answer_quality.sql` | 新增 |
| `requirements/active/REQ-AGENT-003.md` | 新增 |
| `requirements/backlog.md` | 修改 |
| `scripts/bootstrap_db.py` | 修改 |
| `scripts/migrate_split_db.py` | 修改 |
| `services/agent-service/agent_service/agents/agentscope_runtime.py` | 修改 |
| `services/agent-service/agent_service/agents/answer_format.py` | 修改 |
| `services/agent-service/agent_service/agents/answer_guard.py` | 修改 |
| `services/agent-service/agent_service/agents/context.py` | 修改 |
| `services/agent-service/agent_service/agents/context_probe.py` | 修改 |
| `services/agent-service/agent_service/agents/context_sources.py` | 修改 |
| `services/agent-service/agent_service/agents/history_window.py` | 修改 |
| `services/agent-service/agent_service/agents/memory_service.py` | 修改 |
| `services/agent-service/agent_service/agents/profile_context.py` | 修改 |
| `services/agent-service/agent_service/agents/run_context.py` | 修改 |
| `services/agent-service/agent_service/agents/verify.py` | 修改 |
| `services/agent-service/agent_service/api/internal.py` | 修改 |
| `services/agent-service/agent_service/infrastructure/events/persist.py` | 修改 |
| `services/agent-service/agent_service/infrastructure/queue/run_queue.py` | 修改 |
| `services/agent-service/agent_service/skills/http.py` | 修改 |
| `services/agent-service/agent_service/sse/gateway.py` | 修改 |
| `services/agent-service/agent_service/worker/runner.py` | 修改 |
| `services/api-service/api_service/api/routes/chat.py` | 修改 |
| `services/api-service/api_service/api/routes/internal_history.py` | 修改 |
| `services/api-service/api_service/application/services/submission_recovery.py` | 修改 |
| `services/api-service/api_service/clients/agent_client/client.py` | 修改 |
| `services/api-service/api_service/domain/message_status.py` | 修改 |
| `services/api-service/api_service/domain/message_text.py` | 修改 |
| `static/assets/app.js` | 修改 |
| `tests/test_agent_internal_api.py` | 修改 |
| `tests/test_answer_format_prompt.py` | 修改 |
| `tests/test_citation_support.py` | 修改 |
| `tests/test_frontend_failure_display.py` | 修改 |
| `tests/test_history_client.py` | 修改 |
| `tests/test_history_window.py` | 修改 |
| `tests/test_http_skills.py` | 修改 |
| `tests/test_internal_history.py` | 修改 |
| `tests/test_markdown_answer_format.py` | 修改 |
| `tests/test_paren_citations.py` | 修改 |
| `tests/test_persist_cancel.py` | 修改 |
| `tests/test_raw_citations.py` | 修改 |
| `tests/test_raw_passthrough.py` | 修改 |
| `tests/test_result_reconciliation.py` | 修改 |
| `tests/test_run_results.py` | 修改 |
| `tests/test_session_events_batching.py` | 修改 |
| `tests/test_timeout_fallback.py` | 修改 |
| `tests/test_verify.py` | 修改 |

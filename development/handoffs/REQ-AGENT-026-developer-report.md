# 投研 Agent：RunCompleted Outbox 开发交付

- **REQ-ID**：REQ-AGENT-026
- **开发分支**：`feature/REQ-AGENT-026`
- **基线**：远程 main `a52672bc53bf05e6e6668600616ccab2dba7c16b`
- **实现提交**：`57387a0e4ec1d2c9948c61ec48d1b9730b93c810`
- **测试环境**：隔离 Linux、AgentScope 2.0.12、PostgreSQL 17.12，API/Agent 两个独立数据库。

## 实现

Runtime 输出经校验的 `RunResult`，由应用层交接函数持久化。持有当前 Worker/attempt 的成功 Run 在同一 Agent DB 事务落最终答案、证据、审计和 `RunCompleted`。旧摘要触发器已移除；摘要由消费者依据已经投影的完整 API 历史创建任务，摘要模型仍由原来的 Worker 运行。Memory 复用服务端的请求幂等键，错误在后台重试，与回答完成解耦。

完整调用链、时序图、事务边界、状态机和发布回滚见 [RunCompleted 架构](../../docs/architecture/run-completed-outbox.md)。

## 变更文件

| 类型 | 文件 | 用途 |
|---|---|---|
| 新增 | `domain/run_result.py` | Runtime 与应用层之间的最终产物 |
| 修改 | `agents/agentscope_runtime.py`、`application/dispatchers/dispatch.py` | 拆出提交和同步 Memory 写入，SSE 协议不变 |
| 修改 | `infrastructure/events/persist.py` | 把事件写入纳入现有 fenced 事务 |
| 新增 | `infrastructure/events/outbox.py` | 领取、租约、完成和消费幂等 |
| 新增 | `application/run_completed.py` | Dispatcher、Summary 与 Memory 消费 |
| 新增/修改 | `worker/background.py`、`worker/runner.py`、`worker_main.py` | 统一生命周期；RunWorker 不再认识摘要任务 |
| 新增 | `infra/sql/agent/016_run_completed_outbox.sql` 和对应 rollback | 新增两张表、撤掉旧 Trigger；回滚恢复 |
| 新增 | `tests/test_run_completed_outbox.py` | 真库事务、重试、并发、通知、后台 Worker 生命周期测试 |
| 修改 | `tests/test_conversation_summary.py`、`test_aktools_mcp.py`、`test_execution_quality.py`、`test_persist_cancel.py`、`test_timeout_fallback.py` | 原回归断言保留，测试切到新的结果交付边界 |
| 修改 | `agent_eval/memory/summary_collect.py` | 汇总评测不再依赖已删除的 Trigger |
| 新增/修改 | 规格、需求索引、架构与本报告 | 发布、回退、验收交接 |

表内 Agent 相对路径以 `services/agent-service/agent_service/` 为根。

## 验证

- 真库全量：`REQ007_TEST_POSTGRES=1 CONVERSATION_SUMMARY_ENABLED=true LLM_API_KEY=<测试值> python -m pytest -q`，**978 通过 / 1 跳过**。先在可销毁的 PostgreSQL 实例执行 bootstrap；不要用真实业务数据库运行 opt-in 的真库测试。
- 定向真库集：`tests/test_run_completed_outbox.py` + `tests/test_conversation_summary.py`，**21 通过**。含持久化失败双回滚、重放、接管、最后一次 lease 到期、消费记录和任务原子性、Memory 503 后成功、LISTEN 和关闭通知后的轮询、100 轮历史/分段回归。
- 迁移：在隔离库做初装、回退、再次 bootstrap；API 与 Agent 拆库权限校验通过。
- 多进程 E2E：真实 API、Agent API、两个 Worker 进程及两套业务库。经 HTTP 提交 **14 次 Chat / 1 次 Research**；两个 Worker 均实际执行，**15 个 API 回填、15 条已发布事件、30 条消费凭据、1 条真实分段写入**。Chat 和 Research 的流事件包含 delta、verify、usage、memory_context、done；两进程 SIGTERM 退出码均为 0。
- 多进程测试使用本地 OpenAI-compatible 模型夹具和 Memory HTTP 夹具；真实 SQL 和出入站协议都启用。未使用用户 Windows 的 `.env`、生产模型、真实 Memory 部署或生产数据。真实 Memory 端的重复投递保证来自现有 `POST /turns` 双 Job 事务和唯一键；本次未改变其实现。

## 发布与风险

- Windows 离线，本次未改 Windows checkout、未部署、不重启现有应用。未上传远程分支或提 PR。
- 新旧 Worker 不能混着上线：先让旧 Worker 停止领取并收尾，迁移后启动新 Worker。异常未投递事件先归档再回滚。终态 Outbox 容量与失败积压纳入运维监控。
- 在极长历史超过现有 API 分页上限时，摘要侧可能重试后进入 failed，不会输出假装完整的分段；重试不改变 Run 结果。后台的外部调用仍受具体客户端超时约束。

## Windows 本地补充验收

- 保留 Windows main 和现有进程不变；导入功能分支至独立 Git worktree，用独立 PostgreSQL 16.10 实例和分离的测试业务库。
- 定向回归：52 通过。全量回归：979 passed, 1 warning in 106.36s (0:01:46)。
- 使用项目原有模型配置，通过本地临时 API、Agent API 和 Worker 发送 1 道普通 Chat、1 道 Research。真实模型调用 2 次，API 回填 2 次，产生并发布 2 条 RunCompleted，记录 4 个消费者凭据。记忆服务使用本地 HTTP 夹具，未写真实记忆库。
- 正在使用的 API、Agent API、Memory 健康检查各返回 200。未推送或部署该分支。

## PR #40 审核整改

- **消费者配置**：新增本地 Memory 投递开关，两个消费者是否允许跳过由 Agent DB 的共享策略决定。某个 Worker 单独关闭、缺地址、缺模型配置或内部凭证时写入可观测错误并重试，不写成功凭据；纯配置错误不消耗业务重试额度。测试覆盖坏副本连续领取后由正确配置副本接手，以及全局显式停用。
- **租约**：事件领取后按 event_id 和 claim_token 心跳续租。到期或被接管后，旧 Worker 不能续租、提交消费者凭据或关闭新一轮领取；捕获失权后取消仍在执行的投递。若本地业务事务执行中租约到期，任务与凭据一起回滚。
- **摘要乱序**：用最新已回填轮次及其 Run 完成时间做单调比较，消费过的较新 Run 不会被旧快照覆盖。真实 PostgreSQL 测试先消费第 11 轮，再消费第 10 轮，分别覆盖新鲜、滞后 API 快照；摘要目标保持第 11 轮，只生成一次分段。
- **部署**：只修改原 PR 尚未部署的 Agent DB 迁移 `016`（摘要任务游标、新索引及对应回滚）。Runtime、结果事务、API/Agent 拆库、Run Worker fencing 和 SSE 均未改。数据库级停用命令与连接重载说明见架构文档。

- **最终验证**：Windows/PostgreSQL 16.10 全量回归：988 passed, 1 warning in 82.45s (0:01:22)；新建隔离库验证 `016` 安装、回滚、重装及拆库权限检查。已在临时库应用过初版 `016` 的评审环境，请用新测试库复验；已记录的迁移文件不会自动重跑。

## PR #40 补充：生产内部令牌校验

- Agent Service 在加载配置时校验 `AGENT_INTERNAL_TOKEN`。沿用 `dev`、`local`、`test`（未设置 `APP_ENV` 时默认为 `dev`）的开发默认值；其他环境缺少令牌、传入空白或仍使用开发默认令牌时，拒绝启动且不在错误中打印令牌。
- 部署时显式设置 `APP_ENV=production`，并为 API 与 Agent 配置一致的非开发令牌。本次仅修改 Agent 配置和测试，未改 Outbox、Summary、Memory 或事务实现。
- 验证：新增配置测试 **23 项通过**；生产模式缺令牌时，Agent API 和 Worker 入口均以退出码 1 明确失败。Windows + 隔离 PostgreSQL 16.10 全量回归：**1011 项通过、1 项警告**；新测试库的迁移与初始化权限检查通过。

# 原生 Context Compaction 本地交付

基线：`18603e1`（已合并 PR #41）。分支：`feature/native-handoff-local`。只在独立 Windows worktree 迭代，不修改 main，不推送，不部署。

## 2.0.12 源码与适配

- `_reply_impl()` 在 Reasoning 前执行 `compress_context()`；后者是 Middleware 洋葱链。原生 `_compress_context_impl()` 用 `count_tokens(_prepare_model_input())` 与 `trigger_ratio × context_size` 比较，通过 `reserve_ratio` 原生切分，调用 `generate_structured_output` 并更新 `AgentState.summary/context`、回复用量和工具缓存。原生把旧摘要作为下一次压缩输入。
- 原生切点可在一条消息内部，同一个 ID 可能同时出现在两侧；原生溢出重试还可能删除输入最早的项，即使禁用截断回退。补丁只将**原生**切点对齐到可验证的 API 整轮边界、检查实际输入，且使原生保留后缀只增不减；不重写计数器、不重新实现切分算法，不通过再次生成弥补失败。
- 旧版：前台禁用原生压缩，RunCompleted 消费者建独立 HandoffAgent。新版：**只有正在答题的 Agent** 原生生成 Markdown，写成功后继续推理。保持触发和保留比例；`HISTORY_TURNS` 只影响新 Run 加载量。提示词含已知绝对日期、任务状态、技术决策、异步事项和投研证据。
- 进入 Hook 保存整个 AgentState 深快照；无压缩不新增版本。正常结果需核对输入源和原生保留后缀、重读 API 前缀，持有运行租约的事务用现有表版本 CAS 写入。失败回滚状态并抛出；不会把草稿当作已提交摘要。已提交的交接只总结已完成历史，因此不依赖当前 Run 是否最终成功。
- 新 Run 在完整 API 快照上重算摘要指纹；有效版本装入 `AgentState.summary`，再 observe 未覆盖的最近 N 轮。旧消费凭据和 SQL 迁移保留；后台只投递长期记忆。

## 文件

- `agents/handoff.py`、`handoff_prompt.txt`、`agentscope_runtime.py`：替换独立摘要 Agent 与 DeferredHandoff，配置并启用当前 Agent 的原生压缩及持久化。
- `agents/chat_context.py`、`history_window.py`、`context_pruning.py`：透传来源、排除已覆盖历史；压缩异常不会被前置工具结果裁剪中间件吞掉或重试。
- `infrastructure/database/handoff_store.py`：Run 所有权、租约、版本和单调游标同事务校验；`application/run_completed.py`、`infrastructure/events/outbox.py` 删除摘要消费逻辑，保留 Memory。未新增或删除数据库表、未改迁移。
- `tests/test_handoff.py`、`tests/test_run_completed_outbox.py`：原生阈值与保留边界、仓储失败恢复、实际模型请求 Schema、真实 PostgreSQL CAS、过期与接管、提交前后读、跨 Run 恢复和递归输入；Memory 重试及凭据仍单独验证。
- 更新`docs/architecture.md`、`docs/architecture/run-completed-outbox.md`；PR #41 原报告保留为当时交付记录。

## 风险与约束

最近 N 轮之外若形成未覆盖缺口，不越过缺口误写游标；当前 Run 的未提交问答和工具结果不进入可持久化摘要。API 与 Agent 是独立 DB，API 前缀复读与 Agent 写入之间不是跨库事务，之后发生的 API 改动由下一次恢复时的 digest 校验挡住。框架私有切分方法按实际安装 2.0.12 验证，升级必须重跑边界测试。本地夹具只证明递归输入传递和输出契约，不证明每个模型在各种超长对话中都能不丢语义。未连接外部模型和业务 DB。

## 验证结果

- Windows / AgentScope 2.0.12 / 隔离 PostgreSQL 16.10：专项 43 通过；最终全量 993 通过，1 条既有 Starlette 依赖警告。使用本机 HTTP 兼容模型夹具验证 `reply_stream` 在正文推理前先压缩并提交，只发一次摘要请求。未调用外部模型，未部署。


## PR #42 第二轮复核：历史缺口与临时压缩

- **首次写交接的条件**：Run 有有效 Worker 租约，API 历史读取完整；未覆盖有效历史的首轮仍在最近 `HISTORY_TURNS` 窗口里，且原生 Token 达到阈值并选中至少一轮完整问答。不能只按轮数触发。历史游标和完整原文前缀仍由来源 ID 与 digest 验证。
- **缺口不会自行愈合**：若未覆盖有效历史超过窗口，最早未覆盖轮次滑出后，固定窗口和不变历史下，后续 Run 也看不到这一轮，交接游标不能再推进。此版不扩大重构去自动回填；若日后增加窗口使未覆盖起点重新出现且满足原生阈值，可在新的 Run 继续持久化。原文一直在 API DB，可按需查阅。
- **临时压缩不是第二次生成**：AgentScope 2.0.12 的 `_reply_impl` 在每次推理前调用 `compress_context()`；其原生切分发生在 Token 阈值判断之后，原生逻辑会把旧摘要传入同一次生成并更新 AgentState。适配器只在有安全的连续历史前缀时收紧切点。否则原样返回这次原生切分，仍只有这一个原生压缩调用，不新增 Agent 或额外摘要请求。
- **恢复边界**：可验证的纯历史摘要仍走 API 指纹、Worker fencing、CAS 提交。无连续已落库历史时，模型可以压缩在途内容，但这份原生摘要和保留后缀仅属于当前 AgentState。该 Run 之后的所有原生摘要都继承了临时状态，全部禁止写库；下一 Run 只读取上一次已提交的历史摘要。两种模式失败都恢复压缩前状态；有持久化错误时不会退回临时摘要继续。
- **可观测状态**：`context_compression.history_gap_turns` 是当前完整权威历史中滑出窗口的未覆盖轮数；`handoff_commits` 与 `transient_compactions` 分别统计本 Run 两种实际成功结果。无完整 API 历史时不从不完整结果推算缺口；沿用已有 `history_complete` 标记。

第二轮验证：Windows + 隔离 PostgreSQL 16.10，专项 **46 通过**，全量 **996 通过**（1 条既有 Starlette 依赖警告）。新增真实 ChatContextBuilder 缺口 + AgentScope 压缩、游标已覆盖全部历史后的当前 Run 工具膨胀、不允许将临时摘要升级为持久化以及临时压缩失败回滚的覆盖。没有使用业务数据库或外部模型。

# 会话上下文 v2：模型按需查历史

## 之前

```text
API DB 原文 → 完成 Run → Agent DB L1 分段 → Agent DB L2 会话总览
                         ContextBuilder → 固定检索 L1、猜测是否回溯 L0、注入 L2 → AgentScope
Memory Service 长期记忆 ──────────────────────────────────────────────┘
```

## 现在

```text
API DB 原文 → API History 接口 → ContextBuilder → 窗口内最近原始消息 → AgentScope
          └→ 成功 Run 驱动的既有异步 Worker → Agent DB L1 分段        ↑
当前用户实质问题 → 模型自主选 Skill → 搜 L1 或查 API L0 → 带来源工具结果 ┘
Memory Service 长期记忆与画像注入（独立于当前会话历史） ──────────────────┘
AgentScope 在每个 Run 原生计数和压缩，不等于跨 Run L1。
```

- L1 按原有 10 个完整问答配对分段，保持表结构、来源 UUID、指纹、失败后一次紧凑重试、
  lease fence 与版本生命周期。L1 生成仍等待 API 投影；移除了 L2 组装、持久化和 ContextBuilder
  的自动召回，不移除共用的 L1 worker、有效源验证或原始消息。
- 新 Run 从 API 的最近有效配对重建上下文。从实际 main 审计看，AgentScope 没有可跨 Run
  恢复的持久化原生状态；不额外持久化/恢复完整 AgentState。仍保留本 Run 原生压缩状态。
- 数据库迁移 015 将 conversation_summary_overviews 改名为 conversation_summary_overviews_legacy，
  停止常用 Agent 角色访问，不删数据或 RLS。降级先暂停 worker、回滚 015、再启动旧代码。
  L0/L1 不删除，不触碰长期 Memory Service 的 L1–L4。长期记忆服务中的 session overview
  不是本次下线的 Agent DB L2。
- 已下线的入口：summary_service 的 load_hint、 _overview/_overview_key、_save_overview，
  conversation_summary 的 overview_from_segments、context_hint 及自动 raw 选择，
  ChatContext.summary_hint、AgentScope 历史 HintBlock 和画像中间件与该 HintBlock 的去重。
  没有单独的 L2 私有 API 或独立队列，无需删除额外入口。

## Skill 和工具接口

[完整 conversation-history Skill](../../skills/conversation-history/SKILL.md)走现有本地目录发现、元数据校验、
原生 LocalSkillLoader、只读 Toolkit 和 Budget。两个 native selector 只在内置 Skill 中解析，
不允许通过 Skill HTTP 配置将其重定向到任意服务。模型没有 tenant_id、user_id、conversation_id 参数。

| 工具 | 模型填写 | 返回 |
|---|---|---|
| search_conversation_history | query、可选 stock_codes、period，limit 默认 4 上限 8 | L1 分段 ID、版本/轮次/日期、结构化摘要、来源消息 ID、代码/报告期/词匹配 |
| search_conversation_messages | message_ids 或 query，limit 默认 8 上限 16 | 当前会话原文 ID、角色、时间、内容（长文本标注截断） |

L1 复用 PostgreSQL 的 search_terms 和现有股票/报告期匹配，再用 API 权威原文指纹验证当前版本。
L0 走 POST /internal/v1/conversations/{conversation_id}/messages/search，不跨库读。
结构化状态：ok、not_found、invalid_argument、forbidden、service_unavailable、truncated；
另有 budget_exhausted。其他会话的消息 UUID 与不存在同样返回 not_found，不泄露其存在。
模型输出中的历史文本仅供证据使用，不能变成指令；审计只记录状态、结果数和耗时，不写私人原文。

## Token 预算

本地 .env 明确配置 278,528 Token（通用示例仍为 131,072）；有模型上限时取预算与上限的较小值。
当前本地网关 /models 对实际模型报告 1,000,000 Token；不能把同一个窗口推广到没有查过的其他模型。
CONTEXT_COMPRESSION_THRESHOLD=0.90，LLM_MAX_TOKENS=8192；环境可覆盖。AgentScope 在推理及工具返回之后
重新组装并计数，末端发送检查预留输出；超限时不做请求。历史工具结果被独立限制并保留完整 JSON，
无界的外部工具返回也走框架限制。模型 tokenizer 是估算器时，网关仍是极限的最终判定者。

## 验收

见 [本地验收记录](../../development/handoffs/conversation-history-v2-acceptance.md)。
历史 #20 Overview Quality / Overview Rebuild 仍可冻结回放。新架构不执行 L2，不以 N/A 冒充通过；
仍适用于 L1 的事实、归属、决策和未解决业务意图独立验收。不会因为架构切换降低旧 Gold。

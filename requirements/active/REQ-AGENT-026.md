# REQ-AGENT-026：RunCompleted Outbox 与 Runtime 边界

- 状态：DEV_DONE
- 基线：main `a52672b`
- 入口：Agent Worker 的 Chat / Research。保留 API 和 Agent 拆库边界。

## 目标

将 Run 持久化移到应用执行边界；使摘要和记忆通过可靠 RunCompleted 独立运行。复用 PostgreSQL 和现有任务表，不加消息队列，也不重写 AgentScope 或 SSE。

## 验收

1. 普通对话与深度研究能正常生成并交付；保留流式事件、研究进展、证据、审计、校验和上下文。
2. 成功 Run、结果和独一 Outbox 原子提交；取消、失败、旧租约与数据库回滚不发事件。
3. 多实例 SKIP LOCKED、安全接管、带上限重试；NOTIFY 丢失时轮询恢复。
4. 摘要基于完整 API 历史及实际覆盖，幂等建任务；记忆复用现有幂等 HTTP 接收，不阻塞回答。
5. 后台任务在统一进程入口启动、独立监督并处理退出。提供可回退迁移与测试记录。

设计与发布顺序见 [运行与事件架构](../../docs/architecture/run-completed-outbox.md)。

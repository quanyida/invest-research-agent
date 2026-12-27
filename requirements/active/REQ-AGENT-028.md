# REQ-AGENT-028：Claim–Evidence 绑定（第一阶段）

状态：DEV_DONE

## 目标与边界

在 Answer Guard 中确定性地把最终模型回答的候选陈述与当前 Run 的引用编号绑定。结果经现有 RunResult.meta.verify.claims 交付，不改回答正文、证据编号、前端或数据库结构。保持既有引用过滤、数值和复算校验。没有新的模型调用、来源评分或语义支持判断，不改 Agent Loop、Compaction 或 Memory。

## 验收

- 按文档顺序生成 Run 内唯一的 C001、C002 等，保留陈述原文，不包含分隔符和引用标记。
- linked 表示本轮可解析的引用全部存在；unlinked 表示无可解析编号；invalid_reference 表示至少一个编号无法解析到本轮证据。无效编号保留在关联诊断，但仍由原 Guard 从最终正文移除。
- 多引用按文中顺序去重；更换证据列表顺序不改变结果。复合句作用域不明确时保留在一个候选里，记录问题，不给子句分配证据。
- 标题、代码块、纯标签和 Markdown 表头不单独生成 Claim；表格以数据行为单位。
- 运行 Claim 专项、MCP 工具到 RunResult 的集成用例，以及 Guard、持久化、SSE、前端兼容回归。

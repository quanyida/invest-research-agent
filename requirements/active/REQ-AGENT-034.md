# REQ-AGENT-034：Source 归属与 Evidence 精确去重

- 基线：a464aba（PR #47 已合并）。优先级 P0，状态 DEV_DONE。
- 目标：同一文件按一个来源显示；原文证据仍独立可引用。跨工具只复用同源、同位置、同原始内容的 Evidence。
- 边界：不迁移数据库，不改 Evidence 引用协议、Claim Checker、Calculation Receipt 或 Fact 生成；不做模糊匹配。
- 验收：文件跨工具共享 Source，位置/内容/版本/权限变化不误合并；网页与 API 身份互不干扰；去重后保留调用审计；SSE、历史消息与原引用兼容。
- 测试：文件 Workspace、Source/Collector、浏览器来源分组、真实 PostgreSQL 历史与审计、Claim/Receipt 原行为及全量回归。
- 变更历史：v1，2026-12-28，新增独立来源身份、Run 内精确复用和增量展示。

# 声明式 HTTP 工具
固定工具均从 [统一工具注册表](agent-tool-registry.md) 加载。工具的 `operation` 声明 method、path、body 和 response，底层继续使用现有只读 HTTP adapter。

- 路径必须来自受控连接的白名单。禁止动态 URL、自定义请求头和脚本。仅允许 GET 查询参数或 POST JSON，禁止重定向。
- 参数默认值在校验前填入；可选缺省参数不发送。映射仅支持顶层 `$args.x` / `$response.x`。租户、用户、会话身份由 Run 提供，不出现在模型参数或自定义 body 中。
- 内置连接：Tavily 用 `TAVILY_API_KEY`，默认关；Memory 用 `MEMORY_SERVICE_URL`；API 用 `API_SERVICE_URL` 和 `AGENT_INTERNAL_TOKEN`。新增连接可用现有 `SKILL_SERVICES_JSON`，例如 `{"demo":{"url":"https://example.org","allow":["GET /lookup"],"token_env":"DEMO_TOKEN"}}`。
- 旧自定义 `tool_configs/<name>/http.json` 不再被扫描。把参数与说明迁到 `registry.yaml` 的 `input_schema` / `description`，连接和映射放到 `operation`。秘密仍留在部署环境，重启 Worker 后生效。
- AKShare 走官方 MCP（AgentScope 原生注册），不使用这种 HTTP 模板。可用 `AKTOOLS_MCP_ENABLED=false` 关闭。其 `/mcp` 地址和可选 Bearer Token 分别由 `AKTOOLS_MCP_URL`、`AKTOOLS_MCP_TOKEN` 提供。告警只写 Server 名和异常类型。

详见[会话历史](conversation-history-tools.md)、[长期记忆召回](memory-recall-tools.md)、[公开网页检索](web-search-tool.md)。

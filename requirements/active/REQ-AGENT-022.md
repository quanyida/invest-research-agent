# REQ-AGENT-022：Agent 工具体系配置化与目录规范化

在含 PR #35 的最新 main 上迁移全部现有运行时工具，把原生工具描述、JSON Schema、开关、执行策略和实现绑定收敛到 Agent Service 的 registry.yaml。Provider 工具的入参契约以 MCP Server 为准；Skill 由 AgentScope 按需向模型提供全文。保持所有已注册名称、既有参数和结果、权限、超时、预算、文件证据以及动态 Run Context。不恢复已下线工具或默认启用 Tavily。

- 工具按原生 Tool、工作流 Skill 和外部 MCP 区分，由同一 Loader 校验和装配。Worker 遇到无效部署配置启动失败；外部 MCP 不可用时降级，其他工具继续工作。
- 普通 Python 工具、工作流 Skill 和 MCP Provider 都不需要修改 agentscope_runtime.py；未被显式暴露的内部能力不进入 LLM。
- 不修改 Agent Loop、业务 API 契约、Memory Service、数据库或 AgentScope 版本。
- 验收：配置异常及禁用/内部隔离、真实 AgentScope 装配（chat/research）、迁移前后参数对比、Skill 渐进披露、MCP 发现和异常、现有 File Workspace/Tavily/历史/记忆回归。独立分支、交付报告和 PR。

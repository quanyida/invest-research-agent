# 金融数据中台：Agent 原生 MCP 接入

中台独立运行；现有 Agent 默认不启用中台，也不更改 API、Agent Loop 或数据库。先启动中台服务，在 Agent 部署环境设置：

```dotenv
INVESTMENT_DATA_MCP_ENABLED=true
INVESTMENT_DATA_MCP_URL=http://127.0.0.1:8093/mcp
INVESTMENT_DATA_MCP_TOKEN=
```

URL 使用部署实际监听地址（示例端口请按中台配置替换）。独立服务仅监听回环地址，应用自身不校验 Bearer Token；默认仅供同主机可信进程使用，Token 留空。若已通过独立认证的 HTTPS 代理接入，可配置 Agent 端转发 Token；它不进模型参数，带 Token 的非回环 HTTP 连接会被拒绝。重启 Agent Worker 后生效。需要回退时把开关设为 false 并重启；原 AKTools 默认配置保持不变，两组工具由不同前缀区分。

AgentScope 2.0.12 使用 native MCPClient 和 Toolkit 的无状态 Streamable HTTP，同现有 MCP 一样使用每轮 allowlist、读取权限、预算、超时、脱敏和结果长度限制。中台额外注册的两个工作流 Skill 首轮只提供名称和描述，正文由现有阅读器按需读取；保留 SKILL_CONTEXT_ENABLED 总开关。

Agent 工具名统一前缀 `mcp__investment_data__`。接口检索和描述先确定官方接口及其每接口参数合同，再调用结构化取数。公告和研报发现只返回可信下载引用，下载生成文档 ID 后再搜索定位并读取正文。正式可引用证据来自结构化取数和正文读取；检索、发现、下载与定位本身不作为原文证据。正文片段保留页或工作表行定位。中台不生成 Evidence ID、不写业务数据库；既有 Agent EvidenceCollector 仍负责编号和交付。

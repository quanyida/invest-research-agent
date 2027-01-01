# Agent 工具注册表（REQ-AGENT-022）

> 2027-01-01：当前全量原生金融 MCP 模式为 41 个金融 MCP + 9 个本地/框架 Tool（含 Skill 阅读器）= 50 个。四个本地 File Workspace 工具已删除，历史说明及缓存维护代码保留。

[registry.yaml](../services/agent-service/agent_service/tools/registry.yaml) 是部署配置。Worker 启动时安全加载并校验；不监听文件热更新，修改后重启 Worker。API 的原有工具目录接口只读同一份声明，不导入 AgentScope 或业务实现。不会把工具描述追加到 System。

## 清单和迁移

| 类别 | 工具名 | 旧入口 → 新实现 | 条件 |
|---|---|---|---|
| 会话历史 | `search_conversation_messages` | conversation-history/http.json → `tools/tool/context/history.py` | 现有 Run 权限，当前会话 |
| 私人召回 | `memory_search`、`knowledge_search`、`memory_page`、`session_overview`、`conversation_search`、`conversation_read` | memory-recall/http.json → `tools/tool/http.py` | 原有 Memory/API 地址、身份与权限 |
| 网页搜索 | `web_search` | web-search/http.json → `tools/tool/http.py` | `WEB_SEARCH_ENABLED=1`；默认关闭 |
| File Workspace（已下线） | ~~`download_file`、`grep`、`read_file`、`list_files`~~ | 删除专用注册与 Tool adapter；保留历史文件兼容及离线维护 | 金融文档统一经中台 MCP，不清理数据 |
| AKShare（仅中台关闭时的旧配置） | `mcp__aktools__search_interfaces`、`mcp__aktools__describe_interface`、`mcp__aktools__get_data` | 原生 `MCPClient → Toolkit(mcps=…)` | 只读 MCP 服务可用，且通过 YAML 白名单 |
| 金融中台 | 41 个原生 MCP（37 结构化 + 4 文档） | AgentScope MCPClient/Toolkit；业务查询有明确 view，底层 392 接口不直接暴露 | INVESTMENT_DATA_MCP_ENABLED=true、INVESTMENT_DATA_NATIVE_MCP_ENABLED=true |
| 工作流 Skill | 无默认内置 Skill；启用时仅有框架的 `Skill` 阅读器 | 根目录扫描 → `tools/skill/` + 显式声明 | `SKILL_CONTEXT_ENABLED` 未关闭 |
| 已退役 | `read_filing_pdf`、`get_financial_facts`、`search_conversation_history` | 不注册 | PDF 解析与旧证据仍兼容 |

除退役的本地文件工具外，其余工具的模型参数 Schema、输出、审计和证据结构保持不变。原生 MCP 参数 Schema 使用 Server discovery；历史工具只补缺失上下文。金融文档通过中台发现、下载、定位和读取，公告链接不等于正文。市场、日期范围和返回字段以接口说明为准。

## 新增原生 Python Tool

在 `tools/tool/` 下放可导入的实现。默认 `binding: handler` 调用 `async def lookup(ctx, /, **args)`，返回 AgentScope `ToolChunk`；Loader 注入当前 Run 校验 Schema、权限、预算及超时。现有 HTTP 操作用 `operation` 与原适配器。不要让业务工具自己定义另一份输入 Schema。给任何写操作增加新的授权流程之前，不要把它暴露给模型。

```yaml
name: example_market_data
type: tool
category: akshare
enabled: false
description: 查询示例市场数据；不查询未支持的市场或隐私数据。
use_cases: [按市场和证券代码查经审核的数据]
avoid_cases: [本地文件搜索]
workflow: 核对市场和代码，再取数
constraints: [不把用户身份作为工具参数]
implementation:
  module: agent_service.tools.tool.akshare.example
  function: lookup
input_schema:
  type: object
  additionalProperties: false
  required: [ticker]
  properties:
    ticker: {type: string, minLength: 1}
exposure: {llm: true, internal: false}
execution: {timeout_seconds: 5, retry: 0}
```

可选 `enabled_env` 引用布尔开关，而不复制配置值。既有工具用 `settings.tool_timeout_seconds` 读取原配置，并继续受本轮剩余时长约束；`retry: 0` 保留既有行为，目前不支持额外重试。YAML 为部署者维护，不接受模型或用户动态上传的 Python 模块路径。

## 新增 Skill 或 MCP Server

- Skill：添加 `skill/<name>/SKILL.md`，在 `skills` 声明 `{name: <name>, path: <name>, enabled: true}`；front matter 的 name 要匹配、description 不能为空。使用 AgentScope `LocalSkillLoader`：磁盘文件可被框架预读，但**初次请求只把简介发给模型**，只有通过 `Skill` 阅读器才在工具结果中提供正文。不会因此注册新业务工具，或无条件注入全文；旧 SKILL.md 需迁入新目录并声明。
- MCP：在 `mcp` 声明 Server 名、`enabled` / `enabled_env`、`url_env`、可选 `token_env`、`transport: http_mcp`、`is_stateful: false`、发现及执行超时、工具白名单。AKTools 默认随 URL 启用；用 `AKTOOLS_MCP_ENABLED=false` 显式关闭。非回环地址携带 Token 时必须用 HTTPS。
- Loader 构造 AgentScope 2.0.12 原生 MCPClient，并把客户端交给 `Toolkit(mcps=…)`。项目只在目录发现阶段校验远端 Schema 和只读注解，按 Run 缓存原生 MCPTool；不创建常驻 MCP Session，不用 FunctionTool 代理执行。不可用时只退出该 Server 的工具，不阻断其他工具。
- 原生 ToolMiddleware 在实际执行前后做预算、时限、参数脱敏、统一错误、结果上限及证据采集。`result_policy: aktools` 让 `get_data` 的真实行结果产出 EvidenceCollector 引用；空结果、目录工具和失败不产生公开引用。2.0.12 的 MCPClient 工厂没有传入 ToolMiddleware 的参数，因此对返回的原生工具集中挂一次中间件；调用、内容转换及工具结果累计仍由框架完成。
- Worker 在创建 `Agent` 前通过 `ToolLoader.toolkit(ctx)` 构建真实 `Toolkit`。按 Run 核对权限、启用条件、预算与身份；配置与实现绑定可缓存，工具实例及审计缓存不跨 Run 共享。重名、错误配置、失效的实现路径启动时报错，不静默跳过。

## Harness 边界

`exposure.llm` 与 `exposure.internal` 互斥。后者可以查询注册元数据，但不会进入模型的工具列表。压缩、预算、State 保存、Memory Extract/Job、EvidenceCollector 继续由现有内部代码控制，没有为了配置统一而添加新的模型调用入口。API、数据库、Agent Loop、Memory Service 与两种 grep 后端的行为不变。

## 金融业务查询（REQ-AGENT-040）

PR61 将统一 registry 收敛为 41 个 MCP（37 结构化查询 + 4 文档），全量原生模式直接注册、无需 Jev 或动态发现。兼容的 Skill + Scripts 开关仍可用，但实际本地运行的是原生模式。原始来源包与业务契约详见 [中台API](../services/investment-data-platform/docs/api-reference.md)。PR59/60 等历史记录仅作原版本基线。

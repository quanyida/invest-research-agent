# REQ-AGENT-025：AKTools 原生 MCP 注册

- 基线：main `ef6863f`（PR #38 已合并）
- 分支：`feature/REQ-AGENT-025`
- 代码 Commit：3d196b251c3a4e17ef678979505c474b1c805dc7。
- AgentScope 锁定为 2.0.12；无依赖、数据库结构、API 或前端改动。

## 调用链

旧：MCPClient.list_tools → 项目 AKTools provider → FunctionTool → Toolkit。
新：registry.yaml → Loader → 原生 MCPClient → Toolkit(mcps=...) → 原生 MCPTool → 官方 Streamable HTTP MCP。

```python
client = RegistryMCPClient(
    name=spec["name"], is_stateful=False,
    enable_tools=["search_interfaces", "describe_interface", "get_data"],
    stream_progress=False, mcp_config=HttpMCPConfig(url=url, type="http_mcp", headers=headers),
)
return Toolkit(tools=local, mcps=[client], skills_or_loaders=skills)
```

以上白名单来自 registry.yaml，不在代码中写死；地址及 Bearer Token 从 env 解析，`AKTOOLS_MCP_ENABLED=false` 关闭，未配置开关时兼容旧 .env。非回环带凭证必须使用 HTTPS。启动发现和执行超时独立；发现失败只跳过该 MCP，不拖住本地工具。每 Run 缓存一次目录，不缓存活动连接；原生客户端每次调用建立临时 Session。只接受原生只读注解及合法 Schema；不向模型透露凭证，也不把整个 AKShare 接口目录预注入。

## 治理与证据

AgentScope 2.0.12 的 `MCPTool` 支持 `ToolMiddlewareBase.on_tool_call`，但 `MCPClient.get_tool` 未暴露中间件注入参数。在发现边界对框架返回的原生 MCPTool 集中挂载一次 `_middlewares`；这是唯一版本绑定的私有挂载点，没有重建或继承工具、修改框架源码或复制 MCP 调用方法。Toolkit 仍产生 tool schema，执行、参数修复和结果配对由框架完成。

Tool Middleware 在原生转换后的最后一个 `ToolChunk` 上读取 `TextBlock` 并解析 AKTools JSON；仅 `get_data` 的有效行产出公开证据，空行/失败不产生引用。沿用 EvidenceCollector 的观测正文、E 编号、上下文字符上限、预算、超时与统一错误码。审计基于框架实际传入的参数，保留修复后的值与 args_hash，并脱敏凭证字段。模型参数在框架前置校验失败时不会进入中间件，故收到原生结束事件后补一条脱敏拒绝审计，不连接上游，不重复扣预算。

原生 MCPTool 不标记为并发安全，沿用框架自身调度。没有全局限制工具次数，也没有声称修复 Windows AKTools 跨进程并发崩溃。

## 文件

- 删除：`tools/mcp/providers/aktools.py`（原发现及 FunctionTool 包装）。
- 实现：`tools/loader.py`、`tools/mcp/{client,middleware}.py`、`tools/{registry.yaml,validators.py}`、`agents/{run_context,agentscope_runtime}.py`。
- 配置/说明：`.env.example`、`docs/{agent-tool-registry,http-skills}.md`。
- 测试：`tests/{test_aktools_mcp,test_tool_registry}.py`。

## 验收

- 目标模块回归：34 项通过。

- 目标用例覆盖官方三工具、真实 MCP schema/原生 TextBlock 转换、连接异常、只读与白名单、参数修复/拒绝和脱敏、预算/超时/结果限长、空结果、证据与引用、调用参数持久化、多 Run 和会话隔离。
- Windows 本地隔离服务用真实官方 AKTools HTTP MCP 测通 search_interfaces / describe_interface / get_data。用本地 .env 的模型执行上证指数题，经真实 API、Agent Worker、PostgreSQL 与历史消息读回，成功产生证据引用；同一隔离服务的两份 native client 在各 Run 中独立发现和审计。
- 官方服务接入参考：[AKShare AI 助手（MCP）](https://akshare.akfamily.xyz/mcp.html)。具体框架 API 以 Windows 项目虚拟环境安装的 2.0.12 源码为准。

- 同时运行两个独立 Agent Worker 进程，共用一个官方 AKTools HTTP 端点。进程 A 成功查目录、说明及上证收盘，进程 B 同时独立读取接口说明；两轮均完成，数据库工具审计按请求独立，B 不含 A 的取数记录。
- 最终 Windows 全仓回归：968 passed，2 skipped。工作目录 main 未修改、运行中服务未重启。

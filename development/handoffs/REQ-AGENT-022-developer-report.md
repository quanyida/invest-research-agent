# 开发交付报告：Agent 工具体系配置化与目录规范化

- REQ-ID：REQ-AGENT-022
- 分支：`feature/REQ-AGENT-022`
- 起点：`cd2e066170c3e990f154533e99ddb097469f3b8f`（含 PR #35）
- 已测试实现 Commit：`670b2cab34c10115177a4b76e867b89ea15a24f3`（报告提交在其后）

## 实现和迁移

Linux 上以 AgentScope 2.0.12 实际安装源码确认：`FunctionTool` 接受显式 `input_schema` 与权限；`Toolkit` 接受工具列表和 `LocalSkillLoader`；`MCPClient.list_tools()` 暴露 Server 提供的 Schema。Skill 的磁盘文件可以预读，模型初始只看到简介，通过框架阅读器再获得正文。

- **新增** `tools/registry.yaml`、`loader.py`、`registry.py`、`validators.py`、`mcp/client.py`、`skill/`、共享 `packages/tool_manifest.py`、迁移文档和测试夹具。
- **迁移** 历史工具至 `tools/tool/context/history.py`，HTTP 适配器至 `tools/tool/http.py`，File Workspace 注册适配器至 `tools/tool/file_workspace/adapter.py`，AKTools 至 `tools/mcp/providers/aktools.py`。三份旧说明移到 `docs/`。
- **调整** Agent 装配、Run 能力快照、工具进展提示、Worker 启动校验、旧工具目录的读数据路径及镜像依赖。迁移清单见 [Agent 工具注册表](../../docs/agent-tool-registry.md)。
- **移除** 旧 `tool_configs/*/http.json`、`packages/local_skills.py` 和逐个注册的 Runtime 逻辑。未恢复 `read_filing_pdf` 或 `get_financial_facts`。Tavily 继续默认关闭。
- **不变** 无 DB 变更。Agent Loop、Memory Service、API 契约、System 业务提示词、文件工作区策略及 grep 默认后端不变。

## 已验证

- 定向注册测试 18/18；Linux 全量回归 `WEB_SEARCH_ENABLED=1 FILE_WORKSPACE_GREP_BACKEND=system python -m pytest -q --tb=short`：**953 passed、3 skipped**。Tavily 开关、上游错误、私人数据边界由本地回归覆盖，未消耗 Tavily 额度。
- 使用真实 AgentScope 对象构建 chat/research 的模型首轮入参，13 个原生名称与参数 Schema 与 `cd2e066` 逐项一致；Skill 首次不带全文，调用后才读到正文；Markdown/PPTX/PDF 工具链、PDF 页级证据和跨 Run 文件复用由回归覆盖。
- 真实 AKTools 0.1.14 + AKShare 1.20.94，在独立本机回环 MCP 服务上对照。一次首次取数有 MCP 错误；随后交替执行两轮旧版与两轮新版，全部 12 次发现后业务调用成功，3 个远端 Schema 与返回结果一致。复测使用 `calendar_trade_date_hist_sina`，一行数据、列和证据结构相同。这是工具层实测，不是接入真实 LLM 的投研准确率评测。

## 仍待验证

用户 Windows 检出目录未连线，未在其机器或真实 DeepSeek 配置下试跑自然语言的聊天与深研，也未重启服务。Linux 环境无 Docker daemon，本次只核对镜像 COPY/依赖，不声称镜像构建通过。线上数据源偶发错误仍由既有失败语义处理；不因此新增自动重试或放宽工具权限。独立验收建议在 Windows 的临时 worktree 复跑定向及正式回归，再检查一条财报原文取证和一条深研。

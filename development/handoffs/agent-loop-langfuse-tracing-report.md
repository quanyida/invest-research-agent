# AgentScope Agent Loop tracing，阶段一

基线：`8c3936c2b5efb5e0c0f3eba9a10c73aaf0b0da5d`（PR #49 后的 main）。AgentScope 未升级，仍为 **2.0.12**；采用 Langfuse Python SDK **5.3.0**。

## 源码与注册点

改造前，`AgentScopeRunner.stream()` 为 Chat、Research 走同一 `Agent` 构造点。它组装 Handoff、时间预算、TurnDelivery、ContextProbe 等原有 Middleware，用 `ToolLoader().toolkit(ctx)` 加载原生 MCP 和本地 FunctionTool，`observe()` 注入既有上下文，`reply_stream()` 才运行模型与工具。模型是 `OpenAIChatModel`；现有 EventBridge/SSE/数据库审计不是 OTel Trace。

改造后，在同一个初始化点按开关将 `TracingMiddleware` 子类及结构化工具状态观察器插到原中间件链最外层。它不拦截或替换模型调用、Evidence、Guard、RunResult 及 SSE。已核对本地安装的 `agentscope.middleware._tracing._trace`、`_extractor`、`_setup` 和 `agent._agent`：`on_reply`、`on_model_call`、`on_acting` 分别对应 Reply、模型、Toolkit 实际执行；时间戳由 OTel 生成。某些框架拒绝在 `on_acting` 前发生，由同一 Reply 的结构化 `ToolResultStartEvent/EndEvent`、Tool Call ID 补记失败尝试，不为已执行的工具创建重复 Span。

## OTel、Langfuse 与脱敏

```
AgentScope 原生 Span
  -> _PrivacyBoundary.on_end() 只复制白名单结构
  -> Langfuse SDK 的 BatchSpanProcessor（仅接触清洗后的副本）
  -> 非同步 OTLP HTTP -> 显式配置的自托管 Langfuse
```

2.0.12 通过 OTel 全局 Provider 查找 Tracer；SDK 5.3.0 的公开 `Langfuse(tracer_provider=..., should_export_span=...)` 将 Processor 注册到提供的 Provider。独立初始化模块使用进程内单实例并串行初始化；若其他组件已安装全局 Provider，不复用或替换它，记录告警并禁用本集成，避免原始 Span 落入未知导出器。关闭时不会注册任何 tracing middleware。未配置密钥、URL 不合法或初始化失败时不阻止 Agent。SDK 异步批次上限 128，计划间隔 2 秒，网络尝试有超时；不可用时 Trace 可丢失，不回压 Agent、不引入外部可靠队列。没有改变 Worker 的生命周期与 fencing。

保留 Trace ID、Span ID、Parent ID、操作与工具名、模型名称、开始/结束、状态，以及业务 ID；`user_id` 使用租户范围的内部 ID 哈希，不输出原值。Reply 每次重新从空 OTel 父上下文开始，避免复用上轮 trace；并发任务离开每一步生成器迭代就恢复 OTel Context。脱敏后才入队。完整 Prompt、消息历史、用户正文、模型推理、PDF、原始工具结果、Evidence、异常消息/堆栈均不出进程。异常只上传类型和安全模板。工具错误由原生状态识别，保留工具名、Call ID、状态及结构化错误摘要，不匹配正文字符串。验证报告仍可通过已有业务审计查看具体业务错误码。

SDK 支持标准 `gen_ai.usage.*_tokens`，显式映射为 Langfuse Generation Usage。无实际 Usage 不上传虚构数字，`token_usage_status=unavailable`；有输入、输出两个来源值时为 `available`。不会用 Context Token 估算值补齐。

## 配置与本地自托管

- `LANGFUSE_ENABLED=false`：默认关闭；开启后配置 `LANGFUSE_BASE_URL`（服务根地址，不加 `/api/public/otel`）、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`。没有默认云端地址。配置按进程启动固定，改目的地或凭据后重启 Worker。
- `LANGFUSE_CAPTURE_INPUT=false`、`LANGFUSE_CAPTURE_OUTPUT=false`：默认只有字符长度；打开后允许增加限量的结构计数，不发送消息正文。
- `LANGFUSE_CAPTURE_TOOL_ARGS=false`：默认只有长度；打开后允许安全参数结构摘要，AKTools get_data 限接口名、数字证券代码与分页字段。
- `LANGFUSE_CAPTURE_TOOL_RESULTS=false`：默认只有长度（状态作为独立属性仍可查看）；打开后结果摘要可附结构化状态。不发送结果文本。
- 按 [Langfuse 官方 Docker Compose](https://langfuse.com/self-hosting/deployment/docker-compose) 在独立项目上自托管，关闭对外暴露并创建项目凭据。Python SDK 5.x 要求服务端至少 4.59.0。参见 [SDK 的 OTel Provider 配置](https://langfuse.com/docs/observability/sdk/advanced-features) 与 [OTLP 协议](https://langfuse.com/integrations/native/opentelemetry)。AgentScope 文档中的旧 `agentscope.init(tracing_url=...)` 示例未照搬，注册方式以安装的 2.0.12 源码为准。

## 真机验收（Windows、真实 .env 的 DeepSeek 与工具）

两个独立 Agent 执行进程运行项目真实 AgentScopeRunner、真实工具注册、EvidenceCollector 和模型；不更改运行中的主服务。通过实际 Langfuse SDK 的批量 OTLP HTTP 向本地验证端点发送 protobuf，解码验证结构。一共捕获 8 棵请求尝试发送的独立树、37 个不同 Span；其中故障注入的导出在 HTTP 503 后被丢弃，不能算作后端成功持久化。每棵树只有一个 root，全部子节点的 Parent Span ID 精确指向对应 root。

| 场景 | 实测 |
|---|---|
| T01 | 1 个 Reply + 1 个 Generation；模型实报 4,217 / 3 Token。|
| T02 / T03 / T05 | 1 个 Reply + 3 个 Generation + 3 个 Tool；AKTools get_data、describe_interface 和 calculate_evidence，保存 2 条 Run Evidence；根耗时 13.47 s。|
| T04 | Tavily 实际返回 HTTP 432 三次，三个 web_search Span 均 ERROR；搜索成功链路未验证。|
| T06 | AKTools 错误为 AKTOOLS_UPSTREAM_ERROR，Tool ERROR，Reply 仍返回；另一并发 Run 的本地 CALCULATION_INVALID 同样标 ERROR，且随后成功计算是独立 OK Span。|
| T07 | 仅将本次测试 Run 的 LLM endpoint 指向不可达本地端口；真实 OpenAIChatModel 连接失败。Generation 和 Reply 皆 ERROR，类型 APIConnectionError，Token unavailable。|
| T08 | 同进程连续运行不同 Run，业务 ID 与 Trace ID 分开。|
| T09 | 两个隔离进程重叠执行；其中另一进程自身也并发运行两个 Run，无 Trace 串线。没改/重启常驻 Worker，没有宣称多副本队列集群压测。|
| T10 | 关闭后真实模型回答成功，捕获 0 Span。|
| 导出故障 | 本地 OTLP 端返回 503，SDK 异步重试并放弃；真实模型回答继续完成，未等待导出。|

T02 / T03 / T05 实际调用树（相邻节点可能并发；事件顺序按开始时间，以下为同一父节点）：

```
invoke_agent invest_chat_agent (13.47 s)
  ├─ chat deepseek/deepseek-v4.1-flash-1214 (5.28 s; 4252 / 293 tokens)
  ├─ execute_tool mcp__aktools__get_data
  ├─ execute_tool mcp__aktools__describe_interface
  ├─ chat deepseek/deepseek-v4.1-flash-1214 (4.37 s; 5175 / 99 tokens)
  ├─ execute_tool calculate_evidence (5.0 ms)
  └─ chat deepseek/deepseek-v4.1-flash-1214 (2.92 s; 5403 / 118 tokens)
```

![实际 OTLP Trace 调用树（非 Langfuse 网页截图）](agent-loop-langfuse-tracing-otlp.svg)

自托管 Langfuse 网页未完成验收：WSL Docker 的原镜像拉取因代理超时，尝试独立 daemon 和镜像站后仍未确认服务可用。上图是实际导出数据的可视化，不是 Langfuse 界面截图；不将本地 OTLP 接收冒充服务端持久化。

## 回归及文件

Windows + 隔离 PostgreSQL 16 全量：**1,104 通过**，1 条已有 Starlette 弃用告警。追踪 + AKTools 专项：**25 通过**，其中 6 项新增追踪测试。

- `services/agent-service/agent_service/agents/langfuse_tracing.py`：初始化、调用范围、结构化状态、Span 白名单。
- `services/agent-service/agent_service/agents/agentscope_runtime.py`：唯一注册点。
- `requirements.txt`、`services/agent-service/pyproject.toml`、`.env.example`：依赖及环境变量。
- `tests/test_langfuse_tracing.py`：真实 AgentScope 编排、原生 MCP 注册（测试替身作为上游）、本地工具、结构化异常、隔离、开关、实际 SDK OTLP 出站包。
- 本报告。无迁移、无产品 DB/源码状态变更、无合并或部署。

## 覆盖边界

只覆盖进入 AgentScope Reply 的 Chat/Research。未进入 Reply 的快速响应、静态或 unsupported 回复、API 入队、数据库、Worker claim/lease、Memory Service、Toolkit 构建和 restore/observe 作为独立阶段、以及模型 SDK 内部 HTTP 重试均不单独建 Span；Generation 指 AgentScope 的模型调用边界，不等于每次底层 HTTP 尝试。没有跨进程 Trace Context 传播。不主张关闭模式的性能数值，关闭分支只读取开关且不会安装 tracing middleware。

## 最后一轮验收复测：2026-12-28（Windows）

仅更新本报告；测试基线为 `a69da1cb71cefd4a3e2d566e8a0f676549917d79`。没有修改 Agent Loop、工具或业务表，也没有合并、切换本地 main 或部署投研服务。

| 验收项 | 结果 |
|---|---|
| 自托管 Langfuse 持久化和真实页面 | **阻塞，未通过验收。** 本地健康端点没有达到 HTTP 200；未完成 Project 认证、独立 API 回读、页面层级/Token 验证或截图。没有把 OTLP 接收端当作服务端。 |
| Tavily 成功调用 | **阻塞，未通过验收。** 用项目当前配置直接调用官方 `POST /search`，返回 HTTP 432 且内容指向使用额度限制；用真实 Agent 再次执行 1 次，审计也记录 `HTTP_432`。没有换提供商、替换凭据、降低断言或反复重试。 |
| Tavily 失败追踪 | **通过。** 真实 `execute_tool web_search` 是 Reply 的子 Span，OTLP 状态 ERROR（2），耗时 1,866.3 ms。输入/输出只有字符长度，没有请求参数正文、搜索词或凭据。 |
| 默认脱敏、并发与故障降级 | **通过实际 OTLP 复测。** 两个 Agent 进程共 8 棵独立树、43 个去重 Span、24 次实际 HTTP 投递尝试（含故障注入重试）。每树单根，逐一核对 Parent Span ID。扫描实际 protobuf：未发现 LLM/Tavily/AKTools 凭据、用户测试标记、搜索测试语句、原始模型消息、工具参数/结果字段或异常堆栈。关开关后真实模型正常回答、0 Span；本地 OTLP 返回 503 后真实模型仍正常回答。 |
| 完整回归 | **1,104 通过**，Windows + 隔离 PostgreSQL 16，210.89 s。1 条原有 Starlette 弃用告警；测试库已停止。 |

### 本机自托管阻塞与尝试

1. 确认 WSL 2 和 Docker 29.1.3 可用。现有 Docker 的上游代理不可达；Docker Hub Registry 和鉴权主机从 Windows 直接连接也超时。
2. 按官方 Compose 建立临时验收项目、生成本地专用 Project 凭据、对齐 MinIO/S3 测试凭据，端口仅发布在回环地址。使用单独 Docker socket、数据目录和 Compose 项目，不改常驻代理配置。
3. 验证 GCR 镜像和 dockerproxy.net 返回相同 Langfuse manifest digest。前者能开始拉取，但关键几百 MB 大层仅前进少量数据；对同一个 4 MiB 层片段测到 GCR 约 103 KiB/s、第二镜像约 75 KiB/s，未解决等待时间。未创建可用容器，已停止本次临时 Docker 重试。没有生成任何替代截图。
4. 下一次验收需要本机可用的高速镜像/已导入镜像，或现成可访问的**自托管** Langfuse Project。Tavily 需要现有额度恢复或提供有余额的项目凭据，之后才能补真实成功 Span。参见 [Tavily 官方额度错误说明](https://docs.tavily.com/documentation/platform/managing-organizations)。

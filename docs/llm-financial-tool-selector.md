> **2026-12-30 后续更新：** 指定 `typesafe/jev-latest` 在同一网关 Decisions 协议已真实打通，392 目录排序成功。以下原始报告为此前失败路由的历史记录；当前结论以 [TypeSafe Decisions 补验](typesafe-decisions-validation.md) 为准。

# C 方案：LLM 全目录工具选择（Draft / 模型路由阻塞）

## 开发基线与结论

最新 main 为 `df48a9b13614050acfeac839cda0cbb100a0fcd3`，PR #53 已合并；PR #55 当时仍为独立 Draft，未基于其分支。本次独立分支 `feature/llm-financial-tool-selector`。现有 main 和运行服务保持不变，不合并、不部署。

**实现已完成，指定模型的真实排序及三组统计验收尚未通过。** 现有 .env 的主模型是 `deepseek/deepseek-v4.1-flash-1214`，网关 host 为 router.shengsuanyun.com，主模型超时 45 秒、temperature 0.6、max_tokens 8192；密钥已配置但不记录。使用相同 URL 和 Key 对 `codiv/openjev-latest` 发出极短公开测试请求，得到：
- OpenAI Chat Completions（默认请求、最小参数、JSON 模式）：HTTP 400，model does not support request path /v1/chat/completions。
- OpenAI Responses：HTTP 400，model does not support request path /v1/responses。
- Messages：HTTP 400，scheduler.route_not_supported /v1/messages。
- 同一账号 GET /models 返回 200、180 个模型，没有任何包含 codiv 或 openjev 的模型 ID。
- 未替换用户指定 Selector 模型、未新增 URL/Key，未猜测其他路由。必须请模型服务商确认准确模型名、支持的协议和账号授权才能完成真实排序验收。

首次候选选择失败会安全降级。实验开关默认 false（动态工具本身仍由原开关控制），避免尚未可用的模型在合并后增加所有 Run 的延迟。验收时可显式开启，未修改用户 .env。

## 真实旧链路与实现

```text
ToolLoader.toolkit
  -> prepare_discovery / official_registry (AKShare 1.21.1，本地已核验386/392)
  -> RunFinancialTools.activate(initial=True)
  -> ak.search / discover，默认6个
  -> 原 FunctionTool 构建 / Toolkit.add_tool
  -> AgentScope Reply/ReAct
```

现在开启 Selector 时：

```text
392 Catalog metadata（含契约合格标记，不缩小给模型的目录范围）
  + 当前用户问题 + 最多3条近期用户问题（截断）
  -> 同主模型 URL/Key 的独立 OpenAI SDK 异步 chat.completions
  -> 严格 JSON Schema + 392 个名称完全覆盖 / 无重复
  -> 程序计算四维权重、最低分 + relevance 过滤、契约集合校验
  -> 功能/字段/参数保守去重 + 竞争区间内不同数据类别优先 + Top K≤10
  -> 原 FunctionTool / Toolkit.add_tool
  -> AgentScope Reply
  -> 必要时 discover_financial_tools (原 ak.search 与默认每次≤4)
```

完整的官方合格 registry 仍在 prepare_discovery 中按原顺序建立缓存。全量 392 均提供给模型，最终选中接口必须属于该不可变 registry，并且不能与当前工具命名冲突。没有让模型生成代码、参数 Schema 或 data provider。原单 Run 上限默认 14，预激活最多10，剩余扩展空间至少4（实际受用户配置约束）；降级使用旧的初始上限6。运行时扩展不重调 Selector。C 开关关闭时走原关键词策略。普通 Chat 和 Research 共用简短的动态工具使用指导；A/B/C 使用同一源码，B 实验屏蔽发现和兼容目录入口，不改生产能力。

### 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| INVESTMENT_TOOL_SELECTOR_ENABLED | false | 未验收，需显式开启 |
| INVESTMENT_TOOL_SELECTOR_MODEL | codiv/openjev-latest | 独立模型 ID |
| INVESTMENT_TOOL_SELECTOR_TIMEOUT | 30 | 总超时，包括一次格式修复，并给主 Agent 保留预算 |
| INVESTMENT_TOOL_SELECTOR_TOP_K | 10 | 1–10，受总激活数量限制 |
| INVESTMENT_TOOL_SELECTOR_MIN_SCORE | 60 | 0–100 |
| INVESTMENT_TOOL_SELECTOR_MAX_TOKENS | 16384 | 独立输出上限 |
| LLM_BASE_URL / LLM_API_KEY | 复用 | 主模型名称及初始逻辑未变 |

当前主 Agent 通过 HandoffModel/AgentScope OpenAIChatModel 创建流式客户端，未发现可直接复用的独立统一 SDK 客户端。Selector 复用其连接配置和已安装 OpenAI SDK，使用单独的临时 AsyncOpenAI 客户端（关闭重试、关闭连接、非流式），防止独立超时、max_tokens 或模型污染主模型。所有成本分别记录。模型使用量缺失时总量也为 unavailable，不用字符估算。

### Metadata 和 Prompt

从原 `catalog.json` 每次建立独立副本（只缓存不可变 JSON）：392 接口名称、官方描述、细分数据类别、真实参数名称/类型/简述，以及已声明返回字段和变体字段并集、契约模式；动态字段不伪造。完整复用目录与官方核验结果（运行时附 verified 标志）。未发送 Python 源码、完整 Schema、记忆画像或整个历史。近期历史最多3条用户问题，每条最多1000字符，当前问题最多6000字符。

Prompt 全文见 [selector.py](../services/agent-service/agent_service/tools/akshare/selector.py)。为降低 392 个对象的 JSON 输出膨胀，传输用紧凑严格格式：

```json
{"scores":[["stock_zh_a_hist_em",95,95,95,95]],"selections":[{"name":"stock_zh_a_hist_em","reason":"满足日线需求"}],"uncovered_requirements":[],"reasoning_summary":"行情"}
```

上例仅展示格式；真实响应必须含 392 项、所有名称完全覆盖、整数 0–100。JSON Schema 逐项验证，额外字段禁止，未知名字或重复、少项均无效。最多一次格式修复；请求/超时错误直接回退。分数由程序算 `(4R+3N+2C+S)/10`；模型提供的选择理由/摘要不作为指令，也不持久化任意文本，防止带出用户问题/隐私。记录数字评分、选中项和程序排除原因。

功能去重不依赖大类标签：同细分类、参数摘要相等、返回字段集合相等、描述相似度≥0.97 才保守合并（显式指定接口保留）。在候选分数接近前 K 截点8分内优先覆盖不同数据领域，最后按权重分排序；低分或 relevance 低于阈值不选，不强凑10。无法保证模型实际打分质量或所有必要维度都被选中，正是需真实验证的内容。

示例（固定模拟评分 + 真实注册机制测试，**非真实 LLM 输出**）：`stock_zh_a_hist_em`、`stock_profit_sheet_by_report_em` 各95分时，两者均通过过滤；未达到最低分不选，即使还未满10。若现金流模型选中项未在官方合格集合，也不会注册。已测试运行时后续 discover 新增财报接口，既有行情接口仍然保留。六个不符合官方契约的接口仍禁止生成独立 Tool（同原 PR #53 386/392）。

## Trace

保持原隐私边界，在 Selector 启用且本地观测开启时建立同一个 Run 父 Span：`invest_run`，`tool_selector` 与 AgentScope 原 `invoke_agent` 为兄弟节点；主模型和实际工具是 Reply 内子 Span。明确 parent context，不在异步 yield 之间挂全局上下文。Selector span 包含 392 个目录、实际模型、独立耗时、尝试数、选中/注册数、是否降级、Token 或 unavailable。完整数字评分及排除理由是有界 JSON，发送前和接收端双重校验，只包含已知形式的股票目录名称和数字/固定排除码。用户需求摘要仅采用原有安全问题标签（如资产/财报）。RunResult.meta.dynamic_tool_groups.selector 与 usage 保存独立用量/总用量可核验字段，不把原始 Prompt/响应文本上传或写入 Trace。既有 discover_financial_tools 实际调用 Span 未改。

真实 C 降级验收：SQL/Trace Viewer 保存6个 Span；父 Run 下 Selector 异常 400、Reply 正常，主模型两次调用、中台 `stock_zcfz_em` 成功。用户业务 RunResult 为 done，Trace Viewer 汇总红色表示**链路中确有失败 Span**，并非业务回答失败。实际页面如下（隔离测试的随机业务 ID，非用户历史问题）：

![真实 Selector 降级 Trace](selector-eval/selector-fallback-trace.png)

## 真实模型实验的诚实边界

新 30 题固定矩阵 `agent_eval/cases/dynamic_akshare/selector_abc.jsonl`：10 单项、10 单公司多维、5 同日多公司收盘价可比、5 多维行业/市场复杂问题。固定上游合成 fixture，经真实 MCP HTTP、真实 AgentScope Loop、真实模型调用和实际 EvidenceCollector；不是现场实时行情。通过实际首个请求 Schema 统计覆盖，匹配目标接口+参数+成功审计对应 Evidence ID，并核对同一语句/行的值和引用。没有引入 Judge，也不把该数据点核验当成完整深研质量评价。A 原关键词≤6（运行时 discover）、B Selector≤10（实验禁 discover 和兼容通用查询）、C Selector≤10（保留扩展）。相同 fixture、真实主模型和配置、冷缓存，Selector 成本独立统计；若无真实 usage，不估计。

目前全量 B/C 因指定模型不支持请求路径不能执行，未运行90次无意义降级冒充对照试验。各组仅在 S01 进行了真实冒烟；另执行 S02 C 降级并核对真实本地 Trace。保留全部实测，包括失败：

| S01 | A 关键词 | B 尝试Selector后降级（非有效B） | C 尝试Selector后降级（非有效C） |
|---|---:|---:|---:|
| 业务回答 | 正确且引用 | 正确且引用 | 正确且引用 |
| 实际初始注册 | 6 | 6 | 6 |
| Selector 选中 | 不适用 | 0 | 0 |
| Selector 耗时 | 不适用 | 3,087.65 ms | 6,033.92 ms |
| Selector Token | 0 | unavailable | unavailable |
| 主 Agent Token | 95,823 | 89,742 | 112,960 |
| 总 Token | 95,823 | unavailable | unavailable |
| 模型交互轮次（主 Agent） | 13 | 13 | 15 |
| 实际金融取数调用次数 | 14 | 11 | 15 |
| discover 调用次数 | 0 | 0 | 0 |
| 端到端耗时 | 60.969 s | 56.531 s | 73.453 s |

单样本主 Agent 反复取数，本身不能证明效率优劣。S02 C 降级：Selector 11,923 ms，HTTP400，注册6、实际直接调用1次，主模型2轮，主模型12,151 Token、Selector unavailable/总量 unavailable、端到端22.5s、数据值及引用 E1-1 正确。Trace Viewer 确实收到并呈现。初次隔离端口的 OTLP 导出被既有 Host 白名单拒绝403；设置正确测试端口配置后 S02 完整持久化，未放宽白名单。

**A/B/C 全量通过率、总体 P50/P95、Selector 成本与最终回答质量差异均 unavailable。** 目前只有真实降级成功，不是 C 模型选中 Top10 的证据。

### 复现

```powershell
# 使用中台已安装的 pinned AKShare Python 环境
python -m agent_eval.dynamic_tools.selector_eval fixture --root <isolated-root> --port 19107
# 各自进程，以原项目 Agent Python、PYTHONPATH 和 .env 运行；B/C 先探测模型
python -m agent_eval.dynamic_tools.selector_eval run --arm A --model-env <local-env> --out A.jsonl
python -m agent_eval.dynamic_tools.selector_eval run --arm B --model-env <local-env> --out B.jsonl
python -m agent_eval.dynamic_tools.selector_eval run --arm C --model-env <local-env> --out C.jsonl
python -m agent_eval.dynamic_tools.selector_eval summarize A.jsonl B.jsonl C.jsonl
```

--allow-fallback-smoke 必须限制1题，只用于真实降级验收，valid_arm=false。--case-id 和 --trace-port 可缩小测试。汇总包括首次成功取数、实际金融调用、耗时、真实 Token、覆盖、遗漏召回、重复注册、严格答案与证据；仅当 30 个有效 arm 时才可比较。最初冒烟未采集 tool_end status，因此首次成功取数聚合对旧记录显示 unavailable；S02 已由真实首个中台工具审计和截图确认。

## 文件清单

- .env.example / core/config.py
- tools/akshare/selector.py、toolkit.py、tools/loader.py、agents/run_context.py、agents/context.py、agents/agentscope_runtime.py
- agents/otel_tracing.py、tools/trace-viewer/backend/app/parser.py 与 frontend/src/components/SpanDetail.vue
- tests/test_financial_tool_selector.py、tools/trace-viewer/backend/tests/test_receiver.py
- agent_eval/dynamic_tools/selector_eval.py、agent_eval/cases/dynamic_akshare/selector_abc.jsonl
- docs/llm-financial-tool-selector.md、docs/selector-eval/ 独立冒烟证据及实际 Trace 截图。

未修改金融数据中台、392 Catalog、官方搜索、AgentScope 版本、现有 EvidenceCollector、Claim Checker、数据库、主推理模型或原工具注册机制。Agent Loop 业务逻辑不变，Runtime 仅添加初始化历史和有界 Trace parent wrapper。原 PR #53/#55 验收证据未动。

## 测试与遗留问题

初次专项56项通过，Windows+独立PostgreSQL 全量1,169项通过（194.25秒，1条既有 Starlette 弃用警告），前端4项通过且生产构建成功。最终补充测试结果见下节。

**必须保持 Draft**，直到确认 `codiv/openjev-latest` 对现有 API 的支持协议与账号授权，并执行完整三臂各30题、检查有效候选选择和真实 Token/延迟/质量。当前无需更换模型或擅自修改网关。

### 最终复验

- 最终专项：59 passed，1 warning，41.06 秒。
- 最终 Windows + 独立 PostgreSQL 全量：1,172 passed，1 warning，185.99 秒。测试数据库已停止。
- 前端 4 项测试通过，构建通过；最终真实页面截图再次核对 Token unavailable 显示。单独隔离的 MCP fixture、Trace Viewer 后端、前端均已停止；未重启原服务。
- 三组完整真实排序实验没有通过可用性门槛，本 PR 仅作为 Draft 交付，不能部署或声称更省 Token。

# AKShare 独立 Tool 与动态工具组

基线：`b907f5c4100c8d567d1e8e99cfba32e2d35079af`（PR #52）。此分支不合并、不部署。

## AgentScope 2.0.12 源码核对

依赖见 `requirements.txt` 与 Agent Service `pyproject.toml`，均为 2.0.12。核对实际安装包 `tool/_toolkit.py`、`tool/_builtin/_meta.py`、`tool/_adapters.py` 和 `agent/_agent.py`。此版本没有任务草案里的 `register_tool_function()`、`create_tool_group()`、`update_tool_groups()`；实际 API 是 `FunctionTool(input_schema=...)`、`ToolGroup(..., tools=...)`、`Toolkit(..., tool_groups=...)`。真实 Agent 类是 `Agent`；`reply_stream()` 的每轮模型准备通过 `get_tool_schemas(state.tool_context.activated_groups)` 获取当前 Schema。Toolkit 在执行入口拒绝未激活的组。

原生 Meta Tool 实名是 `reset_tools`，不是 `reset_equipped_tools`。它写本 Run 的 `AgentState.tool_context.activated_groups`，参数是完整目标状态，不是增量合并。例如从财务组扩到行情组，调用 `reset_tools({"stock_financial_statement":true,"stock_quote":true})`。等待下一轮 Schema 更新后再调用新工具；省略原组会关闭它。基础工具不因 reset 消失。应用在原生 reset 前拒绝超过 96 个独立 Schema 的选择，旧状态保持不变；这是产品的上下文预算，不是模型硬上限。

## 生成、预激活与兼容

- 以中台同一份固定目录生成 392 个独立函数名和 JSON Schema；从源码签名获取参数名、必填、类型及默认值，结合目录明确选项生成枚举；不确定的选项保留说明，不补造枚举。运行时只缓存不可变目录定义；每次 Run 构建新的 Toolkit、ToolGroup、工具对象和 AgentState。Worker 重启从当次 Run 的问题重新做预激活，不恢复上一次 Run 的激活状态。
- 初始规则只扫描本轮问题，按领域选择最多两组；不明确时不给金融组，不跑额外 LLM。预激活与原生 reset 读写同一个状态。完整分类和映射见[工具台账](dynamic-akshare-tool-groups.md)。
- 独立 FunctionTool 绑定真实接口名，将独立参数送到现有 MCP `get_data`；复用 Run 权限、预算、超时、脱敏、证据采集、缓存、分页和字段契约。MCP transport 只执行一次，治理也只执行一次；通过固定接口名校验返回，审计记录独立函数名及原参数。中台服务及 Provider 没有改动。独立调用使用首屏 40 行和默认缓存，翻页、刷新和无效缓存排查使用兼容接口。
- 原有三个结构化 MCP 工具和五个文档 MCP 工具继续兼容。更新结构化 Skill，明确优先选独立工具、如何激活及何时用兼容分页；文档 Skill 无需改动，仍是发现→下载→搜索定位并阅读。原 Tool Guard、EvidenceCollector、Claim Checker、Calculation Receipt 规则未改。
- 启用需同时设置 `INVESTMENT_DATA_MCP_ENABLED=true`、现有中台 URL，以及 `INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED=true`；默认关闭。发现失败、只读 `get_data` 缺失或目录不可用时保留其他工具。API/Worker 镜像复用同一份 catalog，不额外复制业务逻辑。

## 工具与 Token 观察

真实 AgentScope `reply_stream()` + 确定性脚本模型的五轮：模型收到 **14 → 36 → 36 → 81 → 81** 份 Schema。先只有基础，然后激活财务 22 个，再保留财务并加入行情 45 个。2 次原生 reset、2 次实际数据工具调用（测试数据）。预激活行情样例两轮都是 **59** 份 Schema、0 次 reset、1 次取数。每轮的 Schema 大小估算分别为 **2,183 / 5,207 / 5,207 / 12,702 / 12,702**；行情预激活样例 **9,678 / 9,678**。估算规则为紧凑 JSON 的 UTF-8 字节数除 4 向上取整，非模型实付 Token。此样例的两次仅 reset 模型轮是本次观察，不是对所有问题的因果估计，也不代表比旧 8 工具方案必然节省 Token。实际运行在 `RunResult.meta.dynamic_tool_groups` 保留每轮组、Schema 数、估算及 Meta Tool 调用次数，不记录输入、提示词或返回正文。

## 验收记录

- 目录生成专项 3 项、动态原生工具 12 项通过，覆盖预激活、下一轮 Schema 动态更新、多组保留、空话题不选组、越界限制、停用工具拒绝、两个并发 Run、连续新建与两个独立 Worker 进程。
- 真实中台链路 6/6 生成 Evidence：历史行情 `stock_zh_a_hist_em`、利润表 `stock_profit_sheet_by_report_em`、现金流 `stock_cash_flow_sheet_by_report_em`、估值 `stock_hk_indicator_eniu`、资金流 `stock_fund_flow_concept_ths`、股东 `stock_zh_a_gdhs`。先核对真实上游响应，再走独立工具，后者多数命中缓存；原定资金流接口 `stock_fund_flow_main_em` 受上游限流，改用同花顺资金流接口完成类别验收。
- 真实模型单题冒烟（DeepSeek V4.1 Flash，独立 AgentScope 本地进程，不部署）：腾讯控股 2006-03-23 历史市盈率。预激活估值组，3 轮均看到 31 份 Schema（19 个独立估值工具，Schema 估算每轮 4,664 tokens），0 次 reset。实际调用 2 个独立估值工具、2 个通用 MCP 工具和 1 次 Skill；生成 3 条证据，答出 44.77，但未检测到预期的 `[E…]` 引用标记。模型报告的输入/输出用量分轮为 5775/479、9701/424、11134/281；供应商缓存命中/未命中明细不可得。实际模型仍可能选择兼容工具；单题不代表质量或成本的对比结论。
- Windows + 隔离 PostgreSQL 16：最终 `tests agent_eval` 全量 **1,130 项通过**，包含 Memory Eval 和 Answer Eval 的离线回归，1 条既有 Starlette 弃用警告，未使用运行中的业务数据库。
- 未跑整套在线 Memory/Answer Eval；不改变 Guard 或放宽引用验收。本次无部署，也未启用正在运行的本地服务开关。

## 文件

- `services/agent-service/agent_service/tools/akshare/`：不可变目录读取、分组、Tool 工厂、规则预激活、原生 reset 预算和 Schema 统计。
- `tools/loader.py`、`tools/mcp/middleware.py`、`agents/agentscope_runtime.py`：Run 组装、返回协议核对和指标入口（均在 Agent Service 包内）。
- `tools/skill/financial-data-workflow/SKILL.md`、`.env.example`、Agent API/Worker 的 Dockerfile。
- `tests/test_dynamic_akshare_catalog.py`、`tests/test_dynamic_akshare_runtime.py`。
- `docs/dynamic-akshare-tools.md`（本文）与 `docs/dynamic-akshare-tool-groups.md`。

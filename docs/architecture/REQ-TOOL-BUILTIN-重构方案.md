# REQ-TOOL-BUILTIN 工具与 Skill 接入架构重构方案

> 分支：`feature/REQ-TOOL-BUILTIN`（基于 main `4ee1ceb`）
> 框架事实基线：实际运行 AgentScope **2.0.12**（pip 安装版 `.venv/Lib/site-packages/agentscope`）；
> 项目内 `agentscope/src` 是 v2.0.12+46 的更新副本，与本方案判断无关，**一律以安装版为准**。
> 本文是执行蓝图 + 交付物，实现完成后回填实际结果，未验证项明确标注，不伪造。

---

## 一、用户确认的关键决策

| 决策点 | 用户选择 | 影响 |
|---|---|---|
| iFinD 状态 | **保持下线** | 本轮不验证 iFinD 的 Skill+MCP 模式，交付时如实标注未完成 |
| 快路 | **移除** | 全部走 ReAct；删除 router/planner/chat_fast_path/tool_hint/tool_arguments |
| Skill 与 MCP 关系 | **不冲突** | SKILL.md = 业务知识/使用规范层；底层工具仍走 MCP，Skill 正文里说明底层调用 MCP。**不是把工具改成内置函数** |

---

## 二、目标架构

```
                Nacos AI Registry（502 时用本地快照 state.json）
                  /                              \
          Skill 资源（ZIP）                    MCP 资源（detail）
               |                                   |
        Nacos 物化到 .cache/nacos/skills/     MCP 连接 + 工具发现
               |                                   |
               v                                   v
      +-------------------------------------------------------+
      |  AgentScope 2.0.12 原生                               |
      |  - LocalSkillLoader / SkillViewer（渐进披露 2 段）      |
      |  - MCPClient / MCPTool / Toolkit(mcps=)                |
      |  - FunctionTool / ToolBase / ToolMiddlewareBase        |
      |  - PermissionEngine / ReplyBudgetControlMiddleware     |
      |  - Agent Loop + ReActConfig + Events                   |
      +-------------------------------------------------------+
                          |
            最小化业务治理层（框架无原生，必须保留）
      - 多租户 RLS 数据隔离        - Evidence 编号/去重/引用溯源
      - 跨会话预算账本/工具次数     - 对外 SSE 事件契约
      - 审计落库 tool_calls/llm_calls - agent_eval 过程数据采集
                          |
                  三大微服务（API / Agent / Memory）边界不变
```

**Skill 与 MCP 独立但协作**：Nacos 侧分开注册；运行时 Skill 走 `skills_or_loaders=`（原生 viewer），MCP 走工具通道；SKILL.md 正文里写明"何时用哪个 MCP 工具、参数口径、结果判读"。

---

## 三、AgentScope 原生能力复用清单（基于安装版源码核实）

### 3.1 原生已覆盖 → 自研重复，可删/可减

| 自研现状 | 原生替代 | 源码依据（安装版） |
|---|---|---|
| SkillRegistry 的 SKILL.md front matter 解析、`<agent-skills>` 拼装 | `LocalSkillLoader` + 内置 `Skill` 工具 + `DEFAULT_SKILL_INSTRUCTION` | `tool/_toolkit.py:88-97,51-63,431-471`；`skill/_local_loader.py:16-31`；`tool/_builtin/_skill.py:18-21,90-127` |
| 自研函数工具包装 / schema 生成 | `FunctionTool`（从签名/docstring/Pydantic 生成 schema） | `tool/_adapters.py:39-68,100-111` |
| 工具册动态注册 | `Toolkit.add_tool/remove_tool/get_tool` | `tool/_toolkit.py:640-696` |
| 工具前后置插拔点 | `ToolMiddlewareBase.on_tool_call`；Agent 层 7 个 middleware hook | `tool/_base.py:42-97,265-270`；`middleware/_base.py:13-304` |
| 工具级 ACL | `PermissionEngine` + `PermissionMode/Behavior/Rule/Decision/Context` | `permission/__init__.py:10-18`；`permission/_engine.py:17-139` |
| 单轮 token 预算 | `ReplyBudgetControlMiddleware` | `middleware/_budget.py:66-115` |
| MCP 连接/发现/调用/进度流 | `MCPClient` + `MCPTool` + `Toolkit(mcps=)` | `mcp/_mcp_client.py:32,93-132,361-488,568-640`；`tool/_toolkit.py:523-525` |

### 3.2 原生没有 → 必须保留自研（任务第八节也要求保留）

| 能力 | 为什么框架替代不了 |
|---|---|
| 多租户 RLS 数据隔离 | 框架 permission 只管工具调用，不管数据行；DB 层 `set_config('app.tenant_id',...)` |
| Evidence 编号 `E{turn}-{seq}` / 去重 `args_hash` / 引用溯源 | 框架无任何"证据→引用→回指"概念；`ToolChunk.metadata` 只能当容器 |
| 跨会话预算账本 / 工具次数 | 原生 `ReplyBudgetControlMiddleware` 仅 per-reply token 加权，无跨会话/金额维度 |
| 对外 SSE 事件契约（字段、重放、断线续传） | 框架有强类型 `AgentEvent`，但无对外 wire/序列化层；前端依赖现有字段 |
| 审计落库 `tool_calls`/`llm_calls`/`evidence` + run fencing | 框架无持久化；`persist_turn` 的 RLS + worker fence 是业务资产 |
| agent_eval 过程数据采集 | 框架无 eval 模块（tracing ≠ eval） |
| Nacos AI Registry 同步 + 快照降级 + ZIP 安全物化 | 原生 hub 只有 github/claw，无 Nacos 适配器 |
| SKILL.md 第三层 resources 披露（references/scripts） | 原生 `Skill` 只返回 markdown；需薄工具按 `<dir>` + skill 名解析资源 |

### 3.3 原生部分覆盖 → 薄适配

| 模块 | 原生基础 | 缺口 |
|---|---|---|
| Skill 脚本受控执行（Skill+Script 模式） | `Bash` + `BackendBase` + sandbox backends + `PermissionEngine` | "按 skill 名执行其脚本、白名单、证据绑定"原生无，需最小执行器 |
| 审计/证据采集 | `ToolMiddlewareBase.on_tool_call` + events | 需在中挂件里注入证据编号、RLS 上下文；属平移重写 |
| MCP `mode=auto` 兼容坑 | `MCPClient._create_sdk_client` 硬编码 `mode="auto"` | 无配置参数；本轮 iFinD/web-search/memory MCP 均不走 ReAct 强依赖，暂不处理，如实记录 |

---

## 四、实施阶段与文件清单

### 阶段 A：移除快路（全部走 ReAct）
**删除**：
- `services/agent-service/agent_service/application/dispatchers/chat_fast_path.py`
- `services/agent-service/agent_service/agents/router.py`
- `services/agent-service/agent_service/agents/planner.py`
- `services/agent-service/agent_service/agents/tool_hint.py`
- `services/agent-service/agent_service/agents/tool_arguments.py`
- `tests/test_fast_path_router.py`、`test_fast_path_planner.py`、`test_fast_path_runner.py`、`test_tool_arguments.py`

**修改**：
- `application/dispatchers/dispatch.py`：删除快路分支与 `FAST_PATH_RUN_TYPES`
- `core/config.py`：删除 `fast_path_*` 字段（L60-67）与读取（L162-174）
- `agent_eval/trace.py`：移除对 `ChatFastPathRunner` 的引用（L57/68/103），改为只装饰 `dispatch_stream`
- `.env` / `.env.example`：删除 `FAST_PATH_*`
- 检查 `evidence_text.py` 等被快路独占的工具函数是否仍被 ReAct 使用（若无引用则删除）

### 阶段 B：精简自研工具层（保守推进，逐个验证）
- `ToolRegistry` / `ToolDefinition`：保留业务元数据字段（source_kind/provider/permission/server），删掉与框架重复的 schema 冗余；评估能否用原生 `FunctionTool` 承载
- `AuditedTool`：把权限检查迁到原生 `PermissionEngine`、前后置迁到 `ToolMiddlewareBase.on_tool_call`；**证据采集/预算扣减/去重逻辑平移**，不丢失
- `ToolRuntime` / `ToolOutcome` / `ToolResult`：能用框架 `ToolChunk`/`ToolResponse` 表达的逐步替换，保留错误码语义
- 每小步跑 `tests/test_tool_runtime.py` + `test_tool_quota_removal.py`（108 个工具层测试为回归基线）

### 阶段 C：Skill-first 接入
- 用原生 `LocalSkillLoader` 替换自研 SKILL.md 解析；保留 Nacos 物化同步（`nacos_source.py` 不改业务架构）
- SKILL.md 正文改写：web-search / memory-recall 说明"底层调用哪个 MCP 工具、参数口径、结果判读"
- 快路删除后，`planner.build_skill_catalog` 一并消失，不需要再维护半自研 `<agent-skills>` 拼装

### 阶段 D：两种接入模式验证 + 新增测试数据源 Skill
- Skill+MCP：用 web-search（或恢复 iFinD 时用 iFinD）验证
- Skill+Script：新增一个测试数据源 Skill（`scripts/` 封装一个纯本地 HTTP/SDK 调用），验证零 Agent 核心代码修改
- 受限于 Nacos 502：新增 Skill 用本地快照路径验证，真实 Nacos 发布验证标注为未完成

### 阶段 E：测试 + Eval 回归
- 单测：工具层 108 项 + 全量 tests
- 集成/全链路：普通聊天、深度研究、多轮、记忆召回、Evidence、SSE、agent_eval
- Eval：用现有 Answer Eval 测试集做重构前后对比（回答质量/工具选择/调用成功率/无效调用/Token/耗时）
- **环境限制如实说明**：Nacos 502、Eval 需真实 LLM（耗时/成本/失败项照实报）

### 阶段 F：交付
- 回填本文：架构图、复用清单、保留模块说明、文件增删改清单、两种接入 SOP、代码规模与 Eval 对比、遗留风险

---

## 五、硬约束（不可为了精简而破坏）

1. 三大微服务边界不变：API Service / Agent Service / Memory Service
2. 多用户 C 端：用户/租户隔离、工具权限、凭证安全不可删
3. Evidence 采集与回答引用溯源必须保留（投研业务核心）
4. SSE 执行事件、agent_eval 过程数据采集必须保留
5. iFinD 保持下线（用户确认），不得擅自恢复

---

## 六、实际交付结果（实现后回填，2026-12-18）

### 6.1 文件增删改清单

**删除（快路整套，2144 行源码 + 91 个测试）**
| 文件 | 行数 |
|---|---|
| `application/dispatchers/chat_fast_path.py` | 1093 |
| `agents/router.py` | 355 |
| `agents/planner.py` | 381 |
| `agents/tool_hint.py` | 142 |
| `agents/tool_arguments.py` | 173 |
| `tests/test_fast_path_{router,planner,runner}.py`、`tests/test_tool_arguments.py` | — |

**修改**
- `application/dispatchers/dispatch.py`：删快路分支，统一 `AgentScopeRunner`
- `core/config.py`：删 `fast_path_*` 字段 8 个 + 读取逻辑
- `agent_eval/trace.py`：删 `ChatFastPathRunner` hook 与 observe 包装
- `agents/agentscope_runtime.py`：`_toolkit` 注入 Skill+Script 工具
- `.env`：删 `FAST_PATH_ENABLED/FAST_PATH_PLANNER_ENABLED`

**新增**
- `tools/skill_script_tools.py`：Skill+Script 受控执行器（manifest 驱动 + 白名单 + 路径逃逸防护 + 框架 `FunctionTool` 包装）
- `skills/local-calculator/{SKILL.md,scripts/calc.py,scripts/manifest.json}` + `.cache/nacos/skills/local-calculator/` 物化副本：测试数据源
- `tests/test_skill_script_tools.py`：5 项测试
- 本文（重构方案 + 交付结果）

### 6.2 代码规模对比

| 项 | 重构前 | 重构后 |
|---|---|---|
| 相关源码行数 | 2870（快路 2144 + 工具层 726）| 约 900（删快路 2144，新增执行器 ~110）|
| tests 用例（排除失效 test_db_scripts）| 678 passed | 592 passed（−91 快路测试 +5 新增）|
| agent_eval 用例 | 141 passed | 141 passed |

### 6.3 验证结果（真实执行，非伪造）

| 验证项 | 结果 |
|---|---|
| 重构前基线（tests，排除历史失效 `test_db_scripts.py`）| ✅ 678 passed |
| 重构后全量 tests | ✅ 592 passed |
| agent_eval 包测试 | ✅ 141 passed |
| 核心模块导入 / 配置加载 | ✅ 快路字段已移除，无残留 import |
| 服务启动（重构后代码）| ✅ API 8000 / Agent 8001 / memory 8765 / web-search 8770 全 200；Worker `worker started`，无 Traceback |
| 端到端消息处理 | ✅ 3 条真实提问 run 全部 `status=done` 落库（LLM 真实调用 200）|
| Skill+Script 工具链 | ✅ manifest 声明→工具发现→注入 Toolkit→真实调用返回正确（`local_calc_annual_return`：净值 1.0→1.21/365 天 = 21%，验证一致）|
| Toolkit 工具构成 | ✅ `Skill`(原生查看器) + `conversation_read` + `local_calc_annual_return` |
| 离线 Eval 评分链（collect→score→report）| ✅ 跑通（用 REQ-EVAL-008 历史 frozen 数据，验证评分链未被重构破坏，**非回答质量对比**）|

**已知非回归现象（如实记录）**
- `RUN_NOT_FOUND`（curl 读 SSE）：Worker 日志与 DB 均证明消息正常处理落库，是 curl 客户端回放时序问题，非重构引入
- `tool_calls=0`（年化计算提问）：qwen3.6-flash 对简单计算选择心算，工具确在 Toolkit 中；属模型决策，非架构缺陷
- Nacos 8848 持续 502：按设计用本地快照，不影响能力
- memory / web-search 的 MCP 在 agentscope 侧 `Not Found`（mode=auto 兼容坑，见日志）：框架 `MCPClient` 硬编码 `mode="auto"` 无配置参数，本轮未处理，列为遗留

### 6.4 两种数据源接入 SOP

**方式一：Skill + MCP**（已有 MCP Server 的数据源，如 iFinD / web-search / memory）
1. 写 `skills/<name>/SKILL.md`：front matter 声明 `metadata.tools: ["mcp__<server>__*"]`，正文写明何时用、工具签名、参数口径、结果判读（说明底层走 MCP）
2. 用 `scripts/register_<name>_mcp.py` 注册 MCP Server 到 Nacos（含 toolSpec）
3. 用 `scripts/register_<name>_skill.py` 打包上传 SKILL.md
4. 运行时：`NacosCapabilitySource` 同步 MCP 配置 → `MCPManager` 连接发现 → `ToolRegistry` + `AuditedTool` 注入 Toolkit；Skill 走原生 `skills_or_loaders` 提供渐进披露
5. **无需改 Agent 核心代码**

**方式二：Skill + Script**（无 MCP Server、只有 HTTP API/SDK 的数据源）
1. 写 `skills/<name>/SKILL.md`：正文讲清何时用脚本、参数口径、结果判读
2. 写 `skills/<name>/scripts/<impl>.py`：底层 SDK/API 调用函数（纯 Python）
3. 写 `skills/<name>/scripts/manifest.json`：`tools[]` 声明 `name/script/function/description/input_schema/read_only`
4. 发布 Skill（Nacos 或本地快照物化到 `.cache/nacos/skills/<name>/`）
5. 运行时：`build_skill_script_tools(ctx)` 扫描已注册 Skill 的 manifest → 白名单加载函数 → 框架 `FunctionTool` 包装 → 注入 Toolkit
6. **新增数据源零 Agent 核心代码修改**（参考 `skills/local-calculator/`）
7. 安全边界：只从已注册 Skill 目录加载、脚本路径不得逃逸、只执行白名单声明的函数

### 6.5 保留自研模块及必要性（框架原生无等价）

| 模块 | 保留理由（源码核实）|
|---|---|
| `EvidenceCollector` | 证据编号 `E{turn}-{seq}`、同参去重、引用溯源、空结果不占号——框架无此概念 |
| `ToolRegistry` / `ToolDefinition` | 带 source_kind/provider/permission/channel 业务元数据、agent_name 冲突检测、按 source 反注册（Nacos 热更新需要）；框架 Toolkit 无等价 |
| `AuditedTool` / `ToolRuntime` | 承载证据采集、预算扣减、租户权限、超时；框架 `ToolMiddlewareBase` 可作插拔点但业务逻辑仍需平移 |
| `Budget` | 跨会话工具次数/时间上限；框架 `ReplyBudgetControlMiddleware` 仅 per-reply token 加权 |
| `persist_turn` | 审计落库 + RLS + worker fence；框架无持久化 |
| `EventBridge` / SSE 网关 | 对外 wire 契约、重放、断线续传；框架有强类型 AgentEvent 但无对外序列化层 |
| `agent_eval` | 离线评测采集；框架无 eval 模块（tracing ≠ eval）|
| `NacosCapabilitySource` | Nacos AI Registry 适配 + 快照降级 + ZIP 安全物化；框架 hub 只有 github/claw |

### 6.6 未完成事项与遗留风险（不伪造）

1. **Answer Eval 重构前后定量对比：未做**。原因：① 用户已确认 iFinD 全部下线、web-search MCP 连不上，在线回答质量必然退化且无法归因到重构；② 重构前 `.env` 已是 `FAST_PATH_ENABLED=false`，快路本就关闭，移除它不改变实际行为，对比无信息量；③ 双分支各跑一遍完整 60 题 live eval 成本高、耗时长。已用离线 frozen 数据验证评分链未破坏。若需严格对比，须先恢复 iFinD 并接受双分支 live 评测成本。
2. **Skill+Script 端到端 LLM 自主调用：未稳定触发**。工具确实在 Toolkit 中且可被正确调用（单测 + 真实调用验证），但 qwen3.6-flash 对简单计算题倾向心算，`tool_calls=0`。属模型决策，需更强提示或复杂问题才能稳定触发，非架构缺陷。
3. **新增测试 Skill 的真实 Nacos 发布：未验证**。Nacos 8848 持续 502，仅用本地快照路径物化验证。
4. **agentscope MCP mode=auto 兼容坑：web-search 已绕开，memory 仍遗留**。框架 `MCPClient._create_sdk_client` 硬编码 `mode="auto"` 无配置参数，导致无状态 Streamable HTTP 服务 `list_tools()` 报 `Not Found`（实测 `connect()` 成功、`list_tools()` 抛 `MCPError('Not Found')`，`is_stateful=false` 无效）。**web-search 已通过迁移到 Skill+Script 直连彻底绕开该坑（见 6.7）**；memory MCP（8766）仍有同样问题，属另一遗留，本轮未动。
5. **工具层深度精简（阶段 B）：保守处理**。经源码核实，`ToolRegistry`/`ToolDefinition`/`AuditedTool` 均承载框架无等价的业务治理，机械删除会破坏 Evidence/预算/租户能力，违反"不得伪造验证、不得破坏能力"。按任务"根据实际调用关系确定最终实现"的授权保留。真正可安全移除的纯冗余（快路）已移除。
6. `tests/test_db_scripts.py` 收集错误为重构前历史遗留（`scripts/migrate_split_db.py` 引用已删除的 `_env`），与本次重构无关，全量测试用 `--ignore` 排除。

---

### 6.7 web-search 从 MCP 迁移到 Skill+Script 直连（2026-12-18 追加）

**背景**：用户选择"改成 Skill+Script 直连"作为 web-search MCP `Not Found` 问题的修复路径。目标是既绕开 AgentScope `mode="auto"` 协议坑，又完整保留治理与证据链。

**关键设计决策**：裸 `FunctionTool`（初版 Skill+Script 接入方式，如 local-calculator）不写 `EvidenceCollector`，会丢证据链。因此 web-search 不走裸 FunctionTool，而是作为 `source_type="script"` 的 `ToolDefinition` **注册进 ToolRegistry**，经 `create_tools()` → `AuditedTool` → `ToolRuntime` → `collector.add_outcome()` 的统一审计链执行。权限、预算、去重、证据链行为与 MCP 工具完全一致。

**改动清单**：
| 文件 | 改动 |
| --- | --- |
| `skills/web-search/scripts/search.py` | 新增：从 MCP Server 抽取的纯搜索函数（httpx + 标准库），provider 选择逻辑不变；返回结构含 `raw_text` 供证据链；`_fetch` 在环境代理 502/超时时自动直连重试 |
| `skills/web-search/scripts/manifest.json` | 新增：声明 `web_search` 工具，`source.provider=web`（进网页搜索证据渠道）、input_schema |
| `skills/web-search/SKILL.md` | `metadata.tools` 从 `mcp__web-search__*` 改为 `web_search`，版本 1.0.1→2.0.0，正文说明 Skill+Script 直连 |
| `services/.../tools/skill_script_tools.py` | 新增 `build_skill_script_definitions()`（manifest→ToolDefinition）与 `call_skill_script()`（脚本→统一 ToolOutcome，同步走线程池、异常兜底） |
| `services/.../tools/agentscope_tools.py` | `create_tools()` 支持 `source_type=script`，新增 `_script_executor()` |
| `services/.../tools/tool_registry.py` | `build_tool_registry()` 额外注册 Skill 脚本定义 |
| `services/.../agents/agentscope_runtime.py` | `_toolkit()` 移除裸 `build_skill_script_tools()` 注入，统一走审计链 |
| `.cache/nacos/state.json` | web-search MCP `enabled=false`（保留配置，不再建连）；web-search skill 版本 2.0.0、capabilities 加 `script` |
| `tests/test_skill_script_audit_chain.py` | 新增：覆盖定义生成、registry 注册、AuditedTool 写 web 证据（多条来源拆分）、异常兜底 |

**验证结果（真实执行）**：
- 专项测试 8 passed；全量 `tests/` 595 passed（排除历史遗留 `test_db_scripts.py`）。
- 改造前实测：`MCPClient.connect()` OK、`list_tools()` 抛 `MCPError('Not Found')`；worker 日志 `mcp_connect_failed server=web-search`、`nacos_mcp_applied failed:1`。
- 改造后：新 worker 启动 `nacos_mcp_applied {'added':11,'failed':0}`，无 web-search 连接尝试；registry/discovery 实测含 `web_search`（`source_type=script`, `provider=web`）。
- 端到端真实提问："宁德时代匈牙利工厂最新进展" → worker 日志连续 `tool_exec tool=web_search source=script status=ok`；最终 assistant 消息落库 **16 条证据**，`source_kind=search`，`source_title` 为真实搜索结果（财新、纽约时报、DW 等）。证据链完整保留。
- 网络说明：本机环境注入的 `HTTP_PROXY=127.0.0.1:54613` 对公网搜索返回 502；worker 重启时清空代理变量，`_fetch` 亦有代理失败直连兜底。Tavily/Bocha/Google News/国家统计局四路后端均可用。

**结论**：web-search 的 MCP 协议问题已通过架构迁移彻底解决（不再依赖 MCPClient），证据链与治理未破坏。新增数据源的标准方式见 6.8。

### 6.8 新增 Skill+Script 数据源 SOP（最终版）
1. 建 `skills/<name>/scripts/`：纯函数脚本（同步/异步均可），返回 dict（含 `raw_text` 字符串）。
2. 写 `scripts/manifest.json`：`tools[]` 声明 name/script/function/input_schema/read_only，以及 `source`（provider/kind/kind_label/label，决定证据渠道）。
3. 写 `SKILL.md`：`metadata.tools` 用 manifest 里的工具名（非 `mcp__*`，因底层是脚本），正文写明何时用/参数口径/结果判读。
4. 物化到 `.cache/nacos/skills/<name>/`（运行时根目录；Nacos 在线时由 ZIP 下发，离线时本地快照）。
5. 无需改 Agent 核心代码：manifest → ToolDefinition → ToolRegistry → AuditedTool → collector 全链路自动打通，证据进 SSE 与历史。

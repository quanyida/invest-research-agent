# AKShare 官方分类 Skill 驱动发现（REQ-AGENT-038）

## 调用链

```mermaid
flowchart TD
    I["Run 初始化：基础工具、Skill 元数据、discover_financial_tools"] --> M["AgentScope Reply / ReAct 模型"]
    M -->|需要领域知识| S["原生 Skill viewer：读取 SKILL.md"]
    S -->|必要时| R["read_financial_skill_reference：按 query 返回少量候选"]
    S --> M
    R --> M
    M -->|已有适用独立工具| T["Run 独立 FunctionTool: MCP get_data + 原治理"]
    M -->|缺少适用工具| D["discover_financial_tools（明确指标/市场/期间）"]
    D --> A["本地候选排序 + AKShare 官方搜索 + 覆盖/去重"]
    A --> V["已锁定官方契约校验 / Catalog Allowlist"]
    V --> G["原生 FunctionTool + Toolkit.add_tool（当前 Run）"]
    G --> M
    T --> E["EvidenceCollector → Answer Guard / Claim Checker → RunResult"]
    M -->|无需金融数据| F["普通回答，不激活 Skill、不执行搜索"]
```

旧：`Runner.stream -> ToolLoader.toolkit -> prepare_discovery -> activate(question, initial=True) -> 官方搜索 / Jev catalog recall -> selector.select -> FunctionTool -> add_tool`，随后启动 Reply。
新：`prepare_discovery` 只建立本轮只读发现能力及缓存的不可变契约字典（不是对用户问题的搜索）。初始化不搜索、不评分、不注册独立 Tool，旧 Selector 配置不控制生产 Run。Jev 模块保留给历史离线评估脚本，不再参与正常 Agent 请求。

## 官方分类覆盖

锁定 AKShare 1.21.1，官方 commit `ab8af016925ab9aa0b02f366ac706e775cfa61b2`。
另从官方仓库 main 1.21.3 的 `399b5146075c9b8935a8910fa5038b7522a2a87a` 核验文件和接口集合。
两份官方文档九页各自的接口声明与 Catalog 一一相等：392/392，新增/缺失/重复 0（只说明文档接口名集合未变化，不宣称新版本契约均相同）。
`stock.md` 是目录及基础信息页，不含接口，不额外生成第十组。

| 官方页面 / Skill | Catalog | 已核验可独立执行 |
|---|---:|---:|
| stock_quote.md / akshare-stock-quote | 81 | 77 |
| stock_finance.md / akshare-stock-financial | 49 | 49 |
| stock_holder.md / akshare-stock-holder | 36 | 36 |
| stock_issue.md / akshare-stock-issuance | 43 | 43 |
| stock_valuation.md / akshare-stock-valuation | 20 | 20 |
| stock_flow.md / akshare-stock-flow | 64 | 62 |
| stock_board.md / akshare-stock-board | 46 | 46 |
| stock_research.md / akshare-stock-research | 38 | 38 |
| stock_other.md / akshare-stock-other | 15 | 15 |
| 合计 | 392 | 386 |

原契约拒绝的 6 个接口仍保留索引，不新增执行权限：stock_dzjy_mrmx、stock_dzjy_mrtj、stock_individual_basic_info_xq、stock_individual_spot_xq、stock_individual_basic_info_us_xq、stock_individual_basic_info_hk_xq（parameter_type）。中台原来的 `data_category`、字段契约及 TTL 完全不改。9 组仅是领域导航及运行时工具统计的官方文档分类，不用它推断接口业务语义。

索引位置 `services/agent-service/agent_service/tools/skill/akshare-stock-*/references/interface-index.md`，确定性生成器：
```sh
python scripts/build_akshare_skill_indexes.py --check --official-docs-dir <官方checkout>/docs/data/stock
```
生成器可检查已固定或当前官方文档的新增、移动、缺失、重复；不主动更新 Catalog 或启用未核验接口。

## AgentScope 2.0.12 源码边界（实查安装包）

- `skill/_local_loader.py::LocalSkillLoader.list_skills/_load_single_skill` 会读取整个 SKILL.md 在本地解析 frontmatter 和缓存 markdown，mtime 相同复用。不能误称首次物理磁盘零读正文。
- `tool/_toolkit.py::get_skill_instructions` 渲染模板；项目通过支持的 `skill_instruction_template` 参数仅呈现 name/description，不含机器绝对路径或正文；`agent/_agent.py::_get_system_prompt/_prepare_model_input` 构造 System 和实际外发 Tool Schema。
- `tool/_builtin/_skill.py::SkillViewer.call(skill, _agent_state)` 读取已可用的 Skill 对象，返回 `ToolChunk(TextBlock(markdown))`；无 reference 参数、无可用通用文件读取。窄域只读工具仅允许本轮成功阅读的九个 Skill 的两个固定文件、不允许任意路径、符号链接越界或大于 64KiB；不是另造 Skill Loader。
  - Reference 索引 query 必填，本地读取并验证部署文件后按相同 392 Catalog 检索候选，默认 4 条、每页最多 8 条，offset 可继续翻页，scope=all 可跨官方组。未声明字段保持未知，预览不替代实际注册 Schema；data-guide.md 仍按需完整读取。原生 on_acting 公共 Hook 审计成功 ToolResponse，同时支持多个 Skill。AgentScope 对 concurrency-safe 工具并发批处理；Reference 依赖成功 Skill 读取，标记非并发安全。若模型在同一回复先列 Skill 后列 Reference，原生顺序保证读取成功，无另一个模型调用。相同材料已实际保留在 AgentState.context 才返回复用提示；若压缩后丢失则重新返回内容，没有全局裁剪或伪造激活。
- `Toolkit.add_tool(..., group_name="basic")` 可能覆盖同名 Tool，因此生产代码保留 Run-scoped 互斥和去重。每轮 `_prepare_model_input` 重新获取工具 Schema，下一轮直接看到增量；Skill 读取不触发注册。
- 领域 Skill 指导 LLM 生成具体搜索需求；不把 Skill 分组作为强制的 endpoint filter，避免官方不同页存在交叉能力时错误拦截适用接口。本地候选排序使用 Catalog 描述/官方章节、返回字段及参数的中文 n-gram/词频权重、有限同义词和明确市场兼容性，已激活官方组只提供排序优先。必要时从所有组召回匹配；新增候选仍须官方搜索确认、已验证 registry 允许。AKShare 官方搜索函数未改，既有已激活接口实际参数和原始数据的适用性规则未改。已适用的裸接口名避免重复搜索；失败、错主体、错期间或字段缺失仍可扩展，剩余需求按批继续。

## 兼容性和安全

动态与中台启用时仅挂载官方股票九类（其他非中台业务 Skill 保留）；两旧中台工作流 Skill 在动态关闭或无法准备动态发现时保持兼容。已启用动态发现而 Skill 上下文明确关闭时，不提示不存在的 Skill，仍可直接运行时检索。用户原有模型和服务配置不会被修改。

独立工具仍沿用原 MCP Governance、Catalog、参数、EvidenceCollector 和核验链路。Trace 采用原 AgentScope TracingMiddleware 和 OTLP 双层白名单，记录真实元数据/正文读取/参考读取及状态、候选名称、已激活名称、实际生成与注册、真实工具调用、耗时及 provider Usage；搜索词仅保留官方已验证接口名及安全预置领域标签，不记录原始问题、Token、文件正文或密钥。为什么读取某 Skill 由其领域标签及随后查询的安全标签体现，不生成或泄露模型私有思维。Trace Viewer 历史 Jev Span 无需迁移。

真实模型的 paired 验收方案与命令：[Skill Eval](../agent_eval/dynamic_tools/README.md#skill-runtime-paired-evaluation-req-agent-038)。详情以开发报告和实际原始运行报告为准。


### 成本与观测契约（第二轮优化）

- 同一 Run 内 reference 查询缓存键为 Skill/文件/query/limit/offset/scope（最多 64），官方搜索缓存键为实际查询及选项（最多 128）；缓存仅复用本地资料/目录，不缓存市场数据或业务成功状态。工具重复发现仍记录请求，实际搜索调用与 cache hit 分列。确切已注册接口可直接用；只有候选歧义时再读 Reference。
- `meta.dynamic_tool_groups.model_requests[].stage_payloads` 针对真正传入原生 AgentScope on_model_call 的消息/动态工具 Schema 分类记录 UTF-8 内容体积：九组元数据、正文、Reference、发现输入/输出、新工具 Schema 和金融结果，**不是完整 HTTP wire bytes 或 Token 估算**。模型 API 不返回逐片段 Usage，各项 `tokens=null, token_usage_status=unavailable`；总体输入/输出 Token 继续使用真实 provider Usage。重复注入相同内容计入每轮体积。
- Trace 安全属性补充 Reference 候选接口名、返回体积、是否复用，发现实际 lookup 次数及 cache hits；Agent 导出和 Trace Viewer 接收器双层白名单。完整查询、参考文件正文、工具返回和模型提示词均不新增外发。
- 20 题原始问题、Gold、Fixture、评分函数保持不变；模型自主决定是否需要阅读领域指导，按需激活率单独报告，不能把没有激活等同于数据必然失败。

# 开发交付报告：AKShare 官方分类 Skill 驱动工具发现

- REQ-ID：REQ-AGENT-038
- 开发分支：`feature/REQ-AGENT-038`
- 真实基线：`a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32`（已合并 PR #56）
- 实现 Commit SHA（GitHub）：`1bc9789db7fda4baa93c199ffe2b5145a8af2cef`
- 本地测试实现 `f7058c28cff75d5546572c5e54ee63723a8376ce` 的 Git tree 与 GitHub 实现完全一致：`127a2dd46217d6ed1f8b4cc2ca0bacddace7a946`。
- 当前状态：**代码及确定性回归完成；20 题真实 LLM 对照与真实模型 Trace 未完成，Draft，不具备最终验收结论。** 开发机 Windows 暂离线；不访问或迁移私密模型配置，不用替代模型伪造回归。

## 1. 源码与实现链路

详见 [架构、源码位置、官方映射和流程图](akshare-skill-discovery.md)。
原先在 `ToolLoader.toolkit` 建立 toolkit 后调用 `RunFinancialTools.activate(question,initial=True)`，
内部有官方检索 / Jev 全目录粗召回，再调用 `selector.select` 评分、排序、去重、核验、注册。
现在初始化没有任何用户问题相关搜索、远程 Jev 调用或独立数据 Tool 注册；
仍准备缓存的不可变官方契约字典（首进程校验签名，不是搜索）以及必要 MCP 基础工具。
原生 Skill Viewer 在 ReAct Loop 内返回正文，项目按需提供严格受限的 read-only reference，
之后仍由原 discover_financial_tools → official search → contract check → 原独立 FunctionTool → `Toolkit.add_tool`
完成注册，下一次模型输入自然包含新的真实 Schema。

使用 AgentScope 的原生 `LocalSkillLoader`、`get_skill_instructions` 模板、`SkillViewer.call` 和
`MiddlewareBase.on_acting/on_model_call`。源码实查显示 LocalSkillLoader 在磁盘读取/缓存完整 Markdown，
首轮模型仅收到 name 与 description；正文由原生 Skill 调用返回。不实现第二套 Skill Loader，
不增加模型请求。参考资料没有原生读取接口，新增仅限成功激活的部署内 Skill 的两个固定文件名。
启用动态时九组，禁用/失败保留原兼容工作流；用户另有非中台 Skill 不受影响。

Jev 模块及旧离线研究资料保留，生产 Run 不再调用。测试将历史独立 selector 评分协议与新运行时
验收分开，初始激活的旧断言由「初始无注册」及实际 Loop 注册断言替代；原 30 题 Gold 未修改。
旧 `INVESTMENT_TOOL_SELECTOR_*`、`INVESTMENT_DATA_TOOL_INITIAL_LIMIT` 不再影响生产运行。
现有工具适用性（主体、市场、期间、字段及实际 Evidence）规则保留；裸接口名已适用时无须重复搜索。
扩展上限较小时，明确需求分批，未处理项记录并允许继续，不静默丢弃。

## 2. 官方映射及 Skill 成果

官方 pin `ab8af016925ab9aa0b02f366ac706e775cfa61b2` 与当前官方 main
`399b5146075c9b8935a8910fa5038b7522a2a87a` 的九页接口名集合和项目 Catalog 一一比对：
392/392、未匹配/新增/重复均 0；386/392 通过运行时签名和官方契约，既有 6 个 parameter_type
不匹配保留而不放开执行。未改变中台的任何接口、缓存或业务分类。

9 × SKILL.md、9 × interface-index.md、9 × data-guide.md 全部位于
`services/agent-service/agent_service/tools/skill/akshare-stock-*/`，见架构页各组计数。
发行与分红、估值、行情、财务、股东、资金、板块、研报资讯及其他各有不同领域口径指南。
完整参数与字段契约仍使用当前 Catalog 和实际独立工具 Schema。

## 3. 原生执行、Trace 和证据

[原生 Loop 的实际脱敏 Trace](akshare-skill-native-trace.json)（使用真实 AgentScope 2.0.12 的
Reply、脚本化模型和确定性 MCP 测试返回，**非真实 LLM**）：
`skill_metadata → execute_tool Skill → execute_tool read_financial_skill_reference →
execute_tool discover_financial_tools → tool_discovery / akshare_search / tool_deduplication /
official_contract_validation / independent_tool_generation / dynamic_tool_registration →
execute_tool stock_profit_sheet_by_report_em`。
本 Trace 同一根 trace_id，真实时间/耗时、新接口在下一轮实际模型 Schema 中出现；Evidence E1-1。
没有 Jev span。记录名称、各阶段计数、实际注册、隐私安全搜索标签；不记录完整查询或正文。
Trace 接收端及前端详情组件同步扩展白名单，旧 selector 历史 Trace 仍可查看。没有诱导性估算 Token。

另启动独立 loopback fixture MCP 服务，健康返回 392 个接口和锁定 commit。
实际 native Toolkit 在初始 0 个独立接口、9 个 Skill 元数据的基础上，以 discover
注册 stock_lrb_em，实际通过 MCP get_data 读取固定行，正常产生 E1-1。
此步骤只验证真实服务协议和取证，不计入真实模型回归或线上金融数据成绩。

## 4. 测试结果

| 检查 | 实际结果 |
|---|---|
| AKShare 官方 pinned / current docs 与 9 个索引 | 392/392，零接口集合差异，`scripts/build_akshare_skill_indexes.py --check` 通过 |
| 原基线专项原始测试 | 137 passed |
| 改造后早期相关专项（包含 native traces / citation chain 之前的新增结果） | 143 passed |
| 新 Skill、配对用例及 receiver 专项 | 22 passed（随后另补批次上限专项，纳入最终全量） |
| 最终 Linux Cloud 全量（Agent/API/Eval/Trace backend 原有收集范围） | **1241 passed, 26 skipped, 1 warning** |
| Trace Viewer 前端单元测试 | 4/4（node --import tsx --test tests/trace.test.ts） |
| Trace Viewer TypeScript + Vite production build | 成功，既有大 chunk 提示 |
| 独立真实 loopback fixture MCP 协议 | 健康、动态注册、实际 get_data、Evidence 均成功 |
| Windows + PostgreSQL 独立回归 | 未执行（Windows 当前离线；不声称 26 skip 的 PG / 条件测试通过） |
| 新旧真实模型 20 问题及各 5 个真实先行 Run | **未执行，0/20 对 0/20** |
| 真实 LLM Answer 通过率、Skill 精确率/召回率、Evidence、Token、P50/P95、LLM 轮次 | **待验收，暂无结果** |
| 真实上游数据烟测与真实 LLM Trace Viewer 验收 | 待本地真实配置恢复 |

Linux 测试专用环境：Python 3.12.16，AgentScope 2.0.12，AKShare 1.21.1（锁定 Git 源码安装）。
Cloud 既有 SOCKS5h 环境与锁定 httpx 0.27 解析不兼容，测试时把 ALL_PROXY 的 scheme 规范为 socks5；
同一测试进程指定 OTEL_TRACES_SAMPLER=always_on 以避免 Cloud 默认采样丢弃测试 Span。
未改生产依赖、配置或代码以绕过测试环境问题。使用原 pytest 收集范围与原断言；条件性 skip 不计通过。
前端 tsx CLI 在 Cloud 不能开 IPC pipe，使用 node --import tsx 等价测试入口，4 个测试全部执行。

## 5. 真实模型专项接续

新增 [固定 20 问题矩阵](../agent_eval/cases/dynamic_akshare/skill_workflow_v1.jsonl)（39 目标原始事实，
单领域/综合公司/上下文追加/交叉领域各 5；5 个追问的先行 Run 独立实际执行且回答带入 ChatContext）。
[可复现 runner](../agent_eval/dynamic_tools/skill_eval.py) 复用已有生产 AgentScopeRunner、
真实模型、官方检索、MCP fixture、事实/引用评分。分别以原 merged commit 和新分支运行，实际 Usage 缺失
不伪造为 0；旧策略真实 Jev 请求耗时及 Token 纳入总成本。失败、超时、缺数据均保留分母；
将原严格值+引用与更严的原始 Evidence 校验分别统计。真实模型必须从用户项目 .env 读取，
不将密钥上传、写入报告或切换供应商。配对协议详见 [使用说明](../agent_eval/dynamic_tools/README.md#skill-runtime-paired-evaluation-req-agent-038)。

## 6. 修改文件与边界、风险

- 运行时、提示词、脱敏 trace：agents/{agentscope_runtime,context,otel_tracing}.py
- 目录与查找：tools/akshare/{catalog,catalog_metadata,coverage,selector,toolkit,skill_reference}.py；
  tools/loader.py、registry.yaml、pyproject.toml、.env.example。
- 文档：27 个 Skill 文件及原 Skill README、索引生成器、REQ-AGENT-038、需求台账、系统提示词、
  架构和服务契约、配对评测 README、此报告以及 native Trace。
- 验收：新增 Skill、配对、Trace receiver 测试；更新因取消初始激活和 14 组替换而过时的
  测试断言，保留原权限、证据、原始字段、异常、作用域、旧离线 selector 协议及 Gold。
- Trace Viewer 后端 parser、前端 SpanDetail：显示名和值白名单；不改变存储 Schema 或 SSE。
- **未修改**：金融数据中台、其 392 Catalog、官方 ak.search、独立 Tool 实际执行与治理机制、
  EvidenceCollector、Claim Checker、Calculation Receipt、AgentScope ReAct Loop、
  数据库、已有 Answer Eval Gold。无迁移、无服务部署、无 main 合并。
- 风险：主模型是否稳定地先读适用 Skill、给出精确需求、正确选择数据/引用，
  必须靠实测而非静态推断。新增 Skill 请求可能增加主模型 Token 或轮次，不能仅因 Jev 请求清零
  宣称更省成本；最终真实比较待原设备连接。

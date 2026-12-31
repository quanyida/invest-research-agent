# 开发交付报告：AKShare 官方分类 Skill 驱动工具发现

- REQ-ID：REQ-AGENT-038
- 开发分支：`feature/REQ-AGENT-038`
- 真实基线：`a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32`（已合并 PR #56）
- 实现 Commit SHA（GitHub）：`1bc9789db7fda4baa93c199ffe2b5145a8af2cef`
- 本地测试实现 `f7058c28cff75d5546572c5e54ee63723a8376ce` 的 Git tree 与 GitHub 实现完全一致：`127a2dd46217d6ed1f8b4cc2ca0bacddace7a946`。
- 当前状态：**功能、Windows/PostgreSQL 全量、真实模型两轮 20 题配对及真实上游烟测已完成；质量/成本发布门槛不通过，保留 Draft，不建议合并。** 真实 LLM 使用同一项目本地配置；凭据没有迁移或提交。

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
| Windows + PostgreSQL 独立回归 | **1267 passed, 1 warning**（前两次环境失败分别 1 项、17 项，保留记录，见 §7） |
| 新旧真实模型 20 问题及各 5 个真实先行 Run | 基线 20/20 完结，原方案与精确引导修正版各 20/20 完结；严格结果见 §7 |
| 真实 LLM Answer 通过率、Skill 精确率/召回率、Evidence、Token、P50/P95、LLM 轮次 | 已按原 Gold 回归并记录，修正版严格 16/20，未达基线 19/20 |
| 真实上游数据烟测与真实 LLM Trace Viewer 验收 | **通过**（真实东方财富接口、E1-1、16 Span；无 Jev） |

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
  宣称更省成本；Windows 真实比较已完成，实测结果及仍有风险见 §7。


## 7. 2026-12-31 Windows 真实模型验收与最小修正

### 7.1 测试口径

- 旧方案精确基线 `a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32`；第一版候选 `1988a8ce3dd2b3ddb4526d9ccdcddd4468b0157a`；修正版候选 `4e0b494a1c336ff453d99ff31beab7bb8839c64b`。
- 真实项目 .env 同一模型 `deepseek/deepseek-v4.1-flash-1214`，AgentScope 2.0.12、AKShare 1.21.1、Windows，基线使用已验证的 research-only Jev coarse 配置（真实 `/decisions` 用量纳入）。3 组各 20 个评分问题及 5 个实际先行 Run。均为独立本地 392 接口中台固定行、原生 Agent/实际 MCP 调用；合成数据用于同口径准确性评估，不是实时投资主张，不使用 Mock LLM。三组实际 25 个 Run/组的 Usage 均可用。基线复用同一次实际结果，未重复计费；原 Gold 不变。
- 首轮因为独立服务进程中断，K11 基线 smoke 的一次基础设施失败保留，随后在新端口重新执行；K01 基线已完成结果保留。基线完整结束后候选进程退出，检查 PID 并仅续跑缺失的 18 题。同一 SHA、模型和固定行。常规模型错误没有排除、不重试挑最优答案。
- 大表结果：[第一版原始配对指标及逐题 Trace](akshare-skill-real-eval-v1.json)、[7 题预先定义的修正专项](akshare-skill-real-eval-v2-targeted.json)、[修正版完整 20 题指标及逐题 Trace](akshare-skill-real-eval-v2.json)。仅发布固定数据用例 ID、真实 Usage、判定、接口名、证据编号、匿名隔离 Run 关联 Trace ID 及白名单 Span，不发布用户原文、Prompt、工具原始完整输出或密钥。真实上游另见下节。

### 7.2 真实配对结果

| 指标（20 个评分 Run） | PR56 旧方案 | Skill 第一版 | Skill 精确引导修正 |
|---|---:|---:|---:|
| 完结 | 20/20 | 20/20 | 20/20 |
| 严格原值＋同句有效证据 | **19/20** | 16/20 | 16/20 |
| 原始字段/主体/日期取证 | 39/39 | 38/39 | **39/39** |
| 值与有效引用同句 | 38/39 | 33/39 | 34/39 |
| 目标独立接口注册及实际暴露 | 39/39 | 35/39 | **39/39** |
| 总注册工具数 | 93 | 144 | **48** |
| 重复注册 | 0 | 0 | 0 |
| 官方搜索调用 | 94 | 82 | **49** |
| 重复搜索 | 9 | 3 | **0** |
| Skill 精确率（目标/激活） | N/A | 31/36 (86.1%) | **34/36 (94.4%)** |
| Skill 召回率（目标/应激活） | N/A | 31/34 (91.2%) | **34/34 (100%)** |
| LLM 主模型轮次总计 | **81** | 186 | 136 |
| 主模型 Token 均值 | 28,336.20 | 98,312.60 | 87,811.50 |
| Jev Token 均值 | 15,342.15 | 0 | 0 |
| 总 Token 均值（实际 Usage） | **43,678.35** | 98,312.60 | 87,811.50 |
| P50（秒） | **16.531** | 25.703 | 21.813 |
| P95（秒） | **45.297** | 90.609 | 54.828 |
| 含五先行 Run 总 Token | 1,034,554 | 2,478,662 | 2,464,444 |

| 场景 | 旧方案严格 | 第一版严格 | 修正版严格 | 修正版原始取证 |
|---|---:|---:|---:|---:|
| 单领域 | 4/5 | 5/5 | 5/5 | 5/5 |
| 综合公司 | 5/5 | 3/5 | 4/5 | 14/14 |
| 上下文追问 | 5/5 | 4/5 | 4/5 | 5/5 |
| 跨域 | 5/5 | 4/5 | 3/5 | 15/15 |

**精确发现有显著进步，但发布门槛没有通过。** 修正版注册数比第一版少 66.7%、主模型轮次少 26.9%、总 Token 均值少 10.7%；与旧方案相比仍约 2.01 倍 Token、1.68 倍模型轮次、P95 多 9.53 秒。虽然取证和注册达到 39/39，但严格答案仍低 15 个百分点。

### 7.3 实证根因、最小改动及局限

- 第一版 K01 单盘口字段：模型激活 quote Skill 但未读索引，宽泛词召回全市场快照和分钟行情；8 个无关独立工具注册，最终靠兼容工具取到正确证据。27 轮、232,588 Token，90.609 秒。K07 综合财务指标则先后注册 14 个，合计上限耗尽，目标利润表 `stock_lrb_em` 未暴露、缺原始数据。K10/K14/K16 有引用对应不足。原来基线 K04 有正确原始值但没有通过同句引用判定。
- 只修改 9 个 SKILL.md、`tools/akshare/toolkit.py` 的工具描述、现有 Skill 包测试断言：明确不知道准确接口名、多指标或首次候选不适用时先读本域索引；根据主体、市场、期间、返回字段选择准确接口名，多项独立需求以逗号分隔。已知准确名称可直接发现；Model 不被强制读取参考，原生 Skill、官方检索、原注册/配额/权限/证据路径、兼容回退均保留。不改变 Gold，不修改 392 Catalog。并非特殊问题硬编码。
- 7 个预定问题/控制样例 K01/K06/K07/K10/K14/K16/K19 首轮 3/7 严格→修正版 5/7，平均 Token 174,040→112,485（-35.4%），达成预定继续全测条件；随后完成余下 13 题，不混用不同候选 SHA。K01 改成一次准确注册 `stock_bid_ask_em`、10 轮、133,553 Token、37.672 秒。K07 三个目标接口均注册并实际取得原始数据，失败变成引用同句缺失，非取数缺失。
- 修正版严格失败 K07/K14/K18/K20：所有五个未通过同句引用的目标值均有正确原始事实、数值也正确；不放宽 Guard 或严格 Eval。K07 披露日期，K14 深股通收盘价，K18 两个跨域事实，K20 参考汇率的引用判定不足。首轮和第二轮不将所有未关联引用视为财务数据错误；系统仍有参与证据引用与最终组织的模型行为风险。
- 未知接口时读入整份本域 index 会显著扩大后续模型输入，额外 Skill/reference/搜索轮次也造成成本；真实调用轮次及 Usage 证实总体高成本，但 provider 未给出每种提示片段单独 Token，不声称精确归因、或仅靠进一步缩短提示词即可修复。下一步宜独立评估按目标字段定位已激活 Skill 的局部索引与事实对应引用，而非继续循环付费重测、降低标准或擅自引入新的选择器。
- 两组 Trace 均已持久化，第一版 K01 68 spans，修正版 K01 trace/精确发现链及其他样例见 JSON。未导出完整 Prompt、原始工具结果、URL/KEY。用户需要的真实链路不是脚本模型 Trace 替代。

### 7.4 真实上游独立烟测

- 问题：贵州茅台 600519，2025-03-21 不复权日线收盘价，明确东方财富官方历史接口。独立本地真实 AKShare provider、冷缓存（日志 `cache_hit=False`），没有固定 fixture。
- 实际取得一行 `stock_zh_a_hist_em`：日期 2025-03-21、代码 600519、收盘 **1573.75 元**，E1-1 被最终回答引用。记录了 `Skill(quote)` → `discover_financial_tools` → 官方检索（1 个确切候选，100 分）→ 契约核验 → 生成 → 注册 → 实际工具执行 → 最终引用。真实 Trace ID `1103505c81dd6121004e94c0ef9f25d8`，16 Span，状态 ok；4 次模型调用、22,422 实际 Token、12.609 秒，Jev 0，未读 reference（问题已明确给出接口名）。上游取数耗时 922ms。
- [白名单真实上游 trace](akshare-skill-live-upstream-trace.json) 独立于固定数据配对；仅说明本次查询实际返回的公开历史数据，不作为 20 题人工 Gold 的校核值。

### 7.5 Windows/PostgreSQL 回归与交付

- 修正版 `4e0b494` 完整 Windows + 隔离 PostgreSQL 16，`REQ007_TEST_POSTGRES=1`，独立临时库、原有 Agent 和 AKShare 依赖，**1267 passed, 1 warning in 74.66s**。Starlette 已有 deprecation warning。
- 先前同一代码第一次 1266 pass/1 fail（子进程未继承独立 AKShare 安装路径）；第二次 1250 pass/17 fail（过长 pytest 基础目录触发 Win32 路径长度，含既有 File Workspace/collector）。通过将原 Agent site-packages 放在原 AKShare site-packages 前，并传给子进程、换短的独立 pytest 目录，全量重新执行，无删除测试、跳过断言或业务修复。原两次日志均保留在本地验收目录。
- 修改清单：原 §6 的范围不变；额外修正版 9 个 SKILL.md、toolkit.py、test_akshare_skill_discovery.py，以及真实测试报告/需求记录/白名单 Trace。所有真实验收使用独立测试工作树、DB、缓存、Trace，未改原 main、未部署或重启用户服务。

**决策：PR #58 保持 Draft，不建议将当前 Skill-only 方案作为正式默认生产变更合并。** 功能/测试覆盖与官方契约、Skill 召回、精确发现均通过；真实严格答案与总体 Token/延迟未达到基线。下一轮优化应先由用户确认，避免以盲目全量耗费替代问题定位。

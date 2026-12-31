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


## 8. 2026-12-31 Skill 精准检索与成本优化验收（原 PR #58）

本轮从 `be88e75647f367b26d6e5308e5cc430e6502fde7` 继续开发，仍为
`feature/REQ-AGENT-038`，不另开 PR。实际最终运行候选
`9c71b9e9ce1b094fefaf497a33160638ef830d9f`；第一轮优化 `59ab0fb` 的完整 20 题也保留，
没有删除历史验收 §7 或重新选择最佳单题结果。**不修改 Gold、Rubric、测试输入、Fixture 或评分规则。**
A/B 复用已有真实记录，C1、C 两次重新运行。每组均使用同一实际配置的
`deepseek/deepseek-v4.1-flash-1214`、AgentScope 2.0.12、固定 39 项原始数据的隔离 MCP fixture；
每组 20 个评分 Run + 5 个真正的先行 Run，真实模型 Usage 25/25 均可获取。测试数据是合成固定值，
不是当前行情或真实公司财务数字；本轮没有另外刷新 §7 的真实上游历史烟测。

完整逐题、分阶段、白名单 Trace 及中间尝试见 [本轮真实评估数据](akshare-skill-optimization-eval.json)。

### 8.1 根因：55 次额外模型调用的实际来源

使用 A（原 Jev）与 B（上一轮 Skill 修正版）20 个相同评分 Run 的 tool_start.round，
按每轮真实活动互斥分类（同一模型轮可调用多个工具），不是将每一个 Tool Call 当成一次 LLM。
A 81 轮，B 136 轮，**净增加 55**。

| 互斥轮次类别 | A | B | 差额 |
|---|---:|---:|---:|
| compat_or_other | 5 | 15 | +10 |
| compat_or_other+data | 3 | 0 | -3 |
| compat_or_other+discovery | 1 | 0 | -1 |
| data | 38 | 34 | -4 |
| data+discovery | 4 | 0 | -4 |
| data+reference | 0 | 2 | +2 |
| discovery | 9 | 25 | +16 |
| discovery+skill | 1 | 2 | +1 |
| no_tool | 20 | 20 | +0 |
| reference | 0 | 20 | +20 |
| reference+skill | 0 | 4 | +4 |
| skill | 0 | 14 | +14 |

- B 中 26 个模型轮包含 reference（20 个纯 reference、4 个 Skill+reference、2 个 data+reference），另有 14 个纯 Skill、2 个 discovery+Skill。B 实际 Skill Call 36、Reference Call 41、Discovery Call 27；A 对应 1、0、15。B 参考读取 35 次成功、6 次错误；成功读取中相同 Skill 或相同 reference **未出现重复成功读取**，主要开销是首次整份索引及新增步骤，不是重复激活本身。K14/K05/K02/K11/K17 的错误发生在先激活成功之前的读取。
- 将 B 的 35 次成功读取按当时部署文件实际字节数核对，全文参考合计 **500,109 B**、单次最大 **24,491 B**（这是原工具返回前的源文件体积，不冒称 provider 逐片段 Token；后续模型请求是否截断、每轮重复的实际历史分段体积此前未记录）。B 模型真实平均 input=85,114.55，output=2,696.95；A 主模型 input=26,500.85，output=1,835.35，Jev 另计。
- K02 由 2→15 轮，K17 由 4→12，两个案例分别发生多次候选发现、补查/兼容工具调用；B 重复相同 Tool 参数哈希只有 1 次（K06）。同一工具不同参数不是必然重复。上轮增加的成本确实包含多阶段查找、工具 Schema 和重复携带上下文，不能将 55 轮全部归因于 Skill 或假设 Reference 消耗精确多少 Token。

### 8.2 最小实现

- 新增 `tools/akshare/reference_search.py`：使用现有 Catalog 的官方描述、章节、返回字段、参数说明；中文 2–4 字片段、英文词、精确接口名、有限通用同义词及目录文档频率权重做确定性候选排序。已激活组是排序优先，明确市场/深港通与沪港通等兼容性检查防止明显跨市场错误；无法确定语义仍保守。没有新 LLM/Jev/向量库/全文数据库。候选不是执行授权；完整 392 映射仍在原文件中。
- `read_financial_skill_reference` 读取索引时必须给具体 **query**；默认 4 条，1–8 条一页，offset 翻页，scope=all 扩域。返回接口名、用途、声明字段（不完整则标注）、必要参数预览；未知字段不猜测，不发送整个分组表。完整 data-guide.md 仍可按需读。文件路径/激活/符号链接/大小校验仍在；工具不注册接口。全部符合契约的匹配候选可通过扩大范围/翻页继续查看，不把默认页数当全部召回。
- `coverage.py / toolkit.py`：自然语言具体缺口也可本地排序后经 AKShare 官方搜索和已验证 registry 确认，模型可跳过独立 Reference 往返。明确多需求用分号分开，精确接口名仍可批量。当前组优先但不封闭，只有明确接口与字段/市场/参数适用性成立才复用，原失败/空结果/错主体错期间补查仍可用，不改官方 search 源码或原数据中台。保留 `Toolkit.add_tool()` 和 Run 注册预算。
- 原生 Skill Viewer 保留。Reference 依赖本 Run 原生 Skill 成功读取，因此声明非并发安全；AgentScope 的 _batch_tool_calls 会按原模型顺序串行执行该项，同一回复中先列 Skill 后列 Reference 即可，不修改 Agent Loop。若先给无权限的 reference 请求仍拒绝。相同 reference 本地结果按 (skill, reference, query, limit, offset, scope) 缓存（64 项）；官方 lookup 按查询和选项缓存（128 项）。相同 Skill/Reference 只有此前完整结果仍在当前 AgentState.context 时才返回复用提示；被压缩则重新返回。不删除模型上下文中的原始证据或回写未完成 Run，不缓存业务成功状态。
- 九个 SKILL.md 去掉重复长篇通用流程及冗余注入，保留领域名称、覆盖面和特有口径；明确单个交易日按契约使用准确的起止日期。统一的发现、引用格式和原始证据口径规则在动态 System 指导中。工具 Schema 保留所有官方参数类型、默认、枚举和必要解释，不为省成本删掉契约；通过减少无关文档注入以及按需注册控制体积。
- 定稿减少数值/单位与引用分句：原始值 + 文档单位 + 当轮实际 Evidence ID 紧接，解释和量级疑点另列；单源原值任务不能因无关字段为空而无限补查，也不得把缺主体/期间标签的返回误称已经独立核实。不修改 EvidenceCollector、Claim Checker、Guard、计算凭证及评分本身。

### 8.3 三组完整真实模型对比（20 个评分 Run）

| 指标 | A：旧 Jev | B：上轮 Skill 修正版 | C：本轮最终版 |
|---|---:|---:|---:|
| 完结 | 20/20 | 20/20 | 20/20 |
| 严格答案 | 19/20 | 16/20 | 19/20 |
| 原始数据取证 | 39/39 | 39/39 | 39/39 |
| 目标接口注册 | 39/39 | 39/39 | 39/39 |
| 有效同句引用 | 38/39 | 34/39 | 38/39 |
| 注册工具总数 | 93 | 48 | 95 |
| 重复注册 | 0 | 0 | 0 |
| 实际官方搜索 | 94 | 49 | 98 |
| 重复实际官方搜索 | 9 | 0 | 0 |
| 主模型调用轮次 | 81 | 136 | 116 |
| Discovery 调用 | 15 | 27 | 33 |
| Reference 调用（实际 tool_start） | 0 | 41 | 13 |
| Skill Viewer 调用 | 1 | 36 | 15 |
| 独立/其他本地数据调用 | 73 | 60 | 86 |
| 兼容/其他 MCP 调用 | 10 | 19 | 10 |
| 相关 Skill 激活召回 | N/A | 34/34 | 15/34 |
| 真实主模型输入 Token 均值 | 26,500.85 | 85,114.55 | 44,434.20 |
| 真实主模型输出 Token 均值 | 1,835.35 | 2,696.95 | 2,241.10 |
| 真实 Jev Token 均值 | 15,342.15 | 0.00 | 0.00 |
| 总 Token 均值 | 43,678.35 | 87,811.50 | 46,675.30 |
| P50（秒） | 16.530 | 21.812 | 18.890 |
| P95（秒） | 45.297 | 54.828 | 61.796 |
| 包含 5 个先行 Run 的总 Token | 1,034,554 | 2,464,444 | 1,146,981 |

**验收结论：** 严格 19/20、原始取证 39/39、目标接口实际注册/暴露 39/39、引用 38/39，达到 A 的水平；
总 Token 均值相对 B 下降 **46.85%**（目标 ≥30%，达标），相比 A 仍高 **6.86%**；
模型轮次少 20（-14.71%），不是完全回落到 A 的 81 轮；重复官方搜索与注册均 0。
P50 较 B 下降 13.40%，P95 **61.796s** 高于 A 的 **45.297s**（+36.42%），也高于 B 12.71%；此明确门槛未通过。
需要注意 C 直接按明确缺口发现，实际 Skill 激活召回 15/34（B 为 34/34），不是九域都仍被阅读；
相关 Skill 的激活精确率 15/15，但 Reference/Skill 依赖度下降是降成本的一个伴随行为变化。
C 注册工具数 95（B 48）、官方搜索 98（B 49）、发现调用 33（B 27），不能宣称这些都改善；
多候选探索和不必要补查是进一步成本来源。C 相同工具+参数哈希重复 7 次，B 1 次，重复官方目录搜索并不等同于重复业务取数。

C1 首次优化完整结果也保留：严格 16/20、原始取证 38/39、引用 35/39、注册/暴露 39/39、
总 Token 59,649.20（较 B -32.07%）、138 轮、P95 92.312s。四个失败（K06/K11/K19/K20）暴露单日日期扩大、量级异常的反复交叉核验、引用分离。没有挑选通过题重组成 C。针对通用语义与确切市场匹配纠正后，以最终同一提交完整重跑 20 题。

| 题目 | A 轮次 | B 轮次 | B−A | C 轮次 | C data / 目标 | C 引用 | C 严格 | C Token | C 秒 |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| K01 | 11 | 10 | -1 | 7 | 1/1 | 1/1 | 通过 | 42,957 | 31.00 |
| K02 | 2 | 15 | +13 | 3 | 1/1 | 1/1 | 通过 | 16,866 | 15.12 |
| K03 | 2 | 4 | +2 | 5 | 1/1 | 1/1 | 通过 | 29,551 | 20.38 |
| K04 | 4 | 7 | +3 | 3 | 1/1 | 1/1 | 通过 | 16,413 | 15.53 |
| K05 | 2 | 5 | +3 | 3 | 1/1 | 1/1 | 通过 | 16,872 | 13.36 |
| K06 | 11 | 9 | -2 | 12 | 2/2 | 2/2 | 通过 | 139,604 | 74.47 |
| K07 | 4 | 8 | +4 | 9 | 3/3 | 3/3 | 通过 | 80,711 | 56.14 |
| K08 | 2 | 5 | +3 | 3 | 2/2 | 2/2 | 通过 | 17,664 | 13.12 |
| K09 | 3 | 5 | +2 | 12 | 3/3 | 3/3 | 通过 | 114,793 | 61.80 |
| K10 | 4 | 6 | +2 | 8 | 4/4 | 4/4 | 通过 | 70,238 | 49.88 |
| K11 | 4 | 4 | +0 | 3 | 1/1 | 1/1 | 通过 | 17,059 | 11.56 |
| K12 | 2 | 5 | +3 | 3 | 1/1 | 0/1 | 失败 | 16,687 | 13.86 |
| K13 | 5 | 8 | +3 | 6 | 1/1 | 1/1 | 通过 | 38,742 | 23.44 |
| K14 | 2 | 5 | +3 | 4 | 1/1 | 1/1 | 通过 | 24,830 | 17.41 |
| K15 | 4 | 5 | +1 | 3 | 1/1 | 1/1 | 通过 | 17,351 | 11.05 |
| K16 | 3 | 5 | +2 | 9 | 3/3 | 3/3 | 通过 | 79,162 | 37.59 |
| K17 | 4 | 12 | +8 | 7 | 3/3 | 3/3 | 通过 | 58,296 | 46.78 |
| K18 | 3 | 5 | +2 | 3 | 3/3 | 3/3 | 通过 | 20,381 | 15.23 |
| K19 | 5 | 8 | +3 | 10 | 3/3 | 3/3 | 通过 | 95,670 | 61.14 |
| K20 | 4 | 5 | +1 | 3 | 3/3 | 3/3 | 通过 | 19,659 | 13.62 |

### 8.4 分阶段真实观测与 Token 边界

Provider 只给整个模型调用的真实 input/output Usage，不分解 System 消息片段、工具调用参数、结果或 Schema 的 Token。
所以以下项目均明确 `tokens=null, token_usage_status=unavailable`，不将字节/字符或估算 Token 混入真实总量。
用公开 on_model_call Hook 对每次实际 AgentScope 模型请求的内容记录 UTF-8 体积（按所有 116 轮累计，
重复出现的资料重复计数；不是完整 HTTP 网络体积，也不能把各项字节直接当 Token）。首次九组元数据名称/描述平均 **1,852 B**（不包含外围模板和其他业务 Skill）。

| 分段 | C 20 题实际请求累计内容 B | 每评分 Run 平均 B | 独立准确 Token |
|---|---:|---:|---|
| 九组 Skill 元数据 | 214,832 | 10,741.60 | unavailable |
| Skill 正文 | 132,244 | 6,612.20 | unavailable |
| Reference | 52,630 | 2,631.50 | unavailable |
| 发现输入 | 20,515 | 1,025.75 | unavailable |
| 发现输出 | 37,712 | 1,885.60 | unavailable |
| 已注册独立工具 Schema | 242,313 | 12,115.65 | unavailable |
| 实际金融工具结果 | 779,513 | 38,975.65 | unavailable |

实际总平均 46,675.30 Token（input 44,434.20 + output 2,241.10），116/116 真实模型调用 Usage；
Jev 0。最大的已分类内容体积是金融结果，其次动态 Schema 和元数据，Reference 已变成小项。
旧 B 35 次成功全文读取源文件 500,109 B，C 有 13 次 Reference tool_start，12 次可关联完整 Skill 读取审计
（6 成功/6 错误，K16 另一个 call 只见 start，无对应审计/完成事件，不能推断成功），成功结果合计 **11,153 B**、最大 **3,348 B**，
平均每成功读取约 1,859 B；这是原工具阶段内容，不等同于原始 Provider Token。最终 6 次失败说明模型仍可能提前读索引；
同一回复按 Skill→Reference 顺序已通过原生集成测试，错误顺序仍不会绕过激活权限。
没有伪造本轮真实重复资料复用（实测成功复用 0，专项确定性复用测试通过）。

### 8.5 Trace 与失败根因

A/B/C1/C 各 20/20 评分 Run 与含先行 Run 的 25/25 Run 均有持久化真实 Trace。
示例 C K03 `c64aa2a079350c4c4e3fb35fd542e597` (19 spans，ok)：实际 Skill、精准 Reference 候选、发现注册、实际数据调用和模型父子链。
C K06 `a12e9b97954d979b7584ab6da45e5520` (48 spans)，K09 `8871333b045f5d0d6dcc53dbf68cf98b` (44)，
K19 `a88ddf2a2f825e39140a4163ed611d26` (49)：有真实工具错误的 Trace 状态 error，但 Run 完结且严格答案正确。
C K20 `4edb217888ee9689da17957ab1c421a9` (17，ok)，深港通正确原始查询及 3 项引用完整。
候选名、结果字节、reuse 和缓存次数进入原有 Trace 双层白名单；个别合法接口名（如 bid_ask）匹配既有凭据式脱敏规则而不导出候选列表，不放宽敏感信息过滤，其完整候选仍可通过本轮 skill_audit 与对应 Call ID 关联；原始查询/数据不进入外发 Trace。
- C1 K06/K19 因模型将单日期扩大成区间，固定 Fixture 无匹配而重复上游错误。C 中两题首次准确日期、同日 start/end、adjust="" 的原始行情调用成功，后续补查失败不能抹掉已得到原值，两题严格恢复。K11、K20 的引用分句或括注问题也恢复。
- C 唯一未通过是 K12，Trace `dd1581ca949741e13e4700e6476e8a2b`。实际期末、主体 600519、商誉字段与值 114.22 元均符合固定 Fixture、证据 E2-1 存在，模型把引用置于分号后另一事实及解释处，原同句引用断言失败。没有修改 Claim Checker 或评分来勉强算过。
- 长尾 P95 是 K09 61.796s（12 模型轮、114,793 Token），最慢 K06 74.469s（12 轮、139,604 Token）；K19 61.140s（10 轮、95,670 Token）。虽然单日期目标原值已取到，模型对合成 Fixture 异常量级/空的非目标字段仍发起多个扩区间、跨供应商和兼容工具补查。K06 前两次原值都成功，后续还有多次上游错误；不将这种模型计划/复查问题误报为目录召回失败。明确用户只问指定来源原值时的停止策略是后续优化重点，但不应阻止真实研究中的必要交叉核验。未在本轮增加硬性调用限制或新选择器。

### 8.6 文件和边界

- 新增 `services/agent-service/agent_service/tools/akshare/reference_search.py`。
- 修改同目录 `skill_reference.py`、`coverage.py`、`toolkit.py`；`tools/loader.py`；`agents/context.py`、`agents/otel_tracing.py`。
- 九个 `tools/skill/akshare-stock-{quote,financial,holder,issuance,valuation,flow,board,research,other}/SKILL.md`；完整 392 条 interface-index、data-guide 与实际 Catalog 保持原样。
- `agent_eval/dynamic_tools/skill_eval.py` **只额外记录阶段 payload**，原评价器、JSONL、Gold、Rubric、数据 Fixture 完全不变；`tests/test_akshare_skill_discovery.py` 增加本地检索分页/跨组/安全/Run 隔离/真实 AgentScope 同轮读取/去重/适用性及统计测试。
- `tools/trace-viewer/backend/app/parser.py` 和对应 receiver 测试，保留白名单安全规则；更新架构/服务契约/系统提示词/评估 README、开发报告以及新的白名单真实评估 JSON。没有 Agent Loop、金融数据中台、EvidenceCollector、Claim Checker、Guard、生产配置/DB 改动。
- 基线和原先真实评估文件全部保留；`59ab0fb` 一次隔离 Trace Viewer 非默认端口未配置白名单导致 403，原失败日志保留，健康端口完整重跑；`c3349ed` 的专项 43 pass / 1 fail（通用章节“沪深港通”误匹配“深港通”）修复于最终候选后再完整验收，不删测试。

### 8.7 专项、全量回归与状态

| 验收 | 最终实际结果 |
|---|---|
| 原生 Skill + 动态工具 + Trace 接收专项 | **44 passed**, 1 既有 Starlette warning（19.77s） |
| Windows + 隔离 PostgreSQL 16，Agent/API/Eval/Trace 全部收集范围 | **1275 passed**, 1 既有 warning（84.53s），REQ007_TEST_POSTGRES=1 |
| 金融数据中台原全量 | **859 passed**（7.33s） |
| 九组索引生成检查 | 9 组、392/392（81/49/36/43/20/64/46/38/15），0 差异 |
| 真实模型最终同组固定数据 | 20/20 完结，19/20 严格，39/39 原始取证，38/39 引用 |
| 真实 Trace | 评分 Run 20/20，含先行 Run 25/25 有持久化 Trace |

全量第一次隔离配置误用 APP_ENV=development，该值不在项目支持的 dev/local/test 集合，必要配置检查正确拒绝，导致 34 个测试收集错误；保留该结果，并用新的独立数据库，明确 APP_ENV=dev 重跑，同一候选业务代码未改，1275 全过。中台未改代码，原 859 项完整通过。隔离 PostgreSQL 测试实例已正常停止。原本地 main 提交及 23 项既有未提交修改保持原样；未部署或重启用户业务服务。

**发布决策：保持 Draft，主要准确性/Token 门槛通过，P95 未通过。** 不建议宣称性能全面达标：直达发现降低成本但更少启用 Skill、探索注册/实际数据调用增多。建议评审时明确是否接受这项取舍并继续定位长尾，不能把平均 Token 降低解释为所有问题都更快。未合并、未部署。

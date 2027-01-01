# REQ-AGENT-040：金融数据中台业务接口改造与验收

## 基线和边界

2026-12-31（北京时间）查询远程：main a4ebb8d，PR59 head 430e5ff，仍 Draft。以 PR59 建立的9个Skill及唯一 run_financial_skill 为基线。在独立分支实现中台后迁移调用端，未修改 PR59、用户本地 main、运行服务、真实数据库或缓存。本变更应在 PR59 之后合并；中台和 Agent 是同一版本升级边界，旧的公开透传接口不再提供兼容桥。

## 实际业务接口

真实 MCP 发现 30 个端点（26 个结构化业务查询、统一 search_documents、download_document/grep_document/read_document）。共46个严格类型的业务视图，其中原28个业务脚本全部迁移，另18个视图补齐各业务领域。A/H/US 行情和财务三表按相同业务对象合并，最新/历史估值及不同市场/指数/行业口径用清晰视图，龙虎榜与大宗等保持不同业务类型；不把不同指标、年度/季度、股东口径当成同种数据。原始字段映射、底层代码规则和筛选逻辑移入中台。正式报表查询若来源无法证明合并/母公司口径明确拒绝，港美股长表按明确原始项目匹配。三张表通过同一个端点的 statement 区分，批次仍经 run_financial_skill 避免混合证据。

**80/392 个原始接口有实际部署的业务视图映射；312 个明确留在内部适配目录，仍各自独立测试。** 不宣称已经通过30个入口安全覆盖全部392种供应商功能；不能确认相同语义的接口不强行合并或提供万能透传。明细见 [业务映射台账](../services/investment-data-platform/docs/business-interface-inventory.json) 与 [API契约](../services/investment-data-platform/docs/api-reference.md)。全部390余接口及缓存策略保留，无新数据库。

~~~text
AgentScope Skill -> run_financial_skill -> 固定业务契约
  -> private native MCP business endpoint（实际26种）
  -> validated view -> private provider adapter -> full SQLite cached snapshot
  -> 主体 / 日期 / 字段过滤、排序、业务分页
  -> result + exact source parts + source reads
  -> MCPGovernance -> per-source original Evidence -> actual Run EIDs -> model
~~~

原中台 search_interfaces/describe_interface/get_data、search_research_reports/search_disclosures 公共入口移除；内部 read_adapter_page 仅用于原始契约诊断，并非 MCP 工具。原9个Agent侧业务模块和公共转换模块迁入中台，原9个空包入口删除，共19个原路径消失。客户端只有生成的业务契约与固定分发，无供应商参数构造、原始表分页扫描或动态工具注册。历史 Eval 记录、旧基线代码和单独配置的 AKTools（中台未启用时）不作为新中台执行路径，不破坏旧历史评测证据。

## 来源、缓存和安全

- 源缓存仍是原 DataService + SQLite TTL（含固定目录、合法有效原始参数及契约），先取得完整源快照再确定筛选范围、原字段、顺序及投影。原始接口名、实际参数、获取时刻、完整源快照 SHA、原始行下标、源总行数与片段 SHA 单独保留。
- business_query_v1 的 result/parts/reads 明确隔离业务结果、原始证据和源执行审计。Agent 验证回显业务请求与 view、片段摘要、成功读取对应关系和原行精确值；未知 source_ref/伪造 Evidence ID/篡改行不允许通过。不同来源独立登记，真实引用号在本 Run 分配。精确引用原始单元格；派生分位保留实际样本但不伪造 Calculation Receipt。该架构不改 EvidenceCollector、Claim Checker、Answer Guard、Receipt、AgentScope Loop、事务、SSE 或历史 Schema。
- 同一 Run 完全等价业务请求在 Agent 层复用首次可信证据；不同字段/日期的精确业务投影共享中台原始查询缓存，分别保留准确 Evidence，原始源身份一致不冒充独立来源。原 TTL 仍有效；不同业务投影若跨 TTL 可能读取新快照，明确刷新作废同业务族的旧 Run 投影。失败、空、partial 不伪装成可复用成功。完整样本在持久化证据中保留，普通查询只保存实际返回的原始片段，不依赖缓存寿命。
- 文档搜索先验主体、发布日期和适用业务参数，校验可信 URL，按日期降序去重再分页；仅注册已选 reference_id。原 DNS、下载、存储、文件定位机制及客户端真实引用完全不变。业务请求及来源读取次数、结果体积、超时、并发有明确上限。
- 最终联网发现 stock_research_report_em 的六个预测列按锁定源码中的 upstream currentYear 动态产生连续三年 EPS/PE 配对，旧文档样例列写死2024–2026；只修该条字段契约（固定公共列与完整、连续三年每年两类列均必需）。既有变体严格校验、原始文档示例、391条其他接口契约、历史联网失败报告不改。

## 实际真实 Trace 的同源确定性回放

使用 3fc6890b6573934b7c96eebb834eb113 已保存的7个原始来源片段（26/24/26期财务、1113行估值及12行月行情），重建此前14项同等业务调用。隔离真实 AgentScope 及固定原始源数据，不重新运行线上 LLM；记录实际读取与原始快照复用，保留原两个失败路径。

| 指标 | PR59/旧路径 | 新中台 |
|---|---:|---:|
| 实际业务脚本 | 14 | 14 |
| 成功/失败 | 12/2 | 12/2 |
| 中台 MCP 请求 | 9（旧缓存修复后；修复前20） | 14（独立业务投影） |
| 纯源读取尝试 | 不等同于旧MCP分页请求 | 7（含首次失败和重试） |
| 同底层源缓存命中 | 不跨路径类比 | 7 |
| 原始来源证据片段数 | 7 | 12（不同期/字段的准确片段） |
| 原始证据 JSON 字节 | 1,330,260 | 73,698（−94.46%） |
| PE/PB 分位 | 29.35% / 68.91% | 29.35% / 68.91% |

新中台业务调用次数不一定更少；体积显著减小是因为源查询缓存与业务投影分离。新片段证据不拼成虚假的独立来源。该回放不宣称线上 LLM Token 减少或上游网络次数下降。原真实研报列表未在原生产缓存中恢复，另以固定61条列表测试过滤、排序、重复与分页，再用实际联网数据独立验证。

## 真实联网证据

最终锁定 AKShare 1.21.1/ab8af0169，独立中台原生 HTTP MCP 实测30工具。铖昌科技001270：研报返回原始23条，2026-07-01到2026-12-31符合范围1条（2026-08-27）；请求limit=5完整返回1条，改变limit=3再次返回1条。修前字段告警 RETURN_FIELDS_CONTRACT_MISMATCH；修后无告警，首次1,109ms、再次31ms且 cache_hit=true。单次计时不是性能基准。财报按2026-09-30及所需指标返回1行、1份实际来源包，约1,328ms，真实公司页面路由校验通过；不是用固定模型数据代替实网。

## 两轮真实模型固定Gold回归（原20题含39事实、原5个真实先行轮、另5个估值/无金融）

真实配置 DeepSeek，不 mock LLM 或 Agent Loop，固定原始数据，不改 Gold/严格标准。新业务工具将来源元数据单独持久化，Eval 依实际来源参数和原始行检查原 Gold，再查同句引用，不以业务工具名替代实际数据来源，也不使用LLM Judge。两轮完整结果及失败答案、目标来源映射、每题真实Token/耗时见 [评估记录](financial-business-api-eval.json)。

| 指标 | PR59已存基线 | 0a7951e完整 | 0963fd5完整 |
|---|---:|---:|---:|
| 严格答案通过 | 20/20 | 19/20 | 19/20 |
| 原始取证/正确原值 | 39/39 | 39/39 | 39/39 |
| 正确同句引用 | 39/39 | 38/39 | 38/39 |
| 平均总Token（真实Usage）| 23,140.15 | 25,623.60 | 25,319.25 |
| LLM轮次 | 79 | 80 | 78 |
| P50 秒 | 13.70 | 14.43 | 14.66 |
| P95 秒 | 30.64 | 26.00 | 32.27 |
| 模型工具schema上限 | 11 | 10 | 10 |
| 额外5个估值/无金融 | 原报告4/5（后有诊断复算） | 5/5 | 5/5 |

两轮失败均非取数错误：第一轮K19在表格引用独立列且数值/引用被标点分开；第二轮K11正确数值和EID之间插入额外说明句，未达到原严格同句判分。补充Skill对表格同单元格引用的提示，保留两个完整失败结果。最终35c8022复验K19、K11均严格通过（4/4事实），不替换任何完整轮次的19/20。最终35c8022相较完整0963fd5仅修报告滚动年份契约及文档（不涉及原20/5题的数据端点），保留完整模型评测版本和专项版本。

此轮固定题 Token **没有下降**，第二轮比PR59基线约高9.4%，尾耗时亦未证明稳定提升；新增业务视图提示长度及模型对固定样本的额外查验可能贡献开销，未做独立归因实验。真实Trace的原始证据体积下降不能当作模型Token或运营成本下降。对实际未验证数据、字段或来源拒绝过度结论。

## 回归及交付

- 中台初始865项通过；初次全量过程中发现测试导入 standalone app 与 Trace Viewer app 冲突，改用本地test-only命名空间并使用平台相对导入，完整回归通过后保留失败日志。
- 0963fd5：Windows + 独立 PostgreSQL16 1263 passed；中台870 passed。
- 最终代码 35c8022：Windows+隔离PostgreSQL16 **1263 passed, 1 warning**（102.07s）；金融中台 **871 passed**（10.04s）；生成业务台账与9 Skill/46 view检查退出0。392项原始签名/通用契约及392项接口类型/字段测试均保留，未改历史联网报告分数。
- 新增专项：真实MCP30个端点、禁止旧入口/任意透传、完整快照过滤后分页、原始行匹配与篡改拒绝、错股/错期/跨市场、财报期末上界、不同口径拒绝、US ticker解析、估值派生样本、研报去重/排序/滚动年份/缓存、文件真实引用、Run复用/刷新/失败和空重试、旧引用/历史SSE/多Worker兼容。
- 后续明确保留：尚未通过业务契约映射的312个底层适配器、未知口径与原子 Facts/Receipt 缺口、真实模型引用位置偶发问题。没有扩大到原子事实提取或自动改答案；没有全市场源在线覆盖保证。

## 文件清单（相对PR59）

M	agent_eval/dynamic_tools/script_eval.py
M	docs/agent-tool-registry.md
M	docs/financial-skill-scripts.md
M	docs/service-contracts.md
A	requirements/active/REQ-AGENT-040.md
M	scripts/build_financial_skill_docs.py
A	services/agent-service/agent_service/tools/financial_scripts/business_contracts.json
A	services/agent-service/agent_service/tools/financial_scripts/contracts.py
M	services/agent-service/agent_service/tools/financial_scripts/runtime.py
M	services/agent-service/agent_service/tools/loader.py
M	services/agent-service/agent_service/tools/mcp/middleware.py
M	services/agent-service/agent_service/tools/registry.yaml
M	services/agent-service/agent_service/tools/skill/research-document-workflow/SKILL.md
M	services/agent-service/agent_service/tools/skill/stock-board/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-board/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-financial/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-financial/scripts/__init__.py
D	services/agent-service/agent_service/tools/skill/stock-financial/scripts/financial.py
M	services/agent-service/agent_service/tools/skill/stock-flow/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-flow/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-holder/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-holder/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-issuance/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-issuance/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-other/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-other/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-quote/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-quote/scripts/__init__.py
D	services/agent-service/agent_service/tools/skill/stock-quote/scripts/quote.py
M	services/agent-service/agent_service/tools/skill/stock-research/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-research/scripts/__init__.py
M	services/agent-service/agent_service/tools/skill/stock-valuation/SKILL.md
D	services/agent-service/agent_service/tools/skill/stock-valuation/scripts/__init__.py
M	services/investment-data-platform/README.md
A	services/investment-data-platform/app/business/__init__.py
R083	services/agent-service/agent_service/tools/skill/stock-board/scripts/board.py	services/investment-data-platform/app/business/board.py
R054	services/agent-service/agent_service/tools/financial_scripts/common.py	services/investment-data-platform/app/business/common.py
A	services/investment-data-platform/app/business/contracts.py
A	services/investment-data-platform/app/business/documents.py
A	services/investment-data-platform/app/business/extra.py
A	services/investment-data-platform/app/business/financial.py
R091	services/agent-service/agent_service/tools/skill/stock-flow/scripts/flow.py	services/investment-data-platform/app/business/flow.py
R084	services/agent-service/agent_service/tools/skill/stock-holder/scripts/holder.py	services/investment-data-platform/app/business/holder.py
R085	services/agent-service/agent_service/tools/skill/stock-issuance/scripts/issuance.py	services/investment-data-platform/app/business/issuance.py
R081	services/agent-service/agent_service/tools/skill/stock-other/scripts/other.py	services/investment-data-platform/app/business/other.py
A	services/investment-data-platform/app/business/query.py
A	services/investment-data-platform/app/business/quote.py
R087	services/agent-service/agent_service/tools/skill/stock-research/scripts/research.py	services/investment-data-platform/app/business/research.py
R093	services/agent-service/agent_service/tools/skill/stock-valuation/scripts/valuation.py	services/investment-data-platform/app/business/valuation.py
M	services/investment-data-platform/app/data.py
M	services/investment-data-platform/app/data_contract.py
M	services/investment-data-platform/app/documents.py
M	services/investment-data-platform/app/providers/catalog.json
M	services/investment-data-platform/app/server.py
M	services/investment-data-platform/docs/akshare-stock-api-inventory.md
M	services/investment-data-platform/docs/api-reference.md
M	services/investment-data-platform/docs/architecture.md
A	services/investment-data-platform/docs/business-interface-inventory.json
M	services/investment-data-platform/pyproject.toml
A	services/investment-data-platform/scripts/build_business_manifest.py
M	services/investment-data-platform/scripts/build_inventory.py
M	services/investment-data-platform/scripts/document_live_smoke.py
M	services/investment-data-platform/scripts/run_live_inventory.py
A	services/investment-data-platform/tests/test_business_query.py
M	services/investment-data-platform/tests/test_catalog_coverage.py
M	services/investment-data-platform/tests/test_data.py
M	services/investment-data-platform/tests/test_data_contract.py
M	services/investment-data-platform/tests/test_mcp.py
M	services/investment-data-platform/tests/test_source_links.py
M	tests/test_dynamic_akshare_runtime.py
M	tests/test_financial_skill_runtime.py
M	tests/test_investment_data_citation_chain.py
M	tests/test_investment_data_mcp.py

新增本报告和 financial-business-api-eval.json（每题可审计摘要及原始私有日志 SHA256）。不合并、不部署，PR59 未修改。

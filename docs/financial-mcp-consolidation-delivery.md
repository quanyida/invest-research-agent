# REQ-AGENT-041 金融业务接口全目录归并及原生 MCP 比较

基线 main b349497（PR60）；候选 12d1b8a。未合并、未修改用户 main、未重启正在运行的服务。

## 结论

- 已落实 **392 个锁定 AKShare 适配器 → 31 个结构化 MCP 家族 + 4 个文档工具 = 35 个接口**。80 条既有映射不删除，剩余312条新增固定业务绑定；原46个业务视图增为93个（新增47）。目录没有 internal_only 项。不能将绑定覆盖等同于392个上游均已联网成功。
- 不是把原接口名和参数塞进一个通用工具：公开参数为业务 view/kind/source/market、真实证券/板块/报告期/交易日/窗口和字段；内部显式绑定、归一、来源严格校验。一个数据集的实际源字段和行下标独立保留，不静默混合不同来源/日期/口径。所有字段仍经过固定版本原有数据契约。
- registry.yaml 不再维护35个重复接口名。统一部署业务契约生成 MCPClient 的显式白名单；未知工具不暴露。保留现有9个金融Skill/单一执行工具作为默认，新增原生MCP模式开关 INVESTMENT_DATA_NATIVE_MCP_ENABLED=true。直接模式只提供35个中台MCPTool及其它原有业务工具，不激活9个金融Skill且无 run_financial_skill。

## 接口家族和来源覆盖（来源可在多个家族复用，数量不可相加）

| 业务接口 | View 数 | 原始适配器数 |
|---|---:|---:|
| get_board_members | 2 | 5 |
| get_boards | 4 | 11 |
| get_business_segments | 1 | 1 |
| get_capital_flow | 4 | 15 |
| get_company_profile | 3 | 11 |
| get_connect_holdings | 2 | 4 |
| get_corporate_events | 5 | 14 |
| get_earnings_updates | 3 | 6 |
| get_esg_ratings | 2 | 4 |
| get_exchange_rates | 2 | 4 |
| get_financial_indicators | 4 | 13 |
| get_financial_statements | 3 | 22 |
| get_issuance | 2 | 22 |
| get_listing_status | 1 | 9 |
| get_margin_financing | 3 | 12 |
| get_market_attention | 2 | 21 |
| get_market_calendar | 1 | 5 |
| get_market_signals | 3 | 19 |
| get_market_statistics | 2 | 10 |
| get_order_book | 1 | 1 |
| get_ownership_events | 5 | 30 |
| get_peer_comparison | 1 | 7 |
| get_quotes | 9 | 50 |
| get_research_activity | 5 | 7 |
| get_research_forecasts | 2 | 7 |
| get_shareholders | 5 | 22 |
| get_trade_events | 4 | 25 |
| get_trade_ticks | 1 | 1 |
| get_valuation | 7 | 17 |
| search_documents | 文档检索 | 3 |
| search_news | 2 | 8 |
| search_securities | 2 | 6 |
| download_document / grep_document / read_document | 文档操作 | 复用文档检索来源 |

新增5家族：get_market_attention（关注）、get_market_calendar（日历）、get_issuance（发行生命周期）、get_listing_status（上市状态）、get_peer_comparison（同行比较）。其它能力归并进既有家族。逐条绑定见中台 app/business/consolidated_routes.txt、生成台账 docs/business-interface-inventory.json。

## 验证

### 确定性测试

- Windows + 独立 PostgreSQL16 Agent、API、Eval、Trace：**1264 passed（1条既有warning）**；中台 **1499 passed**；manifest 与 Skill 生成一致性检查通过。
- 新增628专项：312项实际已安装 AKShare callable 的参数/签名验证、312项实际业务路由与原始证据投影、4项全目录/非法分支/主体/交易所边界。原392接口独立测试不删；不把固定投影测试误称为真实联网返回契约。原生工具真实发现35个；同Run同参只访问一次并复用原Evidence ID，每次调用留审计；分页快照变化拒绝继续。
- 原先动态官方搜索未纳入的6项在业务映射下均可绑定真实 callable；其中大宗交易2项联网成功，雪球4项实际请求失败，保留失败结果。

### 实际联网抽样（独立缓存、低频串行）

12条：7条成功，5条未成功。

| 原始数据源 | 状态 | 返回源行数 | 毫秒 |
|---|---|---:|---:|
| stock_individual_info_em | failed UPSTREAM_FAILURE | 0 | 3203 |
| stock_hot_rank_em | ok  | 100 | 1187 |
| stock_dzjy_mrmx | ok  | 119 | 1203 |
| stock_dzjy_mrtj | ok  | 65 | 875 |
| stock_individual_basic_info_xq | failed UPSTREAM_FAILURE | 0 | 1610 |
| stock_individual_basic_info_us_xq | failed UPSTREAM_FAILURE | 0 | 1531 |
| stock_individual_basic_info_hk_xq | failed UPSTREAM_FAILURE | 0 | 1329 |
| stock_individual_spot_xq | failed UPSTREAM_FAILURE | 0 | 1343 |
| stock_zh_a_hist_sina | ok  | 1 | 1781 |
| stock_sgt_reference_exchange_rate_sse | ok  | 2000 | 1797 |
| stock_index_pe_lg | ok  | 264 | 2031 |
| stock_news_global_em | ok  | 200 | 1203 |

失败不隐藏，不绕过访问限制。没有验证全部392个上游实时可用。

### 真实配置模型：原20题不可变Gold

| 指标 | PR60 第二轮历史基线 | 35接口直接MCP |
|---|---:|---:|
| 严格答案 | 19/20 | 20/20 |
| 原值 / 同句引用 | 39/39 / 38/39 | 39/39 / 39/39 |
| LLM 轮次 | 78 | 69 |
| 平均总Token | 25,319 | 108,869 |
| P50 / P95（秒） | 14.664 / 32.266 | 13.296 / 34.953 |

口径：原20题各题主Run，历史基线来自PR60真实模型报告（不是当日重新跑的Skill臂）。实际原生工具第一轮40个schema（35金融接口+5其他）序列化78,583字符（首次尝试96,180），第一轮输入约3万Token。平均总Token约4.30倍不是实际费用倍数，未计缓存计费差异。原20题直接运行开始时工作树尚未提交，runner记录了基线SHA；实际使用的是候选直接实现，后续针对新增数据集主体/交易所的边界修补不改变原Gold路由。两次小样本失败仍保存，第一次1/3（含RateLimitError），压缩后2/3（K11多填filter_symbol）；增加选中视图本地校验/可操作错误后完整20/20。

### 新6项业务固定样本，两个模式同题配对

| 指标 | 原生MCP | Skill + Scripts |
|---|---:|---:|
| 答案严格/原值/引用 | 6/6 / 6/6 / 6/6 | 6/6 / 6/6 / 6/6 |
| LLM轮次 | 13 | 22 |
| 平均总Token | 66,584 | 26,001 |
| P50 / P95（秒） | 6.562 / 9.843 | 10.351 / 12.610 |
| 首轮工具schema字符数 | 78,583 | 6,093 |

6题分别是市场热度、大宗交易、技术选股、参考汇率、指数PE、IPO审核，固定合成数据（不是实时市场数值），真实配置的LLM及实际AgentScope Loop。配对结果为最终提交12d1b8a。原生启动更直接，省9轮LLM，P50约6.56秒 vs 10.35秒；平均Token约2.56倍。

## 取舍和已知边界

- **技术上可以下线金融Skill+Scripts**：原生MCP在旧20题+新增6题均通过，26/26。然而35家族并非35个短schema；93视图和多数据集条件使直接上下文仍大。保持开关false默认，用户确认接受更大token预算后可切换true，待评审后再删除旧金融Script路径，暂不贸然移除。不是新增一套搜索/Jev。
- 所有运行仍经过原生MCP治理和 business_query_v1 原始片段校验。无数据库新增，无上下文/Memory/Claim/Receipt/Guard规则变更，原历史来源及PDF/文件边界不变。原生模式缓存复用显式审计，不重新分配证据；保留TTL，不跨Run复用。
- 真实上游抽样仅7/12；所有392的实时可用性、长历史完整性、跨供应商语义等价需要逐场景验证。可选token/cookie不提供给模型；保守限制上游分页和明显不兼容口径。新归并路由保留来源原始字段而非强行统一数值。此前公告详情页/PDF URL、原子fact与计算凭证衔接，以及旧Skill大结果截断游标问题不属于本次归并，不宣称已修复。
- 同步部署Agent及平台契约；35个工具白名单由生成契约扩展。既有本地服务仍为合并main b349497，不部署。

## 文件清单

- M .env.example
- A agent_eval/cases/dynamic_akshare/consolidated_business_v1.jsonl
- M agent_eval/dynamic_tools/script_eval.py
- M docs/service-contracts.md
- A requirements/active/REQ-AGENT-041.md
- M services/agent-service/agent_service/agents/context.py
- M services/agent-service/agent_service/agents/evidence_collector.py
- M services/agent-service/agent_service/tools/financial_scripts/business_contracts.json
- M services/agent-service/agent_service/tools/loader.py
- M services/agent-service/agent_service/tools/mcp/middleware.py
- M services/agent-service/agent_service/tools/registry.yaml
- M services/agent-service/agent_service/tools/skill/stock-board/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-financial/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-flow/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-holder/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-issuance/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-other/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-quote/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-research/SKILL.md
- M services/agent-service/agent_service/tools/skill/stock-valuation/SKILL.md
- M services/investment-data-platform/app/business/common.py
- A services/investment-data-platform/app/business/consolidated.py
- A services/investment-data-platform/app/business/consolidated_routes.txt
- M services/investment-data-platform/app/business/contracts.py
- M services/investment-data-platform/app/business/financial.py
- M services/investment-data-platform/app/business/quote.py
- M services/investment-data-platform/app/business/valuation.py
- M services/investment-data-platform/app/server.py
- M services/investment-data-platform/docs/api-reference.md
- M services/investment-data-platform/docs/business-interface-inventory.json
- M services/investment-data-platform/tests/test_business_query.py
- A services/investment-data-platform/tests/test_consolidated_routes.py
- M services/investment-data-platform/tests/test_mcp.py
- M tests/test_financial_skill_runtime.py
- M tests/test_investment_data_mcp.py
- A docs/financial-mcp-consolidation-delivery.md
- A docs/financial-mcp-consolidation-eval.json

逐题结果、审计与原始日志SHA256：[验证记录](financial-mcp-consolidation-eval.json)。

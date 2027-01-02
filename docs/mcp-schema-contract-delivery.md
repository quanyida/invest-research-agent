# MCP 参数契约精确化：41 工具 / 93 View / 392 AKShare 上游验收

日期：2027-01-02；基线 main 9e5eb6f（PR #62 已合并）；AKShare 固定提交 ab8af016925ab9aa0b02f366ac706e775cfa61b2，安装版本 1.21.1；MCP 2.3.0 / AgentScope 2.0.12。

## 1. 根因和修复范围

真实 Trace f7720b26752409ed7189093b88b85269 的四次 INVALID_ARGUMENTS 对应：财报漏 view、互动易 view 携带无效 kind/fields、上证 e 互动携带日期、市场快讯携带关键词/日期。第五次为上游查询失败，不应通过放宽 Schema 解决。

旧 contracts.native_request_type 将同一家族的不同 View 属性合并，实际分支约束留在 Pydantic after validator 和 provider planner。旧的 schema 对后两项可接受而执行端拒绝，前两项模型已经违反 Schema。因此本次不是声称 Tool Calling 可以保证零参数错误，而是使公开契约能够提前拒绝已知不合法组合。

| 项目 | 新契约 |
|---|---|
| 37 个结构化工具 | 保留 request、offset、limit、refresh；按独立 View 的 oneOf 精确表达，保留每个字段原类型、枚举、必填、默认、长度、uniqueItems、额外字段限制 |
| 供应商变体 | 使用原有 consolidated_routes 的实际分支 schema，外层字段定义只写一次，内层 oneOf 保留精确 kind/source/market 和参数适用性 |
| 跨参数语义 | 行情频率/复权/市场/来源（从实际无 I/O planner 产生有限组合）、成交日期、财报期/来源/市场、个股估值来源/指标、板块日期/频率、交易所日期和沪深港通方向/市场等作为条件 schema |
| 4 个文档工具 | 真实 ref_/doc_ 格式，非空关键词，文档类型和查询过滤组合；兼容原有平铺调用形态，描述连续位置范围 |
| 传输校验 | MCPServer 2.3.0 原生 typed request；公开 list_tools/call_tool 最小扩展使完整 Schema 与实际入口一致，拒绝外层额外字段、非法分页、错误文档查询；错误提示只列可信字段和适用组合 |
| 运行时二次校验 | 保留 Pydantic、原业务参数校验、日期/证券主体、数据依赖校验；例如日历日期真实性、开始结束先后、文档位置和实际数据长度无法全部由静态 JSON Schema 表达 |

不改 41 工具名、93 View、392 catalog、采集/缓存/证据与计算逻辑、Agent Loop、数据库及结果契约，不增加工具。

## 2. 回溯上游后的实际纠偏

- get_market_valuation/market：旧市场枚举为中文、内部映射键为 SH/SZ/CHINEXT/STAR，所有旧中文选择会 KeyError；按官方固定版 stock_market_pe_lg / stock_market_pb_lg 的实际 symbol_map 映射，科创板在这两个源的拼写是“科创版”，不是“科创板”。保留旧中文合法输入，新推荐市场枚举。源码 akshare/stock/valuation/stock_a_pe_and_pb.py:322、473。
- get_financial_indicators/indicators：stock_financial_analysis_indicator_em 仅声明“按报告期”和“按单季度”，实现对任何非“按报告期”参数实际进入单季度分支。因此旧“按年度”传值可能产生错误口径。annual 改用“按报告期”并仅保留实际 REPORT_DATE 为年末的行；原始单元格保留。源码 akshare/stock/issue/stock_finance_sina.py:181。
- get_financial_statements、get_earnings_updates、get_shareholders、get_market_calendar 等明确报告期末要求的 View/上游参数：将日历字符串与季度末字符串区别，服务端仍核实日期；股东户数源只支持最新/指定季度末，本产品仍只提供指定季度末分支。consolidated report/year_quarter/report_label 同步使用精确格式。
- search_documents：stock_research_report_em 只支持证券代码；CNInfo stock_zh_a_disclosure_report_cninfo、stock_zh_a_disclosure_relation_cninfo 虽枚举港股，但固定版源码仅在沪深京/基金初始化 stock_id_map，非空港股代码随后执行 stock_id_map[symbol] 会失败。明确只暴露 A 股发行人查询，不冒充港股支持、不用无证券的全市场大抓取代替。源码 akshare/stock/finance/stock_disclosure_cninfo.py:128、204。公告 category/keyword、研报 institution、调研 keyword 本地过滤分别声明。
- offset 结构化实际只允许 0…10000，旧通用 Offset 上限 10,000,000；估值 percentile 不支持非零 offset，现公开表达。服务端原有动态范围及字段完整性约束不放宽。

## 3. 逐接口可追溯台账

见 services/investment-data-platform/docs/mcp-schema-upstream-audit.json。
- 41 工具逐项列出业务 View 与底层 AKShare 接口；下载、定位、读取为已登记文档本地操作，不虚构上游函数。
- 392 个真实已安装 callable 与 catalog 参数名、必填、默认值逐一核对；逐一核对固定源文件全文一致性、函数定义行及官方文档的接口定位行；记录源码文件 SHA256、实际 signature、文档参数描述、业务映射和分支参数绑定。
- 312 个 consolidated raw adapter 沿真实业务路由校验、构造请求并绑定实际 AKShare 函数签名；其余 80 个 raw adapter 由 DIRECT 路由测试及 3 个文档来源逐项覆盖。存在接口被多个业务 View 复用，因此样例总数不等于唯一接口数。
- 93 View 全量合法请求通过实际 MCP Streamable HTTP tools/list；每个 consolidated adapter 还检查缺少 view、传入任意上游 name 不能通过 Schema；专项负例包括 Trace 失败参数、跨来源/跨市场/周期/日期/文档类型、错误分页。
- 这是固定版本源文件、接口调用参数、离线契约及真实 HTTP 协议验收，不宣称所有 392 个金融上游在线可用，未执行批量联网取数。

## 4. 实际 AgentScope 模型输入对照（离线）

通过两个版本的真实 ASGI MCP tools/list，对 41 个 MCP Tool 使用实际 AgentScope 2.0.12 MCPTool 与 Toolkit.get_tool_schemas，不构造 Mock schema：

| 项目 | 改造前 | 改造后 |
|---|---:|---:|
| Tool 数量 | 41 | 41 |
| 紧凑 UTF-8 JSON 字节 | 92,097 | 224,231 |
| 财报缺 view 是否通过 | 否 | 否 |
| investor_qa 传非法 kind/fields 是否通过 | 否 | 否 |
| investor_interactions 上证 e 互动传日期是否通过 | 是 | 否 |
| market_headlines 传关键词/日期是否通过 | 是 | 否 |
| 对应4条合法请求是否通过 | 4/4 | 4/4 |

新增精确条件会增加 Schema 体积（约 2.43 倍）；这是真实序列化字节数，不是模型 Token 数量或费用。没有观察到原始 Trace 的后两项继续被公开 Schema 放行。尚未运行外部真实模型及实际 Token 对照：该测试需把完整内部 MCP Schema 发送给已配置模型服务，安全审批未通过，未绕过；不能据此承诺模型不会产生不合规输出或实际参数错误率已下降。

## 5. 测试

- 固定源码审计：41 工具、93 View、392 上游源码/签名/官方文档全部核对成功。
- 初轮专项：784 passed；补充逐分支负例后：786 passed（wire_contracts、consolidated_routes、semantic_queries、MCP）。
- Windows Agent/API/Eval/Trace + 隔离 PostgreSQL：1,314 passed。
- 中台全量：1,676 passed。
- 合计 2,990 passed，生成清单与 Skill 检查均通过。全量执行时实际业务代码已定稿；之后仅补充断言/专项测试及契约与 Skill 说明，最终相关专项 786 项通过。最后一次重复全量启动因安全审批认为可能调用真实外部模型而被拒绝，没有绕过，也没有把未运行的第二次全量算成通过。
- 原生产 PG、服务运行版本、历史报告未修改。未合并、未部署。

复现：
```powershell
# 中台目录，使用安装了固定 AKShare 的 Python
python scripts/audit_mcp_schema.py --upstream-root <ab8af01-源目录>
python scripts/build_business_manifest.py --check
python -m pytest tests -q
# 项目根目录，使用独立 PostgreSQL
python -m pytest -q
python scripts/build_financial_skill_docs.py --check
```

## 6. 主要文件

- app/business/contracts.py、wire_schema.py、common.py、consolidated.py：准确 Schema 生成及报告期边界；
- app/business/extra.py、financial.py、holder.py、valuation.py、documents.py：固定上游口径、参数及限制纠偏；
- app/server.py：公开 Schema 与实际入口校验对齐；
- tests/test_mcp_wire_contracts.py、test_consolidated_routes.py、test_semantic_queries.py：实际工具表/路由、原生签名、错误组合、数据口径和无上游调用测试；
- scripts/audit_mcp_schema.py、docs/mcp-schema-upstream-audit.json：逐接口审计可复现来源；
- 自动生成 business_contracts.json、兼容 Skill 文档、research-document-workflow、api-reference.md、service-contracts.md：同步实际契约。

## 7. 尚存边界

不做任意字段猜测、不自动修复模型参数、不改变所有上游动态响应/字段契约，不承诺源在线可用或模型工具遵从率。任意日期是否合法、日期之间的相对约束、证券身份真实性、字段数据是否存在、来源覆盖范围、文档实际页数等仍需要服务端判断。实际线上模型工具定义解析及 Token 成本须获准后使用同一固定问题和真实模型复测，不能用离线字节估算冒充实际 Usage。

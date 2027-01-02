# MCP 业务查询接口（business_query_v1）

当前为 **41 个 MCP 工具：37 个结构化查询 + 4 个文档操作**。392 个固定 AKShare 接口全部拥有明确业务路由，93 个业务 View。第一轮35接口的记录保留在原交付报告；本轮按业务对象而非数量指标重分职责，并将相同业务的不同来源归入统一参数。底层适配器绑定不代表全部上游实时可用。无公开的任意函数名/params 执行入口。

## 业务分组

|领域|业务查询|
|---|---|
|公司与证券|search_securities、get_company_profile、get_business_segments|
|行情|get_quotes、get_board_quotes、get_order_book、get_trade_ticks、get_market_statistics|
|财务|get_financial_statements、get_financial_indicators、get_earnings_updates|
|估值|get_valuation、get_market_valuation|
|资金与交易|get_capital_flow、get_connect_holdings、get_margin_financing、get_exchange_rates、get_dragon_tiger、get_block_trades|
|股东与股权|get_shareholders、get_ownership_events、get_share_pledges、get_restricted_share_unlocks|
|行业板块|get_boards、get_board_members|
|研究|search_documents、search_news、get_research_forecasts、get_research_activity、get_investor_relations|
|事件及其他|get_corporate_events、get_market_signals、get_esg_ratings|
|补充业务|get_market_attention、get_market_calendar、get_issuance、get_listing_status、get_peer_comparison|
|文件|download_document、grep_document、read_document|

结构化工具的 MCP JSON Schema 由已部署的 93 个精确 View 契约生成：多 View 使用 oneOf，每个 View 保留独立的字段、类型、必填、默认、枚举、范围及 additionalProperties=false；多来源 View 继续按 kind/source/market 分支校验，语义规划器的有限参数组合以 anyOf/oneOf 条件公开。MCP list_tools 与 call_tool 使用同一公开 Schema，服务端仍校验实际日期、主体、市场及源适用性。每项请求为 request + offset(默认0，最多10000) + limit(默认24，最多100) + refresh(默认false)。不允许 name/params 原始接口透传。Agent 原生 MCP 直接注册，不增加工具。历史兼容业务清单仍由 contracts.py 生成；旧 Skill Script 入口不是当前生效链路。

例如财务查询 request={"view":"company_history","symbol":"001270.SZ","statement":"income","start_date":"20250930","end_date":"20260930","fields":["total_operating_revenue","net_profit_parent"]}。支持已明确映射的英文业务字段及原始字段；未知字段不猜测。报告期/年报/单季/累计、A/H/US 路由按接口适用范围验证，未证明的母公司/合并口径明确拒绝。港美股长表可用 metric_name 指定原始项目。美股行情 ticker 在中台解析唯一供应商标识。

## 统一业务查询契约

- 个股日周月线：get_quotes request={"view":"history","symbol":"600519","market":"A","source":"auto","start_date":"20240930","frequency":"day","adjustment":"none","fields":["close"]}。只改 source 即可选择支持该市场、周期和复权的供应商，不能把调整因子当价格或悄悄替换指定来源；auto 按明确能力表选择。没有日期参数的源按原始日期过滤。
- 个股分钟K线：get_quotes/minute_bars 用 symbol, market, start_at, end_at, frequency, adjustment, source；真实交易所当地时间过滤后分页。premarket 专指最新可用盘前时段。成交记录改为 get_trade_ticks/transactions（symbol, trade_date?, source），日期查询默认新浪、无日期默认腾讯，分钟K线与成交记录不混用。
- 板块历史：get_board_quotes/history 用 kind=concept|industry, board, start_date, end_date, frequency, adjustment, source；日周月与近期分钟数据均明确频率，源只支持日线时拒绝更高周期。板块指数不是个股价格。
- 三大财报：get_financial_statements/company_history 一套 symbol,statement,market,start_date,end_date,period_basis,source；默认东财，可明确新浪/同花顺/东财退市口径，report_scope 仅 as_reported。同花顺 quarter 是原始报告期选择，不代表单季值。替代源必须使用真实字段或原始科目名；市场截面用 period_snapshot，市场 A/BJ 映射实际查询接口。
- 汇率：get_exchange_rates/rates 用 exchange=SH|SZ, rate_type=reference|settlement, date?, side=buy|sell|both，严格区分参考汇率与结算汇兑比率。沪深交易所、资金方向统一使用 SH/SZ 和 north/sh/sz/south/hk_sh/hk_sz 等明确业务枚举，原参数由中台转换。
- 新股申购/打新收益归 get_issuance，预约披露归 get_market_calendar；龙虎榜、大宗交易、质押、限售解禁、市场估值及互动问答各自独立。原始公司/日期/字段及单位仍随源证据保存，不人为等价化不同供应商财务及行情口径。

## 数据结果

- contract=business_query_v1，endpoint、view、request 回显实际查询。
- result 是筛选后的业务记录、单位/字段映射、过滤后分页、完整性及质量诊断。complete 代表已扫描完整返回的上游快照，不证明任意历史期间都已覆盖。display_truncated 不是原始缓存截断。
- parts 是独立来源包，含 ref 与原始 meta/data/source/quality。原始字段值、原始行下标、源总行数、实际参数、获取时间、完整原始快照摘要和片段摘要；只保存实际返回或计算样本所需的来源单元格。每个业务记录的 source_ref/source_row_index 对应准确来源行，Agent 在当前 Run 登记真实 Evidence ID，不允许平台分配引用。
- reads 逐源标识执行状态及缓存命中；组合操作可有多个来源包。无数据、源失败、字段缺失、未验证主体或期间独立诊断。源契约 mismatch/unresolved_variant 不写原缓存；派生估值分位说明完整样本和算法，非 Calculation Receipt。
- 原始全表在内部 SQLite TTL 缓存保存，与业务过滤参数分离；实际引用的原始片段随 RunResult 持久化，不依赖缓存寿命。调用端只缓存同一 Run 内成功的完全等价业务请求，不把不同投影误作同条证据；不同业务查询共享源缓存 TTL，显式刷新作废该业务接口本 Run 投影。缓存过期或原源质量不可信时允许重新取数。
- 原 392 接口独立的 offline/真实源字段契约检查保持，内部 read_adapter_page 仅供诊断与测试，非 MCP 服务入口。[映射台账](business-interface-inventory.json) 列明可执行路径与尚未验证的内部适配器，未声明可通过通用参数绕过业务路由。

## 文档搜索与读取

search_documents(symbol,kind,published_from,published_to,market="A",category?,keyword?,institution?,offset=0,limit=5,refresh=false)：kind 为 research_report / announcement / investor_activity。公告 category 支持 annual_report、interim_report、quarter1、quarter3、earnings_forecast、dividend、risk_warning 等业务类型（同义的已验证中文分类也支持）。先验证主体、发布日期、允许的类型/机构/关键字，再按日期降序去重和分页；原始来源限定范围无法覆盖请求时不得宣称完整市场覆盖。只有可信注册 reference_id 可以下载；检索不是 PDF 正文证据。
download_document(reference_id)、grep_document(document_id,query,limit)、read_document(document_id,start,end,char_offset) 保持原契约和页码定位。PDF/XLSX 安全边界及DNS、版本、原始文件缓存不改变。

### 结构化数据的来源链接

Catalog 的 `source_url` / `target_address` 来自固定 AKShare 文档，可能包含示例证券代码、日期或人员。它只用于接口文档发现，不能作为一次业务查询 的来源链接。运行时 `source.source_url` 只有在受支持的供应商页面路由、实际有效查询主体和完整返回行主体一致时才生成，且标记 `source.source_link_kind="query_subject"`；其他情况二者均为 `null`。链接定位到对应公司页面，不保证提供当次 API 快照或精确报告期表格。当前验证的路由是东方财富八个 A 股三大报表接口的财务分析页面及 `stock_zygc_em` 的经营分析页面；必须提供明确 SH/SZ 证券代码，未知市场、无主体标记、主体混淆、非单一证券、未核验路由不猜测。完整数据仍在缓存时进行一致性检查，分页和缓存命中不会带回旧文档示例 URL。原始接口文档、Source ID、PDF/研报/公告真实文档 URL 和原文定位不变。


### 归并后的业务选择
- `view` 是业务操作，新增数据集使用 `kind/source/market` 选择经过评审的唯一分支；歧义时必须指定来源和市场。各数据集的证券、日期、报告期、分类或窗口参数由中台翻译为明确的内部绑定，不允许调用者传递上游接口名或任意参数对象。
- 市场清单有明确证券代码时可使用 `filter_symbol`；已经是个股接口的 `symbol` 不应再重复提供过滤参数。原始行的主体与日期标签、来源及数值保持对应。
- 新增字段与参数兼容性由所选分支严格检查。原始查询来源、缓存、字段和行索引保持，不把不同供应商的指标混成一致事实。
- 原生直接模式仍通过 AgentScope 原生 MCPClient/Toolkit 和 MCPGovernance；同 Run 相同请求复用已登记 Evidence，审计每次逻辑调用，跨源快照分页显式拒绝。不开实验开关时兼容现有金融 Skill 路径。实际默认切换取决于真实模型质量及成本评估，并非仅因工具数量减少。


### 参数契约纠偏（2027-01-02）

- investor_qa（巨潮互动易）必须给 symbol/start_date/end_date，不能附加 kind 或 fields；investor_interactions 的上证 e 互动为 kind=qa、source=sse、market=A、symbol，可选原始 fields，但上游没有日期参数；提问回答是 kind=answer 加 question_id。市场新闻 market_headlines 不接受个股 keyword/日期筛选；个股新闻使用 company View。
- 财务指标 annual 是报告期原始数据中年末筛选，不能向上游发送不存在的 按年度 选项；报告期末类财报、股东及业绩预告/快报请求要求合法季度末。估值市场优先 SH/SZ/CHINEXT/STAR，兼容旧中文值，STAR 按上游真实枚举 科创版 映射至乐咕 PE/PB。
- search_documents 仅承诺 A 股发行人：当前固定版本的巨潮公告/调研接口在非空港股代码下未初始化证券 ID 映射，不开放该不可用组合。research_report 支持 keyword/institution；announcement 支持 keyword/category；investor_activity 支持 keyword（本地标题过滤）。其余文档操作严格使用发现返回的 ref_ / doc_ 标识。read_document 单次最多20个连续位置，跨字段动态范围由服务端验证。
- 审计台账：[41 个工具 / 93 个 View / 392 条实际 AKShare 源码、文档及签名核查](mcp-schema-upstream-audit.json)。离线校验不等于上游在线可用。

### 文档定位和取证契约（PR61 补充）

MCP Tool Description 直接声明：search_documents、download_document、grep_document 仅用于发现、准备及定位，不产生引用 Evidence。grep_document 在保留原有 matches、total_matches、truncated 和文档元数据的基础上，增加 result_type=search_matches、citation_eligible=false 和 next_actions。next_actions 每个实际返回的不同 position 提供一次 read_document 的精确 arguments（document_id、start、end）；同页去重，不推荐截断后未返回的命中；零命中为空列表，不证明原文不存在。工具名为 MCP 服务原名，AgentScope 可添加命名空间。XLSX 的 position 是整个解析文档的非空行顺序，不是工作表 row。模型选择相关位置后调用 read_document，仍由现有 MCP Governance / EvidenceCollector 按原文片段登记本轮 Evidence ID。指引不自动调用工具，不强制额外模型回合，不改变下载、解析、页码、Evidence 或 Guard 逻辑。

### 可核验字段契约（可选）

业务 source part 的 meta.numeric_schema 仅在实际来源字段的单位、主体/代码、报告期与口径有明确依据时提供。fields 按原始列名声明 metric、unit、kind；data.rows 和 source_row_indices 保持原始值与原始行序号。Agent 以此读取计算输入，不对未知字段逆向猜测单位或口径。第一批仅覆盖已核实文档单位的 A 股定期财务截面金额（stock_lrb_em、stock_zcfz_em、stock_zcfz_bj_em、stock_xjll_em）。stock_lrb_em 锁定源码将 PARENT_NETPROFIT 重命名为“净利润”，契约标为归母净利润；保留原始字段名。未认证的其他公司财报、分钟行情、估值、预测、非结构化资料仍可查阅引用，但不可作为确定性计算凭证输入。

### 年度、报告期及单季度利润表可核验字段（2027-01-02）

在原有四个报告期截面源之外，stock_profit_sheet_by_yearly_em、stock_profit_sheet_by_report_em、stock_profit_sheet_by_quarterly_em 的以下六个原始字段可以声明人民币元的金额契约：TOTAL_OPERATE_INCOME（营业总收入）、OPERATE_INCOME（营业收入）、OPERATE_PROFIT（营业利润）、TOTAL_PROFIT（利润总额）、NETPROFIT（净利润）、PARENT_NETPROFIT（归母净利润）。不认证 EPS、增长率、扣非字段等未经明确核对的列。

依据：实际安装 AKShare 1.21.1 中 stock_profit_sheet_by_yearly_em 将东方财富 NewFinanceAnalysis/lrbAjaxNew 的 reportDateType=1、reportType=1 原始 records 转 DataFrame，不缩放数值。核对了[东方财富官方财务分析页面](https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH600519) 的利润表模板：每个选定字段对应实际会计科目，均经 formatMoney(value.<字段>)；[同页面公开金额格式化代码](https://emweb.securities.eastmoney.com/PC_HSF10/Content/js/lib/formatData.js?v=1.0.2.3052) 按 10^4、10^8、10^12 将原始金额显示为万、亿、万亿。该单位契约不依赖模型估测金额量级。锁定 AKShare 源码 stock_three_report_em.py:142–188、191–237、240–288 表明三种利润表均直接取同一 lrbAjaxNew 原始 records，按报告期 reportDateType=0/reportType=1，年度 reportDateType=1/reportType=1，单季 reportDateType=0/reportType=2；没有金额缩放。

每条原始行必须同时匹配请求的证券代码/市场、SECUCODE、非空主体名称、CURRENCY=CNY、合法季度末 REPORT_DATE，以及对应原始 REPORT_TYPE（如有 REPORT_DATE_NAME 也必须匹配）。缺失或错配、未证明单位、质量警告时不签发 numeric_schema。报告期与单季即使日期相同也不是同一口径：

| 上游接口 | scope.basis | 允许的原始 REPORT_TYPE | Agent 计算期间 |
| --- | --- | --- | --- |
| stock_profit_sheet_by_yearly_em | annual | 年报（仅 12-31） | YYYY年 |
| stock_profit_sheet_by_report_em | reported_to_date | 一季报 / 中报 / 三季报 / 年报 | YYYY-MM-DD |
| stock_profit_sheet_by_quarterly_em | single_quarter | 一季度 / 二季度 / 三季度 / 四季度 | YYYYQn |

单季报告日只在已认证 single_quarter scope 下转为季度标签，允许同季同比/相邻单季环比；不修改原始日期，不把累计表当作单季表。保留原始行号，其他未核实的字段、财务指标与来源仍然不自动认证。

# MCP 业务查询接口（business_query_v1）

35 个 MCP 工具：31 个结构化查询、统一文档检索、3 个文档操作。目录中的 392 个官方接口仍是内部数据源适配器，均拥有明确的业务路由（93 个业务视图）。其中新增312条按 kind/source/market 归并的业务绑定；绑定通过不代表所有上游接口可稳定联网。旧通用 search_interfaces、describe_interface、get_data 及两个重复文档检索入口已移除。没有允许调用任意底层函数的公共参数。

## 业务分组

|领域|业务查询|
|---|---|
|公司与证券|search_securities、get_company_profile、get_business_segments|
|行情|get_quotes、get_order_book、get_trade_ticks、get_market_statistics|
|财务|get_financial_statements、get_financial_indicators、get_earnings_updates|
|估值|get_valuation|
|资金与交易|get_capital_flow、get_connect_holdings、get_margin_financing、get_exchange_rates、get_trade_events|
|股东与股权|get_shareholders、get_ownership_events|
|行业板块|get_boards、get_board_members|
|研究|search_documents、search_news、get_research_forecasts、get_research_activity|
|事件及其他|get_corporate_events、get_market_signals、get_esg_ratings|
|补充业务|get_market_attention、get_market_calendar、get_issuance、get_listing_status、get_peer_comparison|
|文件|download_document、grep_document、read_document|

结构化工具的 MCP JSON Schema 在家族层声明紧凑类型化参数和 view 枚举，禁止任意额外字段；服务端继而用精确的 view 及 kind/source/market 分支契约校验，禁止传入该业务分支不适用的字段。完整视图契约由 app/business/contracts.py 生成客户端清单。每项请求为 request + offset(默认0) + limit(默认24，最多100) + refresh(默认false)。不允许 name/params 原始接口透传。Agent 默认使用 run_financial_skill 批次；开启可选原生MCP模式时直接调用同一业务接口，财务三表同一接口下按 statement 和业务口径分别查询，避免不同报表证据混合。

例如财务查询 request={"view":"company_history","symbol":"001270.SZ","statement":"income","start_date":"20250930","end_date":"20260930","fields":["total_operating_revenue","net_profit_parent"]}。支持已明确映射的英文业务字段及原始字段；未知字段不猜测。报告期/年报/单季/累计、A/H/US 路由按接口适用范围验证，未证明的母公司/合并口径明确拒绝。港美股长表可用 metric_name 指定原始项目。美股行情 ticker 在中台解析唯一供应商标识。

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
- 原生直接模式仍通过 AgentScope 原生 MCPClient/Toolkit 和 MCPGovernance；同 Run 相同请求复用已登记 Evidence，审计每次逻辑调用，跨源快照分页显式拒绝。不开实验开关时兼容现有金融 Skill 路径。实际默认切换取决于真实模型质量及成本评估，并非仅因工具数量为35。

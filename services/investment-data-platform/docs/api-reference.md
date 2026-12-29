# MCP Tool API

| 工具 | 入参 | 用途 |
|---|---|---|
| search_interfaces | query='', limit=20 | 目录搜索；同名按官方 function_name |
| describe_interface | name | 参数、返回契约、缓存分类、来源及文档定位 |
| get_data | name, params, offset=0, max_rows=40, cache_mode='normal' | 精确调用；offset 为 0 起行偏移 |
| search_research_reports | symbol | 东方财富个股研报，得到 reference_id |
| search_disclosures | params | 巨潮披露文档；参数以 stock_zh_a_disclosure_report_cninfo 说明为准 |
| download_document | reference_id | 校验下载或复用，返回 document_id、解析状态 |
| grep_document | document_id, query, limit=20 | 定位关键词及原始页/Sheet 位置 |
| read_document | document_id, start=1, end=null, char_offset=0 | 读取命中的有限区间正文 |

`get_data` 返回 `{meta, data, quality, source}`。meta 含接口、请求、缓存、获取时间和耗时；data 保留原字段，DataFrame 有 columns/rows，Series 附独立索引，列表保留列表，对象保留值。时间日期用 ISO，缺值用 null，Decimal 用无精度损失的字符串。不把未知单位、币种、报告期或口径推断为确定值。

`meta.data_category` 与 `meta.cache.policy` 分别描述数据语义与 TTL 策略。类型和字段检查独立于通用 Envelope：`quality.contract` 给出目录预期的原始类型、实际类型、可比较字段数、命中数和缺失数。明确的字段集合要求所有文档字段存在，允许额外字段；只有明确且唯一命中有文档字段的选择器时才验证该变体。缺少选择条件、没有命中、命中多个或选定分支未枚举字段时，标记 unresolved_variant；如有公共字段则独立校验，不计为字段契约通过。动态列不给出伪造的通过结果；没有列结构的空表不会误记为契约通过。不匹配在 `quality.warnings` 标记，也不会写入缓存。

分页统计在 `data.page`，包含 total_rows、offset、returned_rows、truncated。显示截断不等于缓存截断。行太大不可返回时有明确错误，不静默截断单元格。

`quality.status`：valid 表示返回有数据，empty 表示源没有数据；不等于事实已核验。工具异常通过 MCP isError 返回（例如 UNKNOWN_INTERFACE、INVALID_ARGUMENTS、UPSTREAM_FAILURE、BUSY、TIMEOUT）。`normal` 优先读缓存，`refresh` 不读缓存但更新它，`bypass` 不读也不更新缓存。来源与详情由接口文档/原记录标注，不将查询日期当作报告期。

两种发现工具返回 document_reference，同时保留原始数据列；先拿 reference_id，再下载，不能传任意 URL。支持 PDF 和 XLSX，不读取旧版 .xls；[目录台账](akshare-stock-api-inventory.md)区分附件直链、公告网页和 AKShare 内部读取的数据文件。文档提取结果不会反向改变财务数据或 Claim。
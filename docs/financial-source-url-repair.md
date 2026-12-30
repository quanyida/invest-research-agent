# 修复金融数据中台来源链接错股（2026-12-30）

基线：main `df48a9b13614050acfeac839cda0cbb100a0fcd3`。PR #56 是独立 Jev 工作，不混入本次修复。

## 真实问题

22:04 实际用户问题“综合铖昌科技的财报和相关机构研报分析下未来预期”中，Evidence E1-28 调用了 `stock_profit_sheet_by_report_em(symbol="SZ001270")`，原始返回字段 `SECURITY_CODE=001270`、`SECUCODE=001270.SZ`、`SECURITY_NAME_ABBR=铖昌科技` 正确。数据库来源 URL 却含 `code=sh600519`。

`app/data.py` 的 `get_data` 直接取 `entry.get("source_url")`，目录生成器从固定 AKShare 文档的“目标地址”提取此值。该 URL 是示例而非实际查询。目录 392 条均具有目标 URL，其中 39 条 URL 查询参数含示例证券代码；路径、哈希和日期中还存在其他示例。因此不做全局字符串替换，也不把其余示例 URL 默认视为可信。

## 实现

- `app/source_links.py`：根据已核实的供应商页面路由和真实有效查询参数构造公司页面。对于 8 个东方财富三大报表接口和经营分析接口 `stock_zygc_em`，校验明确 SH/SZ A 股代码及完整返回行的 `SECUCODE` / `SECURITY_CODE` 等标签；任何主体不明、不匹配、非法输入、未知市场或未核实路由均返回空。不以 URL 中的示例代码猜测主体，不指定未经核验的报表页签。
- `app/data.py`：在缓存/取数完成后、分页前解析来源；`source_url` 与 `source_link_kind` 为实际查询链接及 `query_subject` 标记，未核验时均为 null。源目录 392 条不改，不改缓存键、TTL、接口输入/字段数据或下载解析逻辑。
- `MCPGovernance._investment_payload`：get_data 只接收明确 `query_subject` 的规范化 URL，旧中台未标记 URL 不作为可引用链接；原始 MCP JSON 保持原样。文档工具的真实 URL 不变。
- `SOURCE_FIELDS` 传递标记到原有 JSONB；公共 Evidence 投影与历史 API 使用同一 `public_platform_source_links`，旧未核验 URL 及 source_items 的备用 URL 清除，仅在展示层处理，不更新历史数据库。新证据可信链接使用同一顶层 URL，显示表格、引用关系与证据原文不变。`answer.js` 保护原有历史/实时事件重放的引用弹层、来源列表和研究进展链接。

## 实际验收

- 已独立访问公开索引确认 [东方财富铖昌科技财务分析](https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SZ001270&type=web) 标题为铖昌科技 (001270.SZ)，页面含三大报表。经营分析路由亦有 [铖昌科技公开页面](https://emweb.securities.eastmoney.com/BusinessAnalysis/Index?code=SZ001270&type=web)。这不是逐条验证不同证券或远端页面的永久可用性，且页面会更新，不代表精确 API 快照。
- 隔离临时缓存进行真实 AKShare 查询，未命中及命中两次均 `valid`，返回主体均 001270.SZ、铖昌科技，`source_url`=`https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SZ001270&type=web`、`source_link_kind=query_subject`。首次试验的两个请求都成功，进程退出时 Windows 临时 SQLite 文件仍有句柄导致临时目录清理异常；不属于取数或链接失败，未修改生产缓存或数据。22:24 用新的临时缓存复验完整成功（退出码 0），公开证券标签和链接回执见 `docs/financial-source-url-live.json`。
- 原始历史 E1-28 使用真实数据库只读回放。持久化示例 URL 原封不动；新历史投影 `source_url=null`、无备用错误链接、表格仍存在。用原始响应实际查询参数和返回行重算的链接是上述 SZ001270 页面。不重写原证据；未来实际新查询会提供正确可点链接。
- 全目录策略测试：392 个接口均受来源校验策略约束，9 个已核实接口可按实际身份生成，其余（含路径、哈希或查询参数示例）保守不提供点击来源。保留原有 392 独立接口测试。验证缓存、全量数据中混入错股但当前页看似正确、错误市场/代码、空数据、非法参数、多证券、缺失字段。
- 数据中台专项 37 项、Agent/API/真实浏览器专项 16 项通过；中台全量 859 项通过。第一次 Agent 全量 1,154 通过、2 失败：两个旧模拟接口仅返回旧 `url` 字段，没有可信 `source_link_kind`。这正是新契约应隐藏的链接。保留原引用、数据及核验断言，新增可信/不可信的直调和通用 MCP 四种组合，四项均通过；最终 Windows + 隔离 PostgreSQL 全量回归 **1,158 通过，1 个既有警告，112.05 秒**；隔离实例已停止。

## 边界

不修改 Jev、工具选择、Agent Loop、Evidence 原始生成/Claim Checker/Guard/Calculation Receipt 判定，无数据库迁移，无生产缓存或历史记录修改。因无可靠按查询主体的页面路由、缺失标记或无法核实校验，旧记录及尚未覆盖的接口不会提供可点击的示例网址；目录中的文档 URL 仍可用于查阅接口说明。未合并、未部署。

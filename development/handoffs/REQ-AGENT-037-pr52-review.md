# PR #52 审查修复（REQ-AGENT-037）

基于原 PR 头 `2c2b33baf144611d27252af1b60985a6e091ba3b`，固定 AKShare 源码 `ab8af016925ab9aa0b02f366ac706e775cfa61b2`。只修改独立中台、验收脚本、测试与文档，原 Agent Loop、EvidenceCollector、Claim Checker、业务数据库不改。未合并、未部署。

## 修复逐项说明

1. **接口契约**：392 个接口继续独立测试签名、参数路由和 Envelope；另加 392 组各接口原始类型及官方字段的离线契约用例。固定版本的 392 个导出函数均能从固定源码证实返回 DataFrame；Series、dict、list 的处理分别通过专项测试，不把模拟类型说成真实接口返回。目录有 351 个明确字段集合、26 个变体接口、15 个动态字段接口。变体按有证据的参数选择器查对应字段，未知选择按完整候选比较，不猜动态字段。类型不符、声明字段缺失都给出独立警告，不写入缓存；空响应/空结构区分单列。
2. **时间序列与 TTL**：全部目录条目记录语义、原始类型和缓存策略。33 个有可查时间轴的接口返回 `time_series`：11 历史行情、9 分钟/分时行情、4 历史板块、2 分时板块、6 历史资金流、1 分时资金流。历史 1,800 秒、实时 30 秒、分钟 60 秒、当期资金流 120 秒，财报/股东 3,600 秒、公司资料 1,800 秒、默认 600 秒。缓存键纳入契约，避免用旧分类命中。
3. **文档生命周期**：提供只读盘点、缺失/大小异常检查和显式离线清理，只清理过期且命名严格的暂存文件。原件、已发布解析结果、历史 ID、元数据，以及无法证明没有历史引用的孤立最终文件一律保留。缓存命中校验 SHA-256；解析文件损坏或丢失仅从同一已校验原件重建。没有跨 SQLite 与文件系统的原子事务，用事务、暂存及原子替换约束写入顺序，保留未提交孤立文件以便安全重试。
4. **下载安全**：只解析允许域名一次，拒绝非公网、混合或过渡地址，只连接校验后的数字地址并核验实际 TCP 对端，原域名继续用于 Host、TLS SNI 和证书验证。禁止重定向、代理和任意用户 URL；保留大小、内容格式及 SHA 校验。真实东方财富研报下载、重复缓存复用、grep 与第 1 页原文读取通过。
5. **格式核对**：固定源码确认 8 个直接 PDF 接口及 2 个可变类型的附件链接接口。落地网页、普通网页、资料标识及仅由 AKShare 内部读取的 Excel 都分别标记，不冒充可下载文件。下载/解析只支持 PDF、XLSX，不支持 XLS。
6. **验收证据**：首版 420 条联网记录及初始失败分类保留不变。审查轮保存另一个报告及脱敏结果。非空响应、类型匹配、文档字段匹配和上游失败分别统计；警告不记为契约通过。

## 测试

- Windows 中台：841 项通过；合同测试覆盖 392 个接口两类断言，并包含 TTL、字段变体、四类返回形态、文档清理及 DNS 安全。
- Windows + 隔离 PostgreSQL 16：投研 Agent 1,124 项通过，1 条既有 Starlette 弃用警告。
- 最新联网结果：392 个接口均尝试，保留 394 条记录。284 非空、7 空结果、69 调用错误、32 超时。291 个通过 Envelope，且原始类型均匹配；其中 268 个接口的已声明字段同时匹配，7 个字段不符，12 个仅动态列，4 个为空且无列定义。类型/字段同时匹配指本次能评估的声明范围，不代表覆盖动态列，也不核验数值。
- 修复后真实接口报告：[审查轮分类及逐接口结果](../../services/investment-data-platform/docs/live-interface-contract-review.md)。首版报告：[初始验收](../../services/investment-data-platform/docs/live-interface-test-report.md)。

## 修改文件

- 契约和缓存：`app/data.py`、`app/data_contract.py`、`app/providers/catalog.json`、`scripts/build_inventory.py`、`tests/test_catalog_coverage.py`、`tests/test_data.py`、`tests/test_data_contract.py`。
- 文件生命周期与连接：`app/documents.py`、`app/document_storage.py`、`app/document_maintenance.py`、`app/download.py`、`pyproject.toml`、`tests/test_documents.py`、`tests/test_document_lifecycle.py`、`tests/test_download_security.py`。
- 验收和文档：`scripts/run_live_inventory.py`、`scripts/summarize_live_inventory.py`、`README.md`、`docs/api-reference.md`、`docs/architecture.md`、`docs/akshare-stock-api-inventory.md`、`docs/document-lifecycle.md` 及审查轮报告与脱敏记录。以上相对于 `services/investment-data-platform`。

## 仍有限制

动态字段没有完整官方契约，不能声称逐字段已验证。没有可靠历史引用索引之前不能安全自动删除任何最终文件。源端限流、连接超时或空响应不保证由代码修复；真实测试快照只描述本轮。未引入额外服务或定时清理。
### 联网发现与后续

固定文档中两张表把省略号写在字段列，不能当成必返字段。按固定源码及报表分支修正后，真实复测显示 `stock_financial_report_sina` 匹配 4/4 个可验证字段，`stock_financial_analysis_indicator_em` 匹配 44/44；首轮与复测都保留。其余 7 个接口的字段差异仍输出警告且不写缓存：`stock_financial_abstract`、`stock_area_summary_szse`、`stock_zh_valuation_comparison_em`、`stock_analyst_rank_em`、`stock_analyst_detail_em`、`stock_research_report_em`、`stock_profit_forecast_em`。本轮证据不足以把供应商返回变化、文档滞后或入参变体认定为同一根因；不凭猜测放宽契约。

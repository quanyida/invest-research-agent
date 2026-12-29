# PR #52 第二轮审查收尾（REQ-AGENT-037）

基于 `13e9226b922d885cbc6305515a8171a23c1f2bb4`。只处理两个 P1 和一个 P2；没有改 Agent Loop、EvidenceCollector、Claim Checker 或生产数据库，未合并、未部署。

## P1：变体字段严格验证

- 只使用有效调用参数能**唯一**选择的、且有明确字段清单的变体。提供了源签名可确认的默认值时，可把它作为有效参数；不根据响应列推测请求分支。
- 无匹配、多重匹配、缺少选择条件或选中变体没有列契约时，结果为 `unresolved_variant`。公共字段单独给结果和命中数量；即便公共字段通过，也不计入变体字段通过率。滚动中的旧缓存因版本变化不会复用此前可能误报的匹配结果。
- [变体核验台账](../../services/investment-data-platform/docs/akshare-stock-api-inventory.md)及 392 个独立接口用例覆盖这项规则。26 个接口使用返回变体；共 63 个变体分支；按固定版本源码补齐 3 个同花顺时段选择器后，仍有 6 个分支（分属 2 个接口）无法用现有选择器描述。另有 4 个已能选定的因子分支没有文档字段清单。静态目录与联网结果分别统计。

## P1：逐接口来源分类

使用每个接口的独立官方小节、源码定位或输出字段证据，不根据 Markdown 文件所属目录套业务类别。TTL 是本地缓存策略，不是对供应商更新频率的测量。确无分类依据时用 `unknown/default`。已验证的 33 个历史/日内时序接口的分类及 TTL 均保持。392 项逐接口检查中，228 项的分类或缓存策略发生变化（205 项分类变更、154 项缓存策略变更，两者有交集）。4 项保留 `unknown/default`：`stock_board_concept_summary_ths`、`stock_gsrl_gsdt_em`、`stock_zh_a_new`、`stock_zh_a_new_em`。共有 206 项采用默认缓存期限（包括上述 4 项），其中部分接口业务语义已知，但没有足够证据设定专属缓存期限。

## P2：DNS 受原有总下载期限约束

系统 DNS 不可移植地取消，因此解析使用有上限的守护线程：最多四项未结束的查找，达到上限立即报错；等待使用现有 45 秒总期限的剩余时间。迟到 DNS 结果不触发 TCP。仍直连已核验公网对端、保留域名 SNI 与证书校验。真实东方财富研报再验成功：23 条线索、PDF 去重命中及原文第 1 页读取。

## 测试与证据

- Windows + 隔离 PostgreSQL 16 投研 Agent 全量：1,124 项通过，1 条既有 Starlette 弃用警告。
- 中台全量：846 项通过（保留原 841 项，保留 392 个独立接口用例，并增加严格变体、目录及 DNS 边界回归）。
- 最新联网契约：392/392 执行，288 非空、7 空结果、63 失败、34 超时。295 项通过通用 Envelope 且类型匹配；明确字段匹配 269、不匹配 7、动态字段 13、空且无模式 4、变体未解析 2。未解析的是 `stock_hsgt_individual_em`（公共字段匹配）及 `stock_history_dividend_detail`（未声明公共字段），两项均不计入字段匹配数；[新报告](../../services/investment-data-platform/docs/live-interface-contract-final-review.md)。之前的联网与复测文件原样保留。
- [第一轮审查修复](REQ-AGENT-037-pr52-review.md)及[初版交付](REQ-AGENT-037-developer-report.md)仍是历史快照。

## 修改文件

- 运行：`app/data_contract.py`、`app/data.py`、`app/download.py`。
- 分类及台账：`scripts/build_inventory.py`、`app/providers/catalog.json`、`docs/akshare-stock-api-inventory.md`。
- 联网验证与说明：`scripts/run_live_inventory.py`、`scripts/summarize_live_inventory.py`、`docs/api-reference.md`、`docs/architecture.md`、本次报告和脱敏证据。
- 回归：`tests/test_data_contract.py`、`tests/test_catalog_coverage.py`、`tests/test_download_security.py`。
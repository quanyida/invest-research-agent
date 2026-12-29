# 开发交付：投研 Agent 金融数据中台 MVP

- REQ-ID：REQ-AGENT-037
- 分支：`feature/REQ-AGENT-037`；基线 `5e7b05573437969d08587e2ee9d8738a870133eb`
- 核心实现提交：`6c982efe6d833776057ae6aca4219333a5244325`
- 官方 AKShare：`ab8af016925ab9aa0b02f366ac706e775cfa61b2`（1.21.1）

## 实现与边界

- 10 份 Markdown、392 个不同的官方股票数据接口，392 个固定版本源码导出映射和独立契约测试；没有遗漏或额外接入其他资产目录。官方明确不联网的 `stock_a_code_to_symbol` 是帮助函数，不计入数据接口。
- [全量台账](../../services/investment-data-platform/docs/akshare-stock-api-inventory.md)登记各文件接口数、函数、参数及默认值、返回字段、文件语义和来源。官方未枚举动态字段时保留该限制，不推断财务口径。
- 独立服务包括 Provider、统一结果 Envelope、SQLite TTL 结构化缓存、受控文档发现/下载、PDF/XLSX、原始定位 grep/read。研究报告与巨潮公告直接返回附件链接；东方财富部分公告接口的 `网址` 是 `.html` 详情页，不当 PDF 下载。保留原始 URL。
- Agent 通过已有注册表可选启用 MCP 和两个中文工作流 Skill。现有 EvidenceCollector 负责证据登记；新 MCP 适配器不把文件发现等同于原文。Agent Loop、Claim Checker、原计算凭证和业务数据库均不改，不部署。
- [运行与交接说明](../../services/investment-data-platform/README.md)，[MCP 与缓存契约](../../services/investment-data-platform/docs/api-reference.md)，[Agent 接入](../../docs/investment-data-platform-agent.md)。

## 现场验证

| 验证项 | 结果 |
|---|---|
| 中台独立本地回归 | 417 项通过（含 392 个接口契约、独立文档测试和连接重试回归） |
| Agent 工具集成专项 | 44 项通过 |
| 真实研报 → 文档 | 固定 AKShare 查询先惠技术 688155，23 条研报；真实下载 PDF，重复请求命中同一 SHA-256；grep 定位，read 返回第 1 页正文 2,387 字符 |
| PDF 附注 | 巨潮资讯先惠技术 2022 年报 4,721,401 字节，24 个“租赁负债”命中；第 231 页已有 18,216,907.71 元；重复下载复用同一文件 |
| 真实 AgentScope MCP → 证据 | 8 个工具发现；`stock_comment_detail_zlkp_jgcyd_em(600000)` 真实返回 43 行，预览 2 行；冷查询 2,875 ms，热缓存 46 ms，证据 E1-2 和 E1-3，无 LLM 调用 |
| 投研项目 Windows + 独立 PG 16 全量 | 1,124 项通过；1 条既有 Starlette 弃用警告 |
| 392 个逐接口真实调用 | 278 个非空（70.9%），7 个空结果，74 个上游错误，33 个超时；0 未执行，0 本地环境阻塞。见[真实试跑报告](../../services/investment-data-platform/docs/live-interface-test-report.md)。 |

## 实测发现及处理

首轮真实请求发现两个接口分别在“时间”和“发布时间”列返回 Python 的纯日内时间对象：`stock_changes_em`、`stock_news_global_cls`。中台现按 ISO 时间序列化，保留原精度，不添加未披露的时区或日期。新增 DataFrame 空值与日内时间回归，两接口随后分别真实取得 1,119 行和 20 行结果。首轮失败记录不覆盖。

## 文件说明

独立服务、契约、文档资产存储及测试位于 `services/investment-data-platform`。现有项目仅改工具配置、MCP 出参兼容、工作流 Skill、相应用例及文档。最终文件清单可通过 `git diff --stat 5e7b055...HEAD` 复核。

## 已知限制

单机回环，不为公网、多租户远程部署。扫描 PDF 无 OCR，支持的 Excel 容器格式以解析器文档为准。调用时限与线程上限独立，第三方内部阻塞到期不会提前关闭该线程。未核验的单位、币种、财务范围明确保留为未知。外部数据的使用和分发应遵循原供应商条件。

## 审查复测

见 [PR #52 审查修复与独立联网对照](REQ-AGENT-037-pr52-review.md)。本报告仍保留原始交付结果。

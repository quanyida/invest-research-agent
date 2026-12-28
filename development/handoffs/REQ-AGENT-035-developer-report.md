# 开发交付：Evidence 参考资料展示协议

- REQ-AGENT-035，分支 `feature/REQ-AGENT-035`，基线 `977528f`（PR #48）。
- 实现提交：`66e9523c4fe2d20bf5f9ef9913ed23629029cbf2`。

## 数据流

之前：AKShare → MCP → 截短模型工具文本 → Collector / Evidence → RunResult → SSE（摘录最多 1,200 字）或历史消息 → 把 JSON 字符串当摘录展示。刷新与实时的可解析长度本来就不同。

现在：MCP 验证 response envelope 后，从完整返回并行生成原始 Evidence（完整 MCP 响应保存至既有 JSONB 的 `source_raw_json`）和 `presentation`。既有 `raw_text`、模型观察和核验输入仍用原来的限长，原编号不变。内部 RunResult 的 Evidence 同时携带两者；完整 JSON 不进 SSE、历史列表或模型观察。实时和历史用同一份预览，正文引用弹窗与展开来源共用组件。失败记日志并降级，不阻塞 Agent Loop。

## Schema、规则与边界

- `presentation.type`: article / document / table / text / json。可附 title / provider / interface / fetched_at。保留原 Evidence ID、Source ID、URL、发布信息和页码。
- table：按原列名输出 `columns: [{key,label}]` 和对齐的 `rows: (string|null)[][]`；另含 `total_rows / returned_rows / displayed_rows / total_columns / truncated`。
- 对象数组：按声明列及记录中字段顺序对齐。columns+data：核对长度、按列排齐；普通标量对象转字段/值两列；复杂嵌套用可展开的格式化 JSON；空数组、空对象和 null 保留语义；普通文本不猜成 JSON。数字按原始 JSON token 字符呈现，不用 JS 浮点数，不改精度或单位。
- 预览最多 20 行、120 列及约 24KB。完整 MCP 响应是该次请求的返回，不代表整张上游表；`total_rows` 大于 `returned_rows` 可能是上游分页。历史旧记录不回填，无法形成可信表格时显示说明，不直接摊开截断的接口 JSON。完成后可通过本地 Evidence JSONB 复查原文；默认历史面板不会下载原始 JSON。
- 文件保留页码链接和摘录，网页保留各文章自己的标题、链接和摘要；全文、来源和片段不拼接，不另增 LLM 或网络调用。未改变 Claim、Receipt、检核、去重或 DB 架构。浏览器示意两张截图随交付附送（演示 fixture，不是真实行情）；展示来源展开与内联引用。

## 真实 AKTools 验证

使用本地原生 MCP 调用三个真实公开接口，实测 AKTools 均为统一 `columns + rows` 外壳，但数据形状不同；没有声称三个线上接口有三种外壳。其他外壳由固定测试验证。

| 瑞芯微接口 | 返回字符数 | 展示 / 来源总行 | 展示列 | 形状 |
|---|---:|---:|---:|---|
| stock_profit_sheet_by_report_em | 40,333 | 6 / 39 | 120 | 多报告期宽利润表 |
| stock_zygc_em | 3,059 | 14 / 165 | 11 | 分产品、行业、地区明细 |
| stock_zyjs_ths | 559 | 1 / 1 | 5 | 公司简介、经营范围 |

## 测试与限制

- 后端专项（含 Claim Checker、Receipt、MCP 与旧 Source 回归）：早期 86 项通过。最终另增 100 行 PostgreSQL 专项：源响应逐字保存、SSE/历史各展示 20 行且内容一致、历史与 SSE 不携带原始归档。
- 浏览器与前端专项 14 项通过。检查表格横向滚动、内联引用与展开来源、刷新、精准显示、旧消息回退及 PDF 位置链接。
- Windows + PostgreSQL 16 最终全量：1,098 项通过（64.41 秒），1 条既有 Starlette 弃用警告。第一次全量出现已有 20 ms MCP 超时用例偶发失败，未改断言或超时时间；最终结果以最终提交回归为准。
- 尚未在运行中的本地工作台应用本 PR；未合并、未部署。真实 MCP 样本用于显示验证，并非财务结论核验。

## 文件

- 新增：`packages/source_meta/presentation.py`、`tests/test_evidence_presentation.py`、`requirements/active/REQ-AGENT-035.md`、本报告。
- 后端：MCP middleware、EvidenceCollector、Agent 持久化和历史查询、API 历史 Evidence 序列化。
- 前端：`static/assets/answer.js`、`static/assets/app.css`、`static/index.html`；测试 `test_answer_display.py`、`test_run_completed_outbox.py`。
- 文档：`docs/service-contracts.md`、`requirements/backlog.md`。无数据库迁移。

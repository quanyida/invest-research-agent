# 文档证据引用与参考来源修复

基线：`b907f5c`（最新 main，PR #52 已合并）。独立修复分支，不合并、不部署。

## 根因

问题不在 Python 的 Guard 或所谓 `answer.py`。本次读的两份 PDF 各有独立原文 URL，证据中有页码、SHA-256 和文件版本。23:19 原 Run 的 6 条 SSE Evidence 与 6 条持久化记录都在，Guard 认可 `E4-12`、`E4-13`、`E4-14`、`E4-15`，移除引用 0 条。

- 入口：`tools/mcp/middleware.py` 的 `_investment_document_evidences()` 从受治理的 `read_document` 返回中提取片段和原始定位，经 `ToolOutcome` 进入 `EvidenceCollector`。普通中台 PDF 是 `channel=mcp`、`source_kind=structured`，有 `_file_reference`，但不是 File Workspace 的 `grep/read_file`，原本不会获得那条路径的版本化 Source ID。
- 实时：`agentscope_runtime.py` 通过 `public_evidence_payload()` 发出证据事件。历史：`persist.py::_evidence_row()` 保留原文、URL 和文件字段；API 的 `conversations.py::_message_payload()` 按请求隔离，并经 `_evidence_payload()` 重建本轮 `E{turn}-{seq}`。两条路径都有足够的旧文档定位信息，历史原来缺少 `_file_reference`，它不是本次消失的直接原因。
- 展示：两条路径都在 `app.js` 调用 `static/assets/answer.js::renderAnswer()`。旧 `publicEvidence()` 在 `sourceIndex()` 前只让版本化 API 和普通网页通过；当时运行的 PR #53 另放行了 AKShare 表格，仍未识别中台 PDF。被过滤的证据无法进入引用索引，因而正文引用和底部来源一起消失。行情工具失败是另一件事。

## 规则和数据传递

- 用证据可展示的契约判断：版本化来源、治理后的中台表格或文档、具备安全链接的网页。继续挡住记忆/内部来源、失败/空结果和不安全 URL。正文引用只能匹配本轮给到渲染器的原编号；不新增引用、不重编号。
- 文档按既有版本化 Source ID，或规范化原文 URL 加内容 SHA-256 与文件版本分组。原文链接去掉页锚点用于聚合，证据链接仍保留各自页码。无 URL 时可用中台的内容版本化文档 ID 和可信定位展示为文字；没有文档定位或足够来源信息则不生成链接。旧文档缺少版本和文档 ID 时不按 URL 无条件合并。
- 底部只显示正文实际匹配的来源和片段，按第一次引用排序。同一报告的多个被引用页使用一张卡，未引用页不加入该卡。网页、公告、本地文件（包括 Excel 的 Sheet/单元格位置）与中台数据共用入口。
- 实时与历史投影补传中台已有的 `document_id`，仅接受受治理的、不透明的文档 ID；任何本地路径都不作为文档 ID 传递。不修改 Evidence 的创建、去重、Claim Checker、计算凭证、Provider、缓存或 Agent Loop；无数据库迁移。

## 验收

在隔离 Edge 中加载正式页面和脚本，把保存的真实 SSE 和 `_message_payload()` 用原数据库记录组装的历史响应喂给页面。同一个页面实时解码后，以及真正刷新并重新请求历史后，均显示同样的 28 处引用、2 个来源和 4 条带页码链接。未替换本机当前服务。

原 Run 未重新触发或写回：读取原有 PostgreSQL 的 6 条证据、原始 SSE 与 API 库中已保存的答案，经过原有历史组装以外部可观察结果回放。未把录制回放当作重新跑一次模型或下载流程。正文 4 个不同 ID 共 28 次引用，旧版均未渲染；新版显示 28 个正文引用和 2 张研报来源，分别定位到两份文件的第 1、2 页。两条对外原文链接均返回 HTTP 206，响应首字节为 PDF 签名。

新增 Edge/Chromium 测试覆盖单份和多份文档、重复读取、版本区分、混合来源、XLSX 定位、无 URL 文档、无效或不安全来源、历史与 SSE 投影一致，并实际点击测试链接核对页锚点。保留旧测试，更新旧的“未引用来源也显示”断言以符合新规则。

- 全量 Windows + 独立 PostgreSQL 16 回归：1,126 项通过，1 条既有 Starlette 弃用警告（100.16 秒）。
- 检查：`git diff --check`。原线上/本地服务未更改。历史数据如果既无可用 URL，也无稳定文档标识或定位，仍不会被补造为来源。
- PR #53 也修改了相同前端筛选函数，合并顺序需要保留本修复的共用规则。

## 修改文件

- `static/assets/answer.js`：可展示证据识别、原始引用解析共用索引、仅被引用项展示、文件分组与定位。
- `static/index.html`：来源脚本缓存版本。
- `packages/source_meta/source_identity.py`：文档展示标识投影，不改识别或去重。
- `services/agent-service/agent_service/agents/evidence_collector.py`：实时证据投影。
- `services/agent-service/agent_service/infrastructure/events/persist.py`：在现有 Evidence JSONB 保存该展示字段。
- `tests/test_document_source_display.py`：专项浏览器和投影测试。
- `tests/test_answer_display.py`：原浏览器验收适配正文引用限定。

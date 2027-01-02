---
name: research-document-workflow
description: >
  使用金融数据中台发现、下载并定位读取公告、年报、研报等 PDF 或 Excel 文档。
  适合需要原文、页码或表格证据的投研任务；单一结构化数值已充分可核验时无需下载，
  不用于任意网页、私有附件或在中台工具不可用时假装查阅。
license: MIT
compatibility: Agent Skills-compatible clients. Requires enabled investment data platform MCP tools.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  short-description: 发现、下载、搜索与读取金融原文
---

# 金融原文工作流

1. **Discover**：`mcp__investment_data__search_documents(symbol, kind, published_from, published_to, limit)` 统一查 A 股发行人的机构研报、公告或调研记录（kind=research_report/announcement/investor_activity）。固定版本中台未开放港股发行人原文查询；不要猜测。先指定发布日期范围，默认返回最新5条，按需继续分页。参数以工具 Schema 及数据接口描述为准。按交易市场、公司、披露日期、报告期、文档类型筛选，优先交易所、监管或发行人正本。不要把摘要、修订稿、预告与完整年报混为一谈。
2. **Download**：需要核实原文才用 `mcp__investment_data__download_document(reference_id)`，只用发现结果的引用标识，不传任意 URL，也不自行拼接标识。使用返回的 `document_id`；同一版本优先复用，变更时核对版本和原始来源。下载成功不等于解析成功；失败如实说明，改用经授权的另一披露版本或列出缺口。
3. **Search & Read**：`mcp__investment_data__grep_document(document_id, query, limit)` 用科目、同义词、表名等定位。再用 `mcp__investment_data__read_document(document_id, start, end, char_offset)` 读命中位置周围原文；使用检索结果的 position，start/end 是包含端点的位置范围（PDF 对应页，Excel 对应非空行的顺序位置）；续读按返回的 next_position / next_char_offset。核对页码（或表格工作表、行号）、单位、期间、列头、附注和表格上下文。grep 未命中不代表原文不存在；可换词、读目录或检查解析状态，不声称已穷尽。
4. 引用 `read_document` 工具实际返回的 Evidence ID，并保留文档标题、版本和定位。发现列表、下载成功、定位片段均不替代原文证据。解析失败时不猜原文，不伪造页码；若中台工具不可用，只用当前 Agent 实际可用的经授权工具。

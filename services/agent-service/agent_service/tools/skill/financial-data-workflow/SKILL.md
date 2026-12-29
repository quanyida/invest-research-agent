---
name: financial-data-workflow
description: >
  使用金融数据中台查询和核对结构化股票数据；适合已启用中台的行情、财务指标、持股、资金流和估值任务。
  不用于通用问答、读取附件正文、在工具未启用时假装查询成功，也不替代原始披露。
license: MIT
compatibility: Agent Skills-compatible clients. Requires enabled investment data platform MCP tools.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  short-description: 结构化金融数据取数与口径核对
---

# 结构化金融数据工作流

1. 先确认标的、交易市场、指标、时间范围和用途。用 `mcp__investment_data__search_interfaces(query, limit)` 找候选接口；不要仅凭接口名称断定市场、复权或数值口径。
2. 用 `mcp__investment_data__describe_interface(name)` 核对确切函数名、参数类型、必填项、默认值、示例及原始字段。没有文档依据的参数不要猜。无须直接调用任意 Python 函数。
3. 用 `mcp__investment_data__get_data(name, params, offset, max_rows, cache_mode)` 传入与描述相符的参数对象。默认 `normal` 先查缓存；`refresh` 重新获取并更新缓存；`bypass` 重新获取但不写缓存。需要翻页时按 `data.page.offset + data.page.returned_rows` 推进，直到达到 `data.page.total_rows`。复查 `meta.retrieved_at` 与 `meta.cache` 后再说明数据新鲜度。
4. 查看 `quality` 与 `data.type`；区分表格、时间序列、对象、列表和文档引用。检查分页元信息，预览不是全集；做排名、合计前需翻页或缩小上游范围，不能拿截断的一页代替全集。文档引用走 research-document-workflow。
5. 复核财年及报告期、公告日和交易日、累计和单季、合并和母公司、原值和重述、币种及单位。行情明确不复权、前复权或后复权，不能混算。未知单位或口径明确标注，不作换算；null 或空结果不是零，调用失败也不是空结果。
6. 保留 `source` 与原始字段；回答引用本轮工具实际提供的 Evidence ID，说明日期、口径和数据缺口，同名指标不能跨接口直接拼接。没有可核实结果应如实说明；若中台工具不可用，使用当前 Agent 实际可用的经授权数据工具或列出缺口。

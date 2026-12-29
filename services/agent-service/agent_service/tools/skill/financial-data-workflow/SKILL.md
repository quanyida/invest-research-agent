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

1. 先确认标的、市场、指标、报告期与口径。若模型本轮看到对应的独立 AKShare 工具，按其 Schema 直接调用，不必先搜索或描述。
2. 缺少独立工具时，用 `discover_financial_tools` 输入具体数据需求、市场和报表类型。下一轮按新增工具的真实 Schema 直接调用；原有工具保留。不要猜测参数或接口名。
3. 独立工具无法覆盖、需要翻页或刷新时，才通过 `reset_tools` 开启 `investment_data_fallback`。只按需使用兼容目录、参数说明和取数工具，不要求固定三步。未启用独立发现时，使用部署实际提供的兼容工具。翻页以 `data.page.offset + data.page.returned_rows` 推进；复查 `meta.retrieved_at` 与 `meta.cache` 后说明数据新鲜度。
4. 查看 `quality` 与 `data.type`；区分表格、时间序列、对象、列表和文档引用。检查分页元信息，预览不是全集；做排名、合计前需翻页或缩小上游范围，不能拿截断的一页代替全集。文档引用走 research-document-workflow。
5. 复核财年及报告期、公告日和交易日、累计和单季、合并和母公司、原值和重述、币种及单位。行情明确不复权、前复权或后复权，不能混算。未知单位或口径明确标注，不作换算；null 或空结果不是零，调用失败也不是空结果。
6. 保留 `source` 与原始字段；回答引用本轮工具实际提供的 Evidence ID，说明日期、口径和数据缺口，同名指标不能跨接口直接拼接。没有可核实结果应如实说明；若中台工具不可用，使用当前 Agent 实际可用的经授权数据工具或列出缺口。

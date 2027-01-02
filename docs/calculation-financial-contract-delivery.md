# 高频财报计算凭证契约修复

基线：main df4051e90c4233ade8d753e6748a4db2f06c48d1（PR #63 已合并）。本次不修改 Agent Loop、证据 ID、数据持久化/事务、Guard 规则、数据库表或原始 AKShare 返回；不合并、不部署。

## 1. 根因

本地真实用户审计中 calculate_evidence 29 次、8 个 Run，均 CALCULATION_INVALID。旧版 27 次在最后一版 Fact 解析器离线重放为 21 次找不到/不能唯一定位原子事实及 6 次报告期选择器格式错误；该重放不等于所有历史版本实际异常文本。当前 Evidence-only 版的 2 次由 stock_profit_sheet_by_report_em 的原始数据缺少 meta.numeric_schema 导致 source_contract_unavailable。单纯修正字段路径也失败。两条源证据具有合法报告期、证券代码、币种、原始列值及 source_row_index，却没有计算授权。另一个问题是模型直接填写原始列名，旧工具要求拼 data.rows. 前缀。

## 2. 实现

- 中台沿用既有六个经源页面单位/会计科目验证的金额字段，扩展 stock_profit_sheet_by_report_em / stock_profit_sheet_by_quarterly_em；不认证其他未核实列。API 参考文档记录 AKShare 1.21.1 固定源码 stock_three_report_em.py 三条调用链：同一 lrbAjaxNew，reported/annual 的 reportType=1，single_quarter 的 reportType=2；records 原样返回，官方金额显示按万/亿缩放，原始值为元。逐行校验主体代码及交易所、CNY、合法季度末、对应 REPORT_TYPE 和可选 REPORT_DATE_NAME；年度、累计、单季 scope 不混用。
- Agent 保持原始日期与 source_row_index；只把经认证的单季期末日期映射为 YYYYQn，允许原有同比/环比规则运行。
- calculate_evidence 的 field_path 可直接填原始列名；入口兼容旧 data.rows. 前缀，统一为既有 canonical path。不接受任意路径表达式、模型自报数值、跨 Run Evidence、未授权字段、派生凭证输入；Receipt v2 及历史独立复算保持兼容。
- AgentScope 现有 CalculationAvailabilityMiddleware 在实际模型调用前，缺少两个可核验数值单元格或 retry 已阻断时暂时隐去 calculate_evidence schema；本轮出现合格来源后恢复，其他工具不受影响。工具入口仍拒绝无授权的陈旧/直接请求。

## 3. 真实失败数据只读重放

从本机历史 Evidence 读取两条原始财报投影；在内存中用新 numeric_schema 函数为原始投影增加契约，按 business_query_v1 重建响应，经真实 MCPGovernance、EvidenceCollector、calculate 及 verify_receipt（新隔离 Run）重放旧调用。保留源值、原始行号以及实际短列名参数；未修改原历史数据和数据库，也没有对模型请求。此为反事实离线重放，不冒充线上 LLM 或浏览器验收。

| 原始指标 | 2024Q1（source_row_index=10） | 2025Q1（source_row_index=6） | 修复后输出 | 凭证复算 |
| --- | ---: | ---: | ---: | --- |
| TOTAL_OPERATE_INCOME | 124944397000 元 | 170360448000 元 | 36.34900971% | 通过 |
| PARENT_NETPROFIT | 4568793000 元 | 9154985000 元 | 100.38082268% | 通过 |

使用固定表源的集成测试实际经过 DataService/AKShareProvider、业务查询、MCP Governance、EvidenceCollector 与计算函数，保留上述原始行号；还测试单季同比、相邻单季环比、历史凭证路径，以及主体/报告期/币种/标签不匹配和工具可用性。未预造 Receipt。

## 4. 测试

- 中台 numeric_schema 专项：39 passed。
- Agent 计算凭证、Evidence-only DSH、计算 Guard：67 passed。
- 真实历史失败参数重放：2/2 成功，2/2 独立复算通过。
- Windows + 隔离 PostgreSQL 16 全量回归：Agent/API/Eval/Trace 1,317 passed（1 warning，142.05s），金融数据中台 1,697 passed（35.69s），合计 3,014 passed。Skill 文档索引及业务 manifest 生成检查均通过，41 MCP / 93 View / 392 底层接口台账未改变。隔离测试数据库已停止，线上服务未动。

## 5. 范围和已知限制

此次只扩展两类高频利润表的已核实六个金额列，不宣称所有 392 个底层接口或所有财务指标均可计算；未知单位/口径不猜测。没有增加业务语义验证、Fact 或 Claim、LLM 评审、网络计算、数据库迁移。历史失败证据不追溯修改。新 Run 获取的正确来源才可计算。模型是否主动选择计算工具依然需要真实前端验收；没有用真实外部 LLM 发送请求。

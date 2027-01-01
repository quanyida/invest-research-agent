# PR #62 真实前端失败修复与同题复测（2027-01-01）

原失败提交 74dc5ba；本次实际验收代码 3ec6ae6a48785d195cf80a4d5aa14030f9251ab3。不修改生产 DB、不合并、不部署。上轮报告/原始测试数据保留，以下为追加验收，不替换原有测试结论。

## 真实根因

首次前端问题：贵州茅台（600519）2024 年度归母净利润相比 2023 年度增长多少，列两年年报原始数值及来源，要求计算凭证、口径不明如实说明。真实取数走 stock_profit_sheet_by_yearly_em 和 financial indicators；年报数据虽然有原始 PARENT_NETPROFIT、CNY 和年报标签，但没有被 DSH 签发 numeric_schema；后者也没有相应可信契约。计算工具拒绝是正确的安全行为，问题在于缺少受信字段契约与重复尝试。首次 22 次 CALCULATION_INVALID，没有真实凭证，非计算公式错误。

## 两项修复

1. 实际核对锁定 AKShare 1.21.1 的 stock_profit_sheet_by_yearly_em 源码：lrbAjaxNew reportDateType=1、reportType=1，原始字段未缩放；东方财富[官方利润表模板](https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=SH600519)为六个明确列绑定会计指标，[公开 formatMoney 格式化库](https://emweb.securities.eastmoney.com/PC_HSF10/Content/js/lib/formatData.js?v=1.0.2.3052)按元除以 10^4/10^8/10^12 显示万/亿/万亿。不是凭金额大小猜单位。仅向匹配代码、市场、主体、CNY、年报及合法年末日期的投影签发六列（归母净利润、净利润、营业收入、营业总收入、营业利润、利润总额）。年度日期归一为 YYYY年；不能因 endpoint 名称推断其他口径。累计、报告期历史、单季及其他未明确单位源仍保守拒绝。累计增加到 5 个源接口、21 个明确字段绑定。
2. 保留 CALCULATION_INVALID 错误族与确定性核验；增加语义 reason / retryable，区分未知 Evidence、无契约、派生输入、无可信证明、路径及运算不匹配。没有足够受信原始输入立即阻断。若存在可核验字段，则提供真实引用并允许一次修正；两次连续校验失败后暂时不向本轮后续模型调用暴露该计算工具 schema。使用 AgentScope 2.0.12 原生 on_model_call；不是删除 Toolkit 中的工具。新受信证据恢复计算，成功重置错误计数，未认证证据不能解封；旧调用依旧被审计且不能绕过校验。不改变其他 MCP、模型、Claim Checker 校验规则或 Run 事务语义。

## 真实浏览器同题

真实模型 deepseek/deepseek-v4.1-flash-1214；独立 PostgreSQL、真实 API/Worker/Agent/MCP/AKShare、无 Mock。浏览器新会话输入完全相同的问题；正常完成并刷新历史（正文、原始来源和引用一致）。

| 参数 | 修复前 | 修复后 |
|---|---:|---:|
| LLM 调用 | 17 | 3 |
| Tool Call | 25 | 4 |
| 计算失败 | 22 | 0 |
| 成功计算凭证 | 0 | 2 |
| Token（实际 usage） | 593288 | 102946 |
| Agent 耗时 ms | 117141 | 29780 |
| 核验为 recomputed 的 Claim | 0 | 2 |
| 其他 unverified Claim | 21 | 13 |

两次为独立实际执行的单样本，不据此推断整体性能提升幅度。后一次两次 MCP 调用、两次确定性计算，均成功。年度源 E1-1 的原始字段路径 data.rows.PARENT_NETPROFIT、source_row_index 1（2024，86228146421.62 元）、2（2023，74734071550.75 元）供两次计算；E1-3 差额 11494074870.87 元，E1-4 同比 15.3799661%。两个正文独立结论均实际 recomputed。从已提交数据库经私有 read_run_evidence_for_replay 重读原始投影、已提交工具审计和凭证，两个 authorized_receipt 均验证 True；没有构造凭证或直接替换答案。

浏览器可展示两个真实来源和原始表格、凭证 UUID，刷新结果一致。现有 publicEvidence 前端筛选将派生计算证据排除在公开来源索引之外，所以 E1-3/E1-4 的正文计算引用未渲染为可点击来源。这是独立显示限制，并不影响已持久化凭证和后端 recomputed；本轮未扩大到前端派生证据展示。其余 13 个 Claim 包含复杂多值表格、复合句、非数据口径说明或未引用句，仍 unverified（9 个未核验数值）；总体 answer_quality 仍 unverified，未宣称整个回答全部核验通过。

## 测试

- 专项 Agent 82、DSH 18，100 项通过。覆盖真实样式年度源原始索引/主体/币种/报告期检查、未知源阻断、正确参数修复、不可恢复后 schema 暂时隐藏、未认证新证据不能解封、新受信证据恢复、跨 Run 隔离、原有安全校验。保留原有错误族与历史断言。
- Windows + 隔离 PostgreSQL 16 全量 Agent/API/Eval/Trace 1286，DSH 1548，共 **2834** 通过。两个生成契约检查 exit 0。没有更改离线评估金标，未重跑上一轮固定数据 19 条真实 LLM 评估（原报告仍保留）；本轮追加上述真实上游与前端同题测试。
- 未变更数据库结构、Evidence 引用协议、复制 Fact 体系、增加 LLM Judge、改业务 Loop 或调整原有安全校验。原运行 main 未部署新代码。

流水线及原始回答、独立复验摘要保存在本地隔离验收目录；不将用户账户、私有执行环境信息或原始模型轨迹提交到公共仓库。

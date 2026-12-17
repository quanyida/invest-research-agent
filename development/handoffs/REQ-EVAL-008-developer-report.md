# 开发交付报告 · 投研回答降级诊断与优化

- REQ-ID REQ-EVAL-008
- 开发分支 feature/REQ-EVAL-008
- Commit SHA 9afd34ccbfac61f8e2226a7ad7cc4ca8b81e7635

## 实现内容与修改文件

agentscope_runtime.py 在独立修订上下文保留前一条用户问题，显式展示原始证据编号。保留 80 字、引用与数值检查，区分修订不完整与校验失败，日志记录判定标志。context.py 调整财年取数和追问规则，移除误导性的超时结论。新增 test_raw_passthrough.py 用例、规格与需求台账条目。

## 数据库变更与架构决策

无迁移、接口或架构调整。使用本地 55434，已有 8000 服务。补启 8770 搜索，Worker 确认 MCP 连接，部分上游搜索仍报错。测试账户和会话留在开发库。停止本次启动的服务。

## 测试情况

python -m pytest -q tests/test_{verify,tool_runtime,agent_internal_api,raw_passthrough,answer_benchmark,judge_answer_eval,collect_answer_eval,answer_eval,evidence_ids,evidence_text,sse_evidence_payload,answer_format_prompt,markdown_answer_format}.py（展开文件列表）230 通过。

按 docs/Answer-Eval/benchmark.md 去掉 --only，超时 210 秒。中间版试跑与终版隔离。终版 .eval_data/REQ-EVAL-008/verified/frozen.jsonl 和 check.jsonl 共 60 题，无漏题。采集汇总已知 2,773,043 tokens，不含追问首轮、缺失及其他试跑。

| 首跑结果 | 题数 |
|---|---:|
| 正常返回且含证据 | 37 |
| 降级 | 21 |
| 模型请求 400 | 1 |
| 追问首轮降级中止 | 1 |

21 条降级中 8 条修订不完整，6 条证据校验失败，6 条无证据，1 条其他。独立 retry 目录保留 B41 恢复、B59 进入第二轮后降级，未替换首跑。

37 条正常返回中 19 条未找到指定数值单位组合，8 条数值不符，10 条命中待复核（B09、11、13、15、16、29、30、35、45、47）。B09、11、13、35 把工具日期当财年截止日，命中不能视作通过。

## 已知问题与风险

007 四道追问首跑均未正常返回。008 首跑 B57、58、60 完成两轮，B59 首轮降级。B57 金额等价但单位和截止日不符合题意。B58、60 分别给出 236.05、138.01 亿美元，与年报参考值 313.70、295.10 亿美元不符。四题均未通过筛查。搜索服务状态变化和模型随机性使两次结果不能直接归因为代码变更。

## 下一步建议

先核对财报数据接口的日期含义、年度累计和币种，缺少全年依据时禁止将单期值标为全年。对指定公报核验原始发布版本。保留独立的单位、方向和期间复核。

## 二轮验证 6d74352417b37e99650a843d2d91c8bf96e3aedb
新增统计局公报检索及财务口径校验，259 项测试通过。连续 60 题筛查 53 数值命中、6 拒答待复核、B50 缺值。最后调整后 API 离线的一轮无效，恢复后 B49–56 单独重跑 7 done，B50 degraded，B56 触发断言筛查，仍需处理。筛查不能等同语义通过。无数据库结构变更。

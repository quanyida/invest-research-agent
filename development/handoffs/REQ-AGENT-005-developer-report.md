# 开发交付报告 · 投研专业能力与执行质量优化

- **REQ-ID**　[REQ-AGENT-005](../../requirements/active/REQ-AGENT-005.md)
- **开发分支**　`feature/REQ-AGENT-005`
- **Commit SHA**　`129b646ea650e4d7120fd2f4e6ff9b38a57e1fe9`（交付代码及实测版本）
- **评测报告及台账**　`3e1b8c6ef870257efdefdb63b1cc85ba7149038a`
- **比较基点**　`de9d101dad4b2417d7e0633753d867df89a923e6`
- **开发状态**　DEV_DONE，待 WorkBuddy 独立验收。最后的交接提交仅更新本报告与需求状态。

## 实现内容

- A1 在 API、PG 任务、Worker、模型、检索、事件流和交付之间追踪丢失内容。修正工具前临时文字的可见性、取证状态提示和合法引用结束的误判。详见[技术报告](../../docs/Answer-Eval/Investment-Agent-Optimization-Report.md)。
- A2 保持原模型、题库、预算、量表与普通组实现。完成三轮各 48×2 真实采集，另有两轮 16×2 和两轮 20×2 复跑。第二轮全量一项空搜索使配对数为 47。两批凭据故障单独保存，不拼接入正式结果。
- A3 B/C 未查从 9 降至 3，A 无搜索。C 核心计算由 9 提至 16，14 题同时有网页。加入可选的终稿引文与指纹核对，独立列出[实证和计算复核](../../docs/Answer-Eval/optimization/Source-Audit.md)。
- A4 同轮 92.13 对 88.36，25 胜、11 平、12 负。逐题结果、成本与回放命令在[评估报告](../../docs/Answer-Eval/optimization/Evaluation.md)。

## 修改文件

| 文件 | 变更类型 | 说明 |
| --- | --- | --- |
| [agent_eval/README.md](../../agent_eval/README.md) | 修改 | 说明可选的最终计算复核 |
| [agent_eval/capability_report.py](../../agent_eval/capability_report.py) | 修改 | 核对复核标签、正文指纹与原答引文 |
| [agent_eval/test_capability.py](../../agent_eval/test_capability.py) | 修改 | 覆盖错误复核记录与分数不变性 |
| [development/handoffs/REQ-AGENT-005-developer-report.md](../../development/handoffs/REQ-AGENT-005-developer-report.md) | 新增 | 交付清单与风险 |
| [docs/Answer-Eval/Investment-Agent-Optimization-Report.md](../../docs/Answer-Eval/Investment-Agent-Optimization-Report.md) | 新增 | 技术分析与结论 |
| [docs/Answer-Eval/optimization/Evaluation.md](../../docs/Answer-Eval/optimization/Evaluation.md) | 新增 | 配对、成本、逐题与复现 |
| [docs/Answer-Eval/optimization/Regression.md](../../docs/Answer-Eval/optimization/Regression.md) | 新增 | 重复试验及专项回归 |
| [docs/Answer-Eval/optimization/Source-Audit.md](../../docs/Answer-Eval/optimization/Source-Audit.md) | 新增 | 原始披露及独立复算 |
| [docs/Answer-Eval/optimization/benchmark.jsonl](../../docs/Answer-Eval/optimization/benchmark.jsonl) | 新增 | 原有 60 题额外回归 |
| [docs/Answer-Eval/optimization/calculations-after.jsonl](../../docs/Answer-Eval/optimization/calculations-after.jsonl) | 新增 | 混合题复算、引文与指纹 |
| [docs/Answer-Eval/optimization/calculations-before.jsonl](../../docs/Answer-Eval/optimization/calculations-before.jsonl) | 新增 | 混合题复算、引文与指纹 |
| [docs/Answer-Eval/optimization/calculations-iteration-1.jsonl](../../docs/Answer-Eval/optimization/calculations-iteration-1.jsonl) | 新增 | 混合题复算、引文与指纹 |
| [docs/Answer-Eval/optimization/calculations-iteration-2.jsonl](../../docs/Answer-Eval/optimization/calculations-iteration-2.jsonl) | 新增 | 混合题复算、引文与指纹 |
| [docs/Answer-Eval/optimization/controls.jsonl](../../docs/Answer-Eval/optimization/controls.jsonl) | 新增 | 题库外合成任务和回答 |
| [docs/Answer-Eval/optimization/deep.jsonl](../../docs/Answer-Eval/optimization/deep.jsonl) | 新增 | 深研正文链路与关键数字 |
| [docs/Answer-Eval/optimization/execution.jsonl](../../docs/Answer-Eval/optimization/execution.jsonl) | 新增 | 四轮事件与交付核对 |
| [docs/Answer-Eval/optimization/iteration-1.jsonl](../../docs/Answer-Eval/optimization/iteration-1.jsonl) | 新增 | 迭代版配对结果 |
| [docs/Answer-Eval/optimization/iteration-2.jsonl](../../docs/Answer-Eval/optimization/iteration-2.jsonl) | 新增 | 迭代版配对结果 |
| [docs/Answer-Eval/optimization/memory.jsonl](../../docs/Answer-Eval/optimization/memory.jsonl) | 新增 | 记忆检查与跟踪摘要 |
| [docs/Answer-Eval/optimization/pairs.jsonl](../../docs/Answer-Eval/optimization/pairs.jsonl) | 新增 | 交付版配对结果 |
| [docs/Answer-Eval/optimization/repeats.jsonl](../../docs/Answer-Eval/optimization/repeats.jsonl) | 新增 | 四批重复采样 |
| [docs/Answer-Eval/optimization/trials.jsonl](../../docs/Answer-Eval/optimization/trials.jsonl) | 新增 | 开发探针与中断批次 |
| [requirements/active/REQ-AGENT-005.md](../../requirements/active/REQ-AGENT-005.md) | 新增 | 登记需求、范围与验收 |
| [requirements/backlog.md](../../requirements/backlog.md) | 修改 | 登记及同步开发状态 |
| [services/agent-service/agent_service/agents/agentscope_runtime.py](../../services/agent-service/agent_service/agents/agentscope_runtime.py) | 修改 | 接入模型调用中间件 |
| [services/agent-service/agent_service/agents/answer_guard.py](../../services/agent-service/agent_service/agents/answer_guard.py) | 修改 | 检索声明、数值提示与引用结束处理 |
| [services/agent-service/agent_service/agents/context.py](../../services/agent-service/agent_service/agents/context.py) | 修改 | 事实、假设、期间与证据要求 |
| [services/agent-service/agent_service/agents/turn_delivery.py](../../services/agent-service/agent_service/agents/turn_delivery.py) | 新增 | 隔离临时草稿并按工具状态提醒交付 |
| [skills/web-search/SKILL.md](../../skills/web-search/SKILL.md) | 修改 | 公开检索和原始文件核对说明 |
| [tests/test_execution_quality.py](../../tests/test_execution_quality.py) | 新增 | 执行机制与守卫回归 |

## 数据库变更

无表结构、迁移或回滚脚本。真实测试写入本地隔离账号与任务。原始归档和凭据未提交到 Git。临时测试进程已停止，已有数据库保持运行。

## 架构决策

沿用现有中间件、工具、HTTP 契约及 Eval 扩展点。没有新增数据源、服务、依赖、一级 Eval 或额外模型阶段。部署回退可使用比较基点的 Agent 服务与同版 Skill，避免同时运行两个版本的 Worker。

## 测试情况

```powershell
$p = ".venv/Scripts/python.exe"
& $p -m pytest -q tests/test_execution_quality.py tests/test_answer_display.py tests/test_raw_citations.py tests/test_raw_passthrough.py tests/test_verify.py tests/test_markdown_answer_format.py agent_eval/test_capability.py tests/test_answer_format_prompt.py
& $p -m pytest -q tests agent_eval
```

定向 105 项、全量 788 项通过。末次核查中 Windows 默认 pytest 临时目录拒绝访问，一次定向运行有 104 项通过和 1 项初始化错误。改用独立临时目录后定向 105 通过。全量第一次重检时，较长的临时路径使跟踪文件名达到约 268 字符，隔离测试读到空记录。改短目录后单测通过，全量 788 通过、1 条弃用警告、31.21 秒。复现时追加 `--basetemp (".eval_data/t" + [guid]::NewGuid().ToString("N").Substring(0,7)) -o cache_dir=.eval_data/REQ-AGENT-005/pytest_local_cache`，确保使用新目录。未修改权限或降低断言。四组公开台账均通过 capability_report 校验，交付版另按本地终稿复核引文。三批全量与 60 题附加评测的逐题评分回放均一致。完整命令、复测与中断记录见[回归报告](../../docs/Answer-Eval/optimization/Regression.md)。

## 已知问题

纯联网组仍落后 1.30 分。交付版 B16、C05、C09 未查。B04 财季、B09 报表行和深研分部数仍有错。附加 Answer Benchmark v1 仅 38/60 命中规则，综合 6/60 通过，旧归档工具不同。自然记忆更新后可能复述旧代号，显式预置案例通过但注入检查为零，默认两项检查数据不足。

## 风险

检索和耗时增加，同源裁判可能漏判。大部分实证只获得摘要，来源编号有效并不保证原表支持断言。单次对照及开发中重复使用的题目不足以代表线上泛化。

## 下一步建议

WorkBuddy 优先复查跨期、相邻列、政策终裁、单位和检索后算项，验证用户禁网及纯题设路径。对自然更新、注入和跨账号隔离单独验收。验收时使用独立输出目录，按提交版本和台账指纹区分历史回放与全新采集。

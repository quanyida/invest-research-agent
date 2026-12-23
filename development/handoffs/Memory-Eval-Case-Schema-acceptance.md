# Memory Eval Case Schema 迁移验收

基线：main 5a032084056ec42f1f886fadf6692fc2eeb1b3ac（已合 PR #18）。
开发：Windows 本地独立 worktree，分支 feature/memory-eval-case-schema。
原项目目录的未提交改动未移动、覆盖或暂存。

## 输入和职责分离

所有长期记忆的可执行输入都是 core.TestCase：id、version、domain、mode、metadata、
rubric_ref、steps。Step.input 交给 Collector，expectations.answer / expectations.process
只说明应当观测到什么；Rubric 决定目标字段、Evaluator、权重及必过条件。
几个 suite 的输入内容不同，不为复用而引入统一的业务动作模型。

- Main：旧 main/memory_eval_cases_v1.jsonl → main/cases.jsonl。
  对话原文、角色、时间原样放在 metadata.transcript；user_id 转为评测内部 fixture_actor。
  期望写入和动作按原轮次绑定 process.write，probe 转 process.search；原 drops 和评分标签
  保存在 metadata.annotations，不添加原先没有的检查。memory_calibration.json 未修改。
- Special：旧 main/{seeded,memory}.jsonl → special/{seeded,memory}.jsonl。
  当前值、旧值排除、写入动作及用户隔离均保留，原内联规格抽到 memory-smoke.json Rubric。
- Trace：原有 trace.jsonl 和 memory_trace.jsonl 是同一个场景的两种定义。
  合成 trace/cases.jsonl，用已有 memory-trace Rubric；other 的第 4 步将旧检查 ID assembly
  规范为 assembly_private，该步配置和计分不变。写入、召回、注入、打包、过期与隔离检查全部保留。
- 标准加载及历史导入：memory/cases.py、historical.py、paths.py，更新
  memory/{v3,review,domain,evaluation,__main__,__init__}.py 和通用 CLI。
  新运行默认只读新格式；旧路径仍可定位新版用例，旧采集仍可显式导入，
  已保存运行目录内的历史用例按原格式读，不就地重写。
- 更新 README、manifest、Special 说明和回归测试。没有改动 Answer Eval、会话摘要算法、
  产品服务、数据库定义或记忆生命周期。

## 冻结评分对照

对比每题的检查、有效配置、状态和分数，再比汇总。Main 的 45 例、49 探针、
80 条原始消息和 16 条丢弃标签完整保留。S1–S8 数量依次为 5、5、8、8、5、5、5、4。
测试从新版反向构造旧输入，校验旧版全部 45 条源用例的语义 SHA-256。
Main 使用同一份本地真实历史归档 REQ-EVAL-013/states1，两个评分报告均逐字节一致。
Seeded 和 Trace 使用原冻结运行目录中的观察，Trace 对照只归一上述检查 ID。
Natural 检查也使用原冻结运行对照，保留未采集项。

| 冻结集 | 可评分数 / 总检查 | 改前 → 改后 |
|---|---:|---|
| Main 原标准 | 104/104 | 27 通过、18 失败 → 同结果 |
| Main 校准标准 | 215/215 | 42 通过、3 失败 → 同结果 |
| Seeded（REQ-EVAL-009） | 9/9 | 93.75，1 通过 → 同结果 |
| Natural（REQ-AGENT-005） | 3/5 | 50.00，1 失败 → 同结果 |
| Trace（REQ-EVAL-012） | 12/12 | 83.33，1 失败 → 同结果 |

Main 原版 SHA-256：a76a591f7d13a8dcc3d4fb0d8fd5ccfac3c367d816fe37117d68ae823b2ca389。
Main 校准版 SHA-256：48ab3cc70cf5c97f7980fbc39847a1050dc335d15675e003e6e2027f3a21c686。

## 真实服务与回归

- Seeded：使用本地临时 PostgreSQL、真实 API/Agent/Worker/Memory V3 和项目配置的模型、
  embedding。7/9 项可评估且均通过，包括 insert、supersede、当前值召回、旧值排除和隔离。
  原 Seeded 用例没有启用全文采集器；两处 memory.context.text 显示 N/A，整例未知。
- Trace 初次：11/12 项可评估且均通过；首轮 memory_extract 请求遇到 httpx.ReadError，
  作业在采集窗内仍 pending，首轮写入 N/A，整例未知。第二轮写入、召回与实际注入、
  隔离都取得观测。测试另有“观测缺失”和“已测为空”的对照以及泄漏负例。
- Trace 复跑：12/12 项均取得真实观测，6 项通过、6 项失败，整例失败（54.17）。
  第一轮写入和跨用户隔离通过；第二轮真实 supersede 只存“投资风格明确更改为进取型”，
  漏掉新策略代号赤松829。后续 code、injected、recall、assembly 未命中新值，
  stale 同时检测到旧值。没有降低阈值或改变 Gold。这是自然对话抽取及上下文质量问题，
  不作为本次输入迁移修复；同一冻结观测的新旧评分完全一致。
- 全量：在临时 PostgreSQL 启用 opt-in 集成测试之后，856 通过、0 跳过；Answer Eval 专项 99 通过。
- T01–T09 没有可完整复跑的统一资产，未伪造可执行 Case。逐项缺口见 Special 的 scenarios.md。
  历史归档里的失败仍如实保留。原隔离 smoke 的 other 同时更换用户和租户，不能证明同租户的隔离矩阵。

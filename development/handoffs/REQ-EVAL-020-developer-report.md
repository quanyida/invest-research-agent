# 开发交付报告 · 统一投研评估体系

- REQ-ID 为 [REQ-EVAL-020](../../requirements/active/REQ-EVAL-020.md)，分支为 feature/REQ-EVAL-020。
- 开发 Commit SHA 为 f1ee2acd33309d44447c031a500bbecb232e1f0a，基线为 origin/main 的 957dbf615cc6b8006e4cd64e88a83f043e3a26b2。
- 可用 `git diff 957dbf6..f1ee2ac -- agent_eval requirements` 复核。

## 实现内容与架构决策

旧投研包同时注册两组评分器。历史 Tool Usage 用例没有 domain，V2 专用脚本生成判决后再调用通用 score，报告标题没有区分业务目标。V2 跨场景汇总还单独计算通过率和覆盖率。

```text
投研 CLI   collect / run / score → compare / report
  ├─ memory_eval/  主测、专项、V3、四层记忆与隔离
  └─ answer_eval/  最终回答、证据、工具过程、投研判决
          ↓ 两者共用
Case → Collector / RuntimeAdapter → Observation
     → DomainPack 注册表 + Rubric → Assessment → JSONL / JSON / Markdown
```

显式选择 --eval memory 或 --eval answer，采集清单记录选择，重评继承并拒绝冲突。run 和 score 在输出根目录下按业务建报告目录。旧采集不带标记时仍可显式指定，未指定沿用原路径。报告展示组件，跨场景统计复用 Core 的同一汇总函数。无 Core 接口或生产架构决策变更。

### 模块归属与调整

| 模块 | 输入、输出与调用 | 归属及处置 |
|---|---|---|
| __main__.py、domains.py | CLI、用例和缓存 → 选包、校验、采集、评分、报告 | 两类共用，增加业务选择和报告标识 |
| core/、rubric.py、extensions.py | Case、Observation、规则 → 绑定、注册、合成结果 | 通用，抽取汇总、支持可选标题和组件名，保留 DomainPack |
| adapters.py、collectors.py、live.py、api.py | 离线、HTTP、轨迹或会话数据 → 标准观测 | 共用，保留投影和服务边界 |
| memory.py、capture.py、trace.py | 旧题、写入、检索和上下文事件 → 观测与检查 | Memory，保留主测、跨用户和主体隔离、污染及使用探针 |
| memory_v3.py、memory_review.py | 专用库、抽取、独立检索和组装记录 → V1/V2 Assessment | Memory，保留版本、归属及生命周期校准，增加报告标记 |
| reference.py、judge.py | 参考答案、证据、判决 → benchmark / six | Answer，沿用数值、引用、六维与必过规则 |
| tool_usage.py | tool_decisions → 指标分或无分状态 | Answer 过程组件，归一轨迹可从已有工具记录补投影 |
| investment.py | 冻结回答、参考、模型 → 原版 judge 判决缓存 | Answer 可选组件，专用助手转交统一 score |
| investment_report.py、investment_audit.py | 场景报告 → 固定队列统计、历史核验 | Answer，汇总兼读旧 score/，审计只服务原归档 |
| cases/、rubrics/ | 期望和指标绑定 → 评分计划 | 原样保留，过程题可独立选用 |

Answer 允许同一步声明 answer 和 process，按规则分配阈值、权重和必过项。--reviews 回放 six，--verdicts 回放投研 V2。已有观测不改写，换规则可用 expectation_ref 增加指标。缺判决不补零，黑盒缺过程标 N/A，白盒缺轨迹记采集缺失。只有明确要求工具的专项才检查工具选择。具体命令见 [README](../../agent_eval/README.md)。

## 修改文件

- 新增 agent_eval/test_business.py、requirements/active/REQ-EVAL-020.md 和本报告。
- 修改 requirements/backlog.md 及 agent_eval 下 README.md、__main__.py、domains.py、core/assessment.py、core/report.py、investment.py、investment_report.py、memory_review.py。
- 无文件迁移、删除或数据库变更。

## 测试情况

Python 3.12.12。基线系统临时目录拒绝访问，改用项目内独立 --basetemp 后原 198 项通过。新增 7 项定向测试全部通过。执行 `python -m pytest agent_eval -p no:cacheprovider -q --basetemp=.eval_data/REQ-EVAL-020/final-tmp`，205 项全通过，含 -I -S 电商隔离运行、双规则、HTTP 回环及历史协议。pytest-asyncio 提示未配置默认事件循环范围。git diff --check 通过。

重用 [019 的冻结来源及口径](REQ-EVAL-019-developer-report.md)，修改前先生成 main 汇总，再分别用兼容模式和显式业务选择执行 score，V3 走原 replay。逐项比对 ID、顺序、分数、阈值、权重、必过结果、理由、规则、通过率和覆盖率。26 组共 455 次案例评估、1,232 个检查、1,119 个有分。三份 totals.json 逐字节相同，SHA-256 均为 5ae7497ee14bbcb2af1268e2dbb67de593e37e810a57203cf792918b311b705f。

| 冻结队列 | main 分数 | 新入口分数 |
|---|---:|---:|
| Memory 45 例旧版 / 过程 | 46.85 / 46.85 | 46.85 / 46.85 |
| 自然 / 预置 / 轨迹内联 / 轨迹外置 / 路由 | 50 / 93.75 / 83.33 / 83.33 / 100 | 50 / 93.75 / 83.33 / 83.33 / 100 |
| V3 主测 V1 / V2 | 83.15 / 98.89 | 83.15 / 98.89 |
| V3 合并重试 V1 / V2 | 83.15 / 100 | 83.15 / 100 |
| 回答双例 / 调权 / 60 题筛查 | 96.875 / 98.75 / 98.33 | 96.875 / 98.75 / 98.33 |
| 投研 V2 十场景固定 100 题 | 55.29 | 55.29 |
| 工具原集 / 回归集 | 97.40 / 88.54 | 97.40 / 88.54 |

## 已知问题与独立验收

- 固定投研队列 40 通过、52 失败、8 未知，历史审计 60 个未通过 ID 一致。60 题筛查缺 60 个六维判决，45 个旧探针缺回答。无分项仍保留。
- 工具两组为固定合成调用记录，含真实空列表反例。原始冻结内容和本机回放脚本位于 .eval_data/，未提交用户数据。
- 仓库中的 T01–T09 专项历史记录和四层记忆代码未改动。本次验证冻结回放及模块测试，未重新执行在线专项、数据库故障注入或付费裁判。WorkBuddy 可按开发 SHA 复核历史案例、白盒缺轨迹及隔离边界。

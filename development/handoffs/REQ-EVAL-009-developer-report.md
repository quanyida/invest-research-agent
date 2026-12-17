# REQ-EVAL-009 通用 Agent Eval 开发报告

- 分支 feature/REQ-EVAL-009，基于 008 的 02e7116，未合并 main
- Commit SHA `dee858ca69968801665b64c235c60a3469caab08`

## 实现与修改文件

新增 agent_eval/ 独立核心、CLI、领域适配器、示例和操作手册，新增 tests/test_agent_eval.py 和需求规格，登记 backlog。修改 collect_answer_eval.py，按需读取 SSE 记忆事件。用户批准的方案采用文件快照、离线重评、独立插件和两领域接入，保留原入口。无数据库结构或线上服务协议变更。

## 测试与验收

项目虚拟环境执行 python -m pytest -q tests/test_agent_eval.py，再联合 test_stats_bulletin、test_fiscal、test_verify、test_tool_runtime、test_agent_internal_api、test_raw_passthrough、test_answer_benchmark、test_judge_answer_eval、test_collect_answer_eval、test_answer_eval、test_evidence_ids、test_evidence_text、test_sse_evidence_payload、test_answer_format_prompt、test_markdown_answer_format，275 项通过。含忠实复述错误证据得 99 分仍被否决的反例。

本地 .eval_data/REQ-EVAL-009/ 下的报告与原始观测不提交。对 answers、seeded、live 分别重评，前后观测 SHA-256 一致。关闭服务后 verified 和 verified-legacy 再次复现离线结果。

| 数据 | 默认 | sensitivity-v2 | 解释 |
|---|---|---|---|
| answers B01–02 | 96.875，1/2 通过 | 98.75，1/2 通过 | 旧六维均分 93.75，增加参考命中项后均分提高。B02 原句无法定位，仍否决 |
| final-answer 新采集 | 100，2/2 通过 | 未跑 | 本地 API 与 qwen3.6-flash 在线链路冒烟，不能外推至 60 题 |
| live 多会话 | 50，失败 | 50，失败 | 两轮自然写入请求均降级，未召回更新，隔离检查通过 |
| seeded 显式写入 | 93.75，通过 | 93.75，失败 | insert、supersede、独立检索、新回答与跨账号隔离命中，SSE 注入未命中，第二方案指定必过 |
| verified-legacy | 45 个无法判定 | 未跑 | 104/149 项可评。旧版检索通过率 55.1% 仅衡量探针，未采集最终回答，待补 ID 见 report.json 的 pending |

## 已知问题与后续

首轮隔离词“进取”可能出现在通用选项中，已换独有代号并重新采集。显式写入是对照实验，不能证明自然写入成功。还需分别定位聊天写入降级与上下文注入缺失，隔离仅覆盖不同租户账号。008 的 B50 降级及 B56 公式百分号误报单独跟踪。真实跑测仅限本地开发数据库，保留测试账号与观测用于回放。

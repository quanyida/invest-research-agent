# 开发交付报告 · 采集器插件与真实记忆链路

- REQ-ID 为 REQ-EVAL-011
- 开发分支为 feature/REQ-EVAL-011
- Commit SHA 为 adfb0c5f57caa613a6cc9db6b3f60e8884f45fdb

## 实现内容与修改文件

| 文件 | 变更 | 验收内容 |
|---|---|---|
| agent_eval/collectors.py、__main__.py、domains.py、live.py | 新增及修改 | 按输入选择 agent、research、memory 和自定义插件。真实聊天钩子与离线投影分离 |
| agent_eval/api.py、capture.py、trace.py | 修改及新增 | 只读核对抽取任务与条目。跟踪 L4 候选、组装、注入和主动 MCP 召回，独立探针单列 |
| agent_eval/test_collectors.py、trace.jsonl、README.md | 新增及修改 | 插件、隔离、缺失与空值、回放、自然写入场景和运行方式 |
| requirements/backlog.md、active/REQ-EVAL-011.md | 修改及新增 | 登记及验收范围 |

## 数据库变更与架构决策

无表结构变更。按用户要求在 agent_eval 内扩展采集器。跟踪进程只在本地评测启用，普通启动方式不变。真实对话产生合成账号和评测数据，使用本机 55434。未修改服务代码、配置或对外协议。

## 测试情况

- 执行 `python -m pytest -q agent_eval` 及 memory_l4、stats_bulletin、fiscal、verify、tool_runtime、agent_internal_api、raw_passthrough、evidence_ids、evidence_text、sse_evidence_payload、answer_format_prompt、markdown_answer_format 共 12 个相关回归模块，合计 251 项通过。
- 按 README 运行 trace.jsonl。本地 .eval_data/REQ-EVAL-011/final 下有原始观测与评分。4 步抽取任务均完成，L4 组装正文与注入 memory_text 逐步一致。跨账号同时跨租户的 4 项检查通过。主动 memory_search 在第 4 步返回空列表。独立快速路径冒烟在子进程开启 FAST_PATH_ENABLED，记录到 _answer_messages 的空记忆段。
- 自然场景覆盖 12/12，得分 83.33，必选项失败。离线 score 重放到 replay，除报告 ID、时间外完全相同。关闭临时进程后本机数据库继续运行。

## 已知问题与下一步建议

本次实测两次写入分别使用 risk 和 risk_tolerance，均为 insert。第 3 步同时召回并注入新旧策略，回答降级，当前偏好、代号、召回和排除旧值四项失败。建议单独排查画像维度归一与无外部证据时的记忆回答逻辑。保留原始断言。

## 风险

本地钩子依赖服务和 MCP SDK 方法签名。跟踪需要共享目录，未跟踪时缺失信号不可评估。仅用合成数据，避免保留中断后的明文片段。未覆盖同租户多用户隔离。

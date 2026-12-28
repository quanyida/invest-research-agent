# REQ-AGENT-031：真实 Agent 自证端到端评估

状态：DEV_DONE

基线 118776c，包含 PR #43、#44、#45。复用 agent_eval 的 JSONL、LiveCollector、EvaluatorRegistry、assess 和报告。固定原始证据由专用评估工具提供，真实 AgentScope 和 .env 模型负责选择工具、计算、组织回答和引用。使用隔离 PostgreSQL 与生产终态事务；语义 Judge 单列，禁止冲淡规则断言。

覆盖 S01–S12，分别冻结模型常规行为、故障注入、历史复算和 Worker fencing。保存逐题输出和中间数据，报告实际成功率/分母、用量和耗时，不把故障注入的产出当模型准确率。开发前分析、三题冒烟、针对根因的窄改动、完整评估和 PR。无新增表、不自动合并部署。

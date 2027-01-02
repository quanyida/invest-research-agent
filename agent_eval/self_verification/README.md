# 自证端到端评估（REQ-AGENT-031）

用现有 Agent Eval 的 Case → LiveCollector → 规则评分 → 报告。不需要运行生产服务。每个请求只给真实 AgentScope 一道问题及一个固定夹具工具，计算工具沿用部署注册表和生产实现；线上数学 Guard 的 calculation_checks 随 observation 保存。离线使用原 Claim Binding / Checker 对捕获的回答与证据重建严格诊断和原字段，金标和判分条件不传给模型。固定数据是虚构财务事实，不代表实际股票。只在明确指定的隔离 PostgreSQL 上运行。

## 运行

先用项目 bootstrap_db.py 初始化一个全新、仅监听 127.0.0.1 的测试 PostgreSQL 集群，设置 AGENT_DATABASE_URL 和 API_DATABASE_URL 指向该集群。保持生产和正在使用的本地服务不变。将两个服务包加入 PYTHONPATH。使用项目原 .env 的模型配置，不把凭证或 .env 内容写入报告。

    python -m agent_eval.self_verification --env-file PATH_TO_PROJECT_ENV --isolated-port 55485 --revision COMMIT_SHA --select S01-sum,S02-qoq,S12-fact --out .eval_data/self-verification-smoke
    python -m agent_eval.self_verification --env-file PATH_TO_PROJECT_ENV --isolated-port 55485 --revision COMMIT_SHA --judge --out .eval_data/self-verification-full
    python -m agent_eval.self_verification --frozen .eval_data/self-verification-full/observations.jsonl --revision COMMIT_SHA --out .eval_data/self-verification-rescore

输出目录必须不存在。每道题结束即冻结 observation，保留回答、绑定、证据、工具调用与审计、凭证、核验、事件、用量和历史读回。 --judge 另存语义判决；其分数不能改变规则通过与否。夹具可重复，真实模型有随机性；小样结果不代表普遍正确率。

真实模型的常规题、注入题、Worker fencing 题单列。注入在真实计算凭证产生之后，在真实 Guard 入参处改变单一变量，并同时评估线上计算诊断与离线严格诊断。原模型回答与注入前凭证都保留，不能把注入后的答复当模型表现。历史核验走 Agent DB 的租户隔离读取与 API Evidence 序列化，再在新的索引上下文复算；并未测试网络传输或打开浏览器。

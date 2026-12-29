# REQ-AGENT-037：投研 Agent 金融数据中台 MVP

## 目标
独立运行的本地只读中台，通过固定 AKShare 官方股票目录提供可发现的接口调用、统一数据返回、缓存、文档发现与读取。接入使用已有 AgentScope MCP/Skill 机制，默认关闭。

## 验收
- 固定官方 Git SHA；完全遍历 `docs/data/stock`，逐函数记录来源、输入、输出、文件语义、可调用状态及独立测试。实测、空结果、上游失败与本地契约测试分别计数。
- 完整数据在下游分页之前缓存；保留原字段、置信口径和缺失值。文件只能由可信发现引用下载，校验、持久化、去重，支持 PDF/Excel 及保留原位置的 grep/read。
- 两个按需加载的中文工作流 Skill；原有 Agent Loop、EvidenceCollector、Claim Checker、Calculation Receipt 及数据库事务不变。
- 同一个 PR 交付，不自动上线、合并或部署。

## 变更历史
- v1：固定 AKShare 股票目录范围与本地独立服务边界。
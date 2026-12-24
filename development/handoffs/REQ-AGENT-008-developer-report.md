# REQ-AGENT-008 开发交接：固定工具和工作流 Skill 解耦

- 分支：feature/REQ-AGENT-008
- 实现 Commit SHA：36b767c5f56f06656c96e043e8083d73ba1d21db
- 基线：main ab8d81b，包含会话历史 v2 和普通聊天 ReAct 上限调整。

## 实现

- 固定声明迁到 tool_configs/，由 packages/local_tools.py 独立发现；复用既有 FunctionTool 运行、权限和审计。会话历史仍由原本地工具包装器处理，保持租户/用户/会话范围绑定。
- ToolGuidanceMiddleware 将与实际可用工具对应的取数规则追加到 system。网页优先找原文；历史和公开事实分开；财务数据区分累计与单季，不覆盖题设。
- skills/ 只放工作流说明。使用 AgentScope 原生 Skill 阅读器，首轮只给简介，正文在阅读工具结果中出现，工具列表不因此改变。
- AKShare sidecar 可选，复用原试验分支的只读取数，不默认启用。自定义 HTTP 声明迁移、部署及回退见 ../../docs/http-skills.md。
- 无数据库或既有数据生命周期改动。

## 验证

Windows 本地全量 pytest：879 通过、2 跳过。验证真实 AgentScope 首轮消息/工具 schema 组装、Skill 开关隔离、按需读取正文、HTTP 工具权限与审计、原始历史、AKShare 报告期与口径选择。未调用付费模型或重跑 CFQA；不将注册与取数回归等同于回答质量改善。

## 下一步

评审后，使用真实模型复跑同一批 CFQA 作为提示词行为验收，单独记录数据源和引用质量。AKShare 公共数据授权、生产可用性与 CI/部署未在本次验收。

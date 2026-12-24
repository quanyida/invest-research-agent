# REQ-AGENT-008：固定工具与工作流 Skill 解耦

- 版本 v1.0，状态 DEV_DONE。
- 固定工具（网页、会话历史、长期记忆、可选 AKShare）不从 Skill 目录注册；关闭工作流不关闭固定工具。
- 取数规则由 Middleware 追加到 system，只引用实际可用且获准读取的工具。
- 工作流 Skill 仅露出简介；用内置 Skill 查看器时才把正文返回给模型。
- 保留原工具 schema、只读权限、连接白名单、请求审计、会话身份和报告期校验；不改数据库和基准测试 Gold。
- 验收：对比真实 AgentScope 组装的首轮 messages/tools、验证按需读正文、验证 HTTP 和原始历史回归、AKShare 未配置不出现。
- 升级与回退见 ../../docs/http-skills.md；交接见 ../../development/handoffs/REQ-AGENT-008-developer-report.md。

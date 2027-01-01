# PR #61 文档 MCP 取证契约补充（2027-01-01）

## 真实问题与范围

当前基线 b9f8df972e9dd498c4e0070f4365bad83092f896。真实 Trace 8caab9997ea9f0c8eaaef3ed28121ce2（安克创新，后续具身智能问题）有 13 次 LLM、23 次工具调用；成功 search/download/grep 后未执行 read_document。最终只持久化 E2-3、E2-6 两条结构化证据，正文使用未注册的 D1-p41 等文档引用。原始研报 SHA 对应 69 页，不能把搜索命中等同原文取证。旧 Skill 的正文必须经 AgentScope Skill Tool 读取；此 Trace 无 Skill 调用。此次仅修复工具层的指引/返回契约，**不调整系统提示词、Skill、Guard、EvidenceCollector、Agent Loop 或引用格式**。

## 变更

- app/server.py：四个文档 MCP Tool Description 直接明确搜索、下载、定位与原文取证之间的边界；grep 明确必须读取相关原文才可引用。
- app/documents.py：grep_document 保持现有匹配片段、分页截断、位置及文档元数据，增加 result_type=search_matches、citation_eligible=false、next_actions。对实际返回的每个不同 position 提供精确 read_document 参数；不擅自选页或自动执行。同一位置去重、零命中为空；PDF 用原页对应 position，XLSX 用跨工作表非空行 position 而非 sheet row。为避免中台耦合具体 Agent SDK，工具名是服务原名 read_document，AgentScope 的客户端命名空间仍为 mcp__investment_data__。
- read_document 保留原有数据 envelope、原始定位与 EvidenceCollector 发放真实 Run 内 Evidence ID 的机制；未改变下载、解析、缓存或证据校验。
- api-reference.md 更新契约说明。旧测试及开发报告保留，补充 3 项中台和 1 项 Agent 测试。

## 验证

- PDF/XLSX 与真实 MCP HTTP 专项：19 passed；MCP list_tools 验证四个 Description，真实本地 PDF download→grep→按 next_actions 调用 read 的链路符合原文件第 2 页。
- 新增去重、限量及零匹配、跨工作表位置映射。AgentScope 原生 MCP 传递回归：grep 保留指引且不产 Evidence，read 后产生真实 Evidence/页码链接；该专项使用固定 MCP 响应，不替代真实 HTTP 测试。
- Windows + 隔离 PostgreSQL 16 完整回归：Agent/API/Eval/Trace 1265 passed（1 条历史依赖警告）；金融中台 1530 passed；合计 2795 passed。
- 技能文档检查通过（9 skills / 93 scripts）；目录生成检查通过（41 MCP / 93 typed views / 392/392 raw adapters）。保持 41 工具及原有 API 形态。
- 本轮未重新消耗真实 LLM 做前后对照。该工具契约为模型提供完整指导，并非强制工作流；还不能宣称每次模型必然调用 read_document，非法 D1 引用的 Guard 兜底不属于本次调整。PR 保持 Draft，不合并、不修改当前运行版本。

# 开发交付报告 · 声明式 HTTP Skill

- REQ-ID 为 REQ-AGENT-001，状态 DEV_DONE，待独立测试。
- 开发分支为 feature/REQ-AGENT-001，基线 ba0275b727234e123bb43278d952d237170fa4f1。
- 代码 Commit SHA 为 8af6dd258469b648c4e56c6f1dba9d70e21efb13。报告另行提交。

## 实现内容与修改文件

| 模块 | 变更 | 验收要点 |
|---|---|---|
| Agent Service | 删除 tools、mcp 及业务工具注册层，增加 skills/http.py | AgentScope 原生工具、只读权限、超时、取消、去重、审计、引用 |
| Nacos | ZIP 版本及 SHA-256 固定、两文件校验、持久快照 | 失败保留已信任版本，撤销后不再加载 |
| skills | 新写 web-search 和 memory-recall | Tavily 唯一公开检索，六项私有召回 |
| Memory Service | 增加知识页及概览 HTTP，扩展筛选 | 不再监听 8766，API Service 继续持有会话原文 |
| 部署、前端、评测、测试 | 删除下线服务、脚本及专属测试，迁移多轮与审计测试并增加 HTTP 契约测试 | 保留历史证据展示，评测跟踪 memory_search |

## 数据库变更与架构决策

无数据库变更。按用户批准的 [需求规格](../../requirements/active/REQ-AGENT-001.md) 替换自研工具层及业务 MCP。AgentScope 2.0.12 间接依赖的 MCP 包保留。Agent 与本地聚合环境使用已验证的 Pydantic 2.14.3。发布、回退与可信配置见 [接入指南](../../docs/http-skills.md)。

## 测试情况

- 基线执行 pytest tests 时 test_db_scripts.py 因 scripts/migrate_split_db.py 引用缺失的 _env 收集失败。跳过该模块基线有 575 项通过，25 项受默认临时目录权限影响。后续改用独立临时目录。
- 定向运行 test_nacos_source、test_http_skills、test_memory_service_api、test_tool_quota_removal，首次 38 项通过，此后新增权限及双包重启测试纳入回归。
- 最终在 PowerShell 执行下列命令，659 项通过，1 个既有收集错误，1 个 Starlette 弃用警告。变更后测试覆盖 Agent Eval，数量不直接与基线比较。

```powershell
$base = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
.venv/Scripts/python.exe -m pytest tests agent_eval --continue-on-collection-errors -q -p no:cacheprovider --basetemp $base --tb=short
```

- pip check、node --check static/assets/app.js、git diff --check 通过。两个 ZIP 均已本地打包并通过完整性检查。
- 真实 Tavily 返回两条网页证据。另以公开文档查询在隔离探针中装配本地发布源，实际模型调用 web_search 一次，返回两条证据并引用本轮编号。未经过生产 Nacos 或完整数据库链路。

## 已知问题与风险

本机 Nacos 8848 拒绝连接，未修改远端资源。无可信配置时不启用 Skill。Nacos 发布、真实热更新与停用、真实记忆库、多服务端到端及容器构建未验证。原有数据库脚本收集问题未改动。旧版专属脚本、MCP 和下线数据源测试随对应模块退役，不代表已验证这些旧能力。

## 下一步建议

WorkBuddy 在隔离命名空间核验原始 ZIP 摘要与版本、坏包回退、双租户会话范围、空召回、原文回读、SSE 与深研证据。投产前配置服务凭据、内网隔离和独立可信摘要。未合并 main。

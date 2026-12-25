# REQ-AGENT-012 开发交接：官方 AKTools MCP

- 基线：`8465fb4`，独立本地工作树。
- 移除旧工具声明、Python 侧车和仅测试该侧车的用例；新增官方 MCP 集成测试。使用 AgentScope 的 MCPClient 发现和调用，只接收列入白名单且标注只读的三个官方工具。适配层仅保留项目的预算、权限、审计与证据处理，不重写取数。
- System、原有 Web、记忆与历史工具未改。MCP 默认关闭，不修改本地原项目配置；部署和回滚见 docs/http-skills.md。
- 定向与回归：Windows `python -m pytest tests services -q --tb=short --basetemp <独立目录>`，626 通过、2 跳过。
- 真实冒烟：AKTools 0.1.14、AKShare 1.20.94，通过 Streamable HTTP 发现三个工具并生成模型入参，未出现旧工具；依次实际调用搜索、描述、取数。新浪财经 sh600519 2024-12-02 至 2024-12-06 上游返回 5 行，本次取前 2 行，记录 1 条证据。仅验证 MCP 和模型入参，未调用真实 LLM、未重跑 Benchmark。
- 旧 Benchmark 若要保持原工具条件，测试 Worker 不设置 AKTOOLS_MCP_URL。

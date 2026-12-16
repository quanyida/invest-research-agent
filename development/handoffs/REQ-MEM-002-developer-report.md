# 开发交付报告 · Memory V3 L4 三通道检索与注入

- REQ-ID 为 REQ-MEM-002，2026-12-16 开发自测完成，待 WorkBuddy 独立验收。
- 开发分支为 `feature/REQ-MEM-002`，开发提交为 `64c17f8ae2709d4118d1f3c3378eded91223d405`。
- 基线为 `qa/REQ-MEM-001` 的 `ec804cf52b3c44dd5324cb7f505203f43774abab`，含尚未进入本地 main 的三个前序提交。审查本需求请使用 `git diff ec804cf 64c17f8`。
- [附件规格](../../requirements/active/REQ-MEM-002.md) · [完整设计与配置](../../docs/memory-v3-implementation.md#24-l4每轮动态组装)

## 实现内容

稳定画像独立于问题，当前任务只从会话内用户问题摘取必要短句，混合检索保留 L2 原子来源与 L3 页面版本及关系证据。同一轮共享字符与估算 Token 预算。深度研究提高研究结论和假设优先级。AgentScope 和快路复用会话窗口，保留原问题。L4 已打包的来源不再由 Agent 二次截断。

## 修改文件

| 文件 | 类型 | 说明 |
|---|---|---|
| requirements/backlog.md | 修改 | 登记需求 |
| requirements/active/REQ-MEM-002.md | 新增 | 附件规格及版本 |
| docs/memory-v3-implementation.md | 修改 | 第 2.4 节设计和接口 |
| services/memory-service/.env.example | 修改 | 四项预算 |
| services/memory-service/memsvc/main.py | 修改 | 请求窗口、补全、预算选择 |
| services/memory-service/memsvc/v3/l4.py | 新增 | 补全、筛选、去重、预算、来源 |
| services/memory-service/memsvc/v3/repository.py | 修改 | 并行检索、版本和证据核验 |
| services/agent-service/agent_service/agents/agentscope_runtime.py | 修改 | 传入会话与研究模式 |
| services/agent-service/agent_service/agents/chat_context.py | 修改 | 复用最近问题 |
| services/agent-service/agent_service/agents/context_sources.py | 修改 | 发送检索参数 |
| services/agent-service/agent_service/agents/profile_context.py | 修改 | 中间件保留完整 L4 |
| services/agent-service/agent_service/application/dispatchers/chat_fast_path.py | 修改 | 快路读取 L4 |
| tests/test_memory_l4.py | 新增 | 预算、优先级、补全、去重 |
| tests/test_chat_context.py | 修改 | 会话窗口 |
| tests/test_memory_service_api.py | 修改 | HTTP 契约 |
| scripts/eval_l4.py | 新增 | 新旧检索与隔离对照 |
| development/handoffs/REQ-MEM-002-developer-report.md | 新增 | 本报告，单独提交 |

## 数据库变更

无持久化变更，无需迁移。对照评测使用 3 个连接，各自创建相同数据的 PostgreSQL 临时表，最后回滚并关闭。未改线上业务表。回退可撤销开发提交。紧急停用可将 MEMSVC_L4_ENABLED 设为 0 并重启记忆服务。

## 架构决策

保留 L1 权威来源、L2 追加写入、L3 Dreaming 和现有服务边界。无新服务、新数据库或新增运行依赖。部署时先更新 memory-service 再更新 Agent。未部署、未合并 main。

## 测试情况

在项目根目录执行以下命令。数据库评测需事先安全注入 MEMSVC_DATABASE_URL，指向已启用 pgvector、pg_trgm 且具有 V3 表的测试库。需保留基线 Git 对象。此次实测经 55433 隧道。复测时本机 .env 指向的 55434 缺少 V3 表与向量扩展，未修改本机配置。

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_memory_l4.py tests/test_memory_v3_contracts.py tests/test_memory_l2_quality.py tests/test_memory_l1_index.py tests/test_memory_service_api.py tests/test_memory_middleware_write.py tests/test_chat_context.py tests/test_fast_path_runner.py tests/test_fast_path_planner.py --disable-warnings --tb=short
.venv/Scripts/python.exe scripts/eval_l4.py
```

9 个测试模块合计 **131 通过，3 条警告**。数据库对比 10 个合成问题全部通过新版断言，另有固定向量探针和不同用户、不同租户反向探针通过。

| 附件场景 | 验收证据 | 自测 |
|---|---|---|
| 1 新股票 | TSLA 无历史时保留低风险投资限制 | 通过 |
| 2 历史股票 | NVDA 同时返回观点、研究结论和带版本、来源的页面 | 通过 |
| 3 连续追问 | 估值、AI 算力及代词追问继承 NVDA，空窗口不继承 | 通过 |
| 4 换题 | 转 AAPL 只取新主体，完整问题保持原文 | 通过 |
| 5 偏好更新 | 已替代的激进画像和推断画像未覆盖明示限制 | 通过 |
| 6 历史观点 | 仅回溯时出现旧估值判断及已更新标签 | 通过 |
| 7 撤回 | 撤回、过期、低置信及失效证据页均未注入 | 通过 |
| 8 一跳 | 算力关系保留，排除无关邻居 | 通过 |
| 9 重复 | 同一结论在 L2 和 L3 仅出现一次，画像与原子记录去重 | 通过 |
| 10 预算 | 单测使用 260 / 600 估算 Token，研究保留更多完整证据，覆盖显式字符上限 | 通过 |
| 11 隔离 | 两个用户、两个租户交叉验证，仅各自数据可见 | 通过 |
| 12 长句 | 200 次重复背景后的先进封装与芯片组合命中 | 通过 |

### 可重复对比

| 指标 | 基线 | 开发版 |
|---|---:|---:|
| 至少命中一项目标 | 4/8 | 8/8 |
| 按问题平均的目标召回率 | 41.7% | 100% |
| 核心画像完整且无指定错误画像 | 0/10 | 10/10 |
| 连续追问及切换通过 | 1/3 | 3/3 |
| 含指定重复内容的问题比例 | 0/10 | 0/10 |
| 每轮平均估算 Token | 139.8 | 213.1 |
| 平均检索组装耗时 | 140.5 ms | 186.8 ms |

命中和召回只统计有预期记忆的 8 题，按最终文本内预先标注的目标字符串判定。每题召回比例等权。画像要求包含低风险限制，且不含短期黄金偏好或激进画像。去重只检查两条指定内容。新版平均画像 52、任务 9.8、L2 124.2、L3 27.1 个估算 Token，含标题及分隔符。

单轮测试中，新版每次任务补全约 0.18 ms，画像 67.8 ms，L2 118.8 ms，L3 179.1 ms。基线 L2 82.8 ms，L3 61.1 ms，画像未单独计时。通道并行且触发频次不同，耗时不可相加。计时包含数据库往返，不含 HTTP 和模型推理。对照主样本关闭 embedding 以隔离词法与组装效果，额外探针用固定 1024 维向量验证 pgvector 路径。

## 已知问题

平均每轮增加 73.3 个估算 Token 和 46.3 ms。原实现严格查询常跳过画像和知识页，新版恢复这些内容。当前证据只支持合成样本上覆盖率改善，尚未证明线上成本降低或最终回答质量改善。估算器与生产模型分词可能不同。历史回溯仅取直接上一版。规则补全对陌生简称、隐式换题和复杂多标的仍有局限。手填画像独立于 L4 预算。

## 风险

并行查询增加连接池需求，快路新增检索请求。网络抖动、库规模和真实 embedding 均会影响时延。仅有旧式文档引用且缺少可核验 L2 证据的知识页会被过滤。测试库连接错误时应先核对当前进程实际配置，不能仅凭库名判定环境。

## 下一步建议

WorkBuddy 应独立复现 12 类场景，并以脱敏多轮样本、真实 embedding 和线上分词器复核命中、误召回、最终答案引用、并发下 p50/p95 及各通道成本。优先评估压缩重复来源元数据和减少一跳查询，再决定是否调整预算。合并前核对前序 QA 分支依赖。

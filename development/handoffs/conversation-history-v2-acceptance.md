# 投研 Agent 上下文 v2：本地验收记录

- 本地 Windows 独立 worktree，基线 main d25e6f8460fd7726069a3e9d46c0c45aa9c2b81f，含 PR #20；原 main 与远端起点一致，未移动原目录的未提交内容。
- [前后架构图、L2 下线/回滚、L1 和跨 Run 实现、工具接口](../../docs/architecture/conversation-history-v2.md)。
- [完整 conversation-history Skill](../../skills/conversation-history/SKILL.md)。SQL 015 归档旧 L2 表而非删除；在临时 PostgreSQL 验证旧行在迁移和回滚后完整，Agent 运行角色权限随迁移撤销、随回滚恢复。L1 与原文数据生命周期、Memory Service 业务设计、冻结 Gold 均保持原样。

## 模型与压缩

实际模型 deepseek/deepseek-v4.1-flash-1214，生产网关 router.shengsuanyun.com，thinking=false。
网关 /models 报告该模型上下文窗口 1,000,000。项目 .env 已配置 278,528，保留输出上限 8,192；
计算阈值 ceil(278528×0.9)=250,676。上下文送出保护另行预留 8,192，因此不能将输出来
算作已经占用的历史预算，也不能为了标称窗口突破模型上限。通用配置示例仍是 131,072。
没有读取或提交密钥字符串作为验收证据。

- 本地 AgentScope 可重复边界单测：899/1000 未压缩，900/1000 触发；可覆盖比率 .83。
  检查完整格式化消息和工具 schema，不只统计用户文本；工具结果后下一次推理同样检查；
  最终发送前另做模型输入和输出预留校验，失败时不向提供商发送超限输入。
- 真实 AgentScope 压缩 canary：使用同一个真实模型，将测试窗口缩到 16,000、输出预留
  1,024；SDK 估算 14,166 未调用，14,810 触发（阈值 14,400）。只发出一次原生压缩调用，
  成功写入本 Run 的 AgentScope summary，46 条原始消息中保留最近 4 条在上下文，
  耗时约 19,687 ms。**不是**人为发送 250K 的额外花费，也不是 L1 写入本身。
- 单独用真实 PostgreSQL 的 100 轮夹具验证 L1 仍持久化、来源可查、过期指纹不纳入结果，
  过早触发、执行中/失败 Run、重放、并发租约、跨账号与会话边界均有回归。

## 分层结果

- Long-term Main 冻结 45 例 / 49 问：v1 27 通过、18 失败，v2 42 通过、3 失败；
  两套逐项及汇总报告与基线逐字节一致。未把该历史回放写成实时在线结果。
- 旧版 Conversation Summary 冻结 Live 重放的 cases.jsonl SHA-256：
  53e058f5866368d4306f8466ff39a91df3e67ed57f5613e3c456381d875a24e2，与旧运行一致。
- 实际 HTTP 服务：临时 PostgreSQL、API、Agent API、Worker 和 Memory V3 全部启动。
  Seeded 4 步完成，7/9 通过；未采集完整注入正文的两项为 N/A；拥有者在全新会话回答
  “进取型 / 赤松829”，隔离用户未读到。真实 Trace 12 项均可评，11 通过；
  旧值“蓝杉417”仍被标为历史旧值注入，违反现行 stale Gold，整例未通过。
  当次 L4 候选与最终回答均采用新值。没有修改 Memory Service 或放宽 Gold。
- 当前分支专门的 History API 测试与历史接口回归 19 通过；覆盖真实 PostgreSQL 作用域、
  同租户不同用户/同用户不同会话、精确 UUID、关键词、分页/字面特殊字符。
- 独立 Answer Eval 99 项通过，Memory + Answer 合计专项 132 项通过。
- **Mock（确定脚本，不代表真实模型能力）**：27/27 工具选择控制通过；L1 37/38，
  迁移的 L1 状态意图 30/30；精确召回 21/26，L0 3 通过、15 N/A；旧 L2 44 N/A。
- **Live（100 轮固定夹具 + 真 PostgreSQL + 真 AgentScope + 实际 History 路由）**：
  实际模型生成 L1 37/38，L1 状态意图 29/30；精确召回 19/26，微观 F1 85.11%；
  L0 8 通过、2 失败、8 N/A；工具选择 20/27，最终答案 22/26。
  旧版 A/B Token 项 36 N/A，因为 v2 不再跑有无总览两个分支；新 Token 观测 27/27。
  旧 L2 44 N/A。没有用新协议把旧失败隐藏或计为通过。
- **独立 HTTP 实测**：从已有夹具投影前 70 轮，Worker 真实生成 7 个 L1，连接抖动后成功重试。
  N01 算术新问题无工具，答案 41（输入/输出 3,367/8 Token、8.781 秒）。
  Q24 实际执行 search_conversation_messages 与 search_conversation_history，正确指向宁德时代而非中芯国际
  （输入/输出 8,394/182 Token、8.531 秒）。100 轮批次也独立验证 Q24：
  加载 Skill → L0 查“现金转化没跟上”（第 62 轮用户原文） → L1 第 7 段 → 正确回答。
  Q03 也实际回读第 5 轮原话。权限隔离与普通问题 N01 合格；单次/固定样本不是生产保证。
- **Token / 耗时**：27 道 Live 测试问题共 178,325 输入、5,907 输出；最终单次模型输入
  P50 2,839、P95 4,000；单题 P50 10.91 秒、P95 21.81 秒。
  L1 生成另有 12 次调用（有一次连接超时后重试），8,507 输入、5,005 输出、77.44 秒。
  费用未返回，实际扣费未知。
- **全仓本地回归 874 项通过、0 跳过**，包含 opt-in 临时 PostgreSQL 集成和权限测试。

### 未通过项与下一步

- Q04、Q12：没有调用历史工具，就答“没记录”。这是工具选择问题，不是 L1 查不到。
- Q21：带公司/报告期的 L1 调用没命中，后续也未拿到正确 L0；需用保存的段和原文比对，
  分离报告期过滤、摘要写入和字面原文查询三类问题。
- Q16：召回了正确段，也多召回一段；正文同时提到另一季度，违反该题禁止项。
  Q07/Q13 可答对但有过度检索；Q25 正确拒答却没先检索，流程门槛没过。
- 建议下一次只回放这几个问题：先让模型区分“的新外部问题”和“本会话已有精确数值未出现于最近几轮”，
  再针对 Q21 看 L1 过滤及 L0 降级，不恢复自动召回。长期记忆中过期值的历史标签要不要注入，
  另按现行 Gold 与产品需求决定，不在本 PR 改。

## 留存和边界

- 总览质量与重建在新架构为历史 L2 能力，44 项保留旧证据并在 v2 标为 retired / N/A。
  其适用的事实、观点反转、归属和待办业务意图迁入独立的 L1 检查；没有把未跑的项目当通过。
- 工具访问范围由 Run 上下文及 SQL tenant/user/conversation 限定；未知或外部消息 UUID 的
  not_found 不披露外部数据。工具返回有计数和字节上界，历史正文不写通用工具审计。
- ContextBuilder 只把最近 3 轮放进模型，但现有 API 读取仍按原接口分页取得原文再裁剪；可另做近期窗口查询，未在这次调整历史导出协议。
- 所有质量实验都是合成样本，不等于生产 SLA。输入 Token 和耗时有测量；测试没有账单，
  不用价目表猜测真实支出。临时数据库和服务与用户原有环境隔离。

## 复现

从项目根目录、使用项目 Python：

    python -m agent_eval.memory --suite long-term --long-term-replay <冻结采集目录> --out .eval_data/v2-main
    python -m agent_eval.memory --suite conversation-summary --mode mock --out .eval_data/v2-mock
    python -m agent_eval.memory --suite conversation-summary --mode live --env-file .env --out .eval_data/v2-live
    python -m agent_eval.memory --suite conversation-summary --summary-replay <旧 collection.json> --out .eval_data/v2-frozen
    python -m pytest -q agent_eval/answer/tests

PostgreSQL bin 不在 PATH 时指定 --pg-bin；完整 PostgreSQL 单测应在已 bootstrap 的一次性库中
启用 REQ007_TEST_POSTGRES=1。Seeded/Trace 的实际 HTTP 命令和 trace 采集入口见 agent_eval/README.md。

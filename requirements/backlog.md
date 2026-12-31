# 需求索引（backlog）

本表只登记**索引**，需求正文见对应规格文件。REQ-ID 分配后不可复用。

初始化说明：截至 2026-12-15，项目尚无正式编号的历史需求文档。下列条目来自现有 `TODO.md`，按"已明确待办"登记为候选，状态 `BACKLOG`，**尚未编写需求规格**；它们反映的是项目已有计划，不是本次初始化编造的新需求。正式立项时补写规格并将状态推进到 `SPEC_READY`。

## 已明确待办（来源 `TODO.md`，待讨论/待立项）

| REQ-ID | 需求名称 | 模块 | 优先级 | 状态 | 需求文档 |
|---|---|---|---|---|---|
| REQ-AGENT-001 | 声明式 HTTP Skill | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-001.md) |
| REQ-EVAL-001 | 沙箱计算层 + 计算凭证（receipt） | EVAL | P0 | BACKLOG | 待编写（源：TODO.md P0-1） |
| REQ-EVAL-002 | 采集层硬约束：禁止引用聚合字段 | EVAL | P0 | BACKLOG | 待编写（源：TODO.md P0-2） |
| REQ-EVAL-003 | claim checker：断言与证据一致性校验 | EVAL | P0 | BACKLOG | 待编写（源：TODO.md P0-3） |
| REQ-MEM-001 | 记忆服务 V3 第三轮验收与 L2 指标达标 | MEM | P0 | BACKLOG | 待编写（源：TODO.md 记忆服务 V3 验收待办） |

> 上表 REQ-ID 为本次初始化按编号规范预分配，供立项引用；如与既有编号冲突，以先立项者为准并更新本表。

## 正式需求索引

| REQ-ID | 需求名称 | 模块 | 优先级 | 状态 | 需求文档 |
|---|---|---|---|---|---|
| REQ-MEM-002 | L4 三通道检索与注入 | MEM | P0 | DEV_DONE | [规格](active/REQ-MEM-002.md) |
| REQ-EVAL-004 | Answer Eval 投研证据链评测 | EVAL | P1 | DEV_DONE | [规格](active/REQ-EVAL-004.md) |
| REQ-EVAL-005 | Answer Eval 真实聊天采集与冻结回放 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-005.md) |
| REQ-EVAL-006 | Claim 拆解与混合判分 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-006.md) |
| REQ-EVAL-007 | 投研独立参考基准 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-007.md) |
| REQ-EVAL-008 | 投研回答降级诊断与优化 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-008.md) |
| REQ-EVAL-009 | 通用 Agent Eval 与双领域接入 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-009.md) |
| REQ-EVAL-010 | Agent Eval 包内收拢 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-010.md) |
| REQ-EVAL-011 | 采集器插件与真实记忆链路 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-011.md) |
| REQ-EVAL-012 | 独立 Rubric 与纯过程评测 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-012.md) |
| REQ-EVAL-014 | Answer Eval 投研基准 V2 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-014.md) |
| REQ-EVAL-015 | Answer V2 失败归因及裁判诊断 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-015.md) |
| REQ-AGENT-002 | 本地工具目录 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-002.md) |
| REQ-AGENT-003 | 执行状态与回答质量解耦 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-003.md) |
| REQ-AGENT-004 | 统一引用与逐轮来源展示 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-004.md) |
| REQ-EVAL-019 | 通用 Agent 评估框架与领域扩展 | EVAL | P0 | DEV_DONE | [规格](active/REQ-EVAL-019.md) |
| REQ-EVAL-020 | 统一 Memory 与 Answer 评估入口 | EVAL | P1 | DEV_DONE | [规格](active/REQ-EVAL-020.md) |
| REQ-EVAL-021 | 投研专业能力对照实验 | EVAL | P1 | DEV_DONE | [规格](active/REQ-EVAL-021.md) |
| REQ-EVAL-022 | agent_eval 包结构与领域边界 | EVAL | P1 | DEV_DONE | [规格](active/REQ-EVAL-022.md) |
| REQ-AGENT-005 | 投研专业能力与执行质量优化 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-005.md) |
| REQ-EVAL-023 | Answer Eval 用例格式与加载入口统一 | EVAL | P1 | DEV_DONE | [规格](active/REQ-EVAL-023.md) |
| REQ-AGENT-006 | 回答取证、财务推导与评测核验 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-006.md) |
| REQ-AGENT-015 | 普通聊天默认不限制工具调用次数 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-015.md) |
| REQ-AGENT-007 | 跨 Run 会话分段摘要与历史召回 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-007.md) |
| REQ-AGENT-008 | 固定工具与工作流 Skill 解耦 | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-008.md) |
| REQ-AGENT-009 | 移除内置示例 Skill | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-009.md) |
| REQ-AGENT-010 | 记录实际 System 提示词 | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-010.md) |
| REQ-AGENT-011 | 替换普通聊天 System 提示词 | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-011.md) |
| REQ-AGENT-012 | 接入官方 AKTools MCP | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-012.md) |
| REQ-AGENT-014 | 财报 PDF 阅读工具 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-014.md) |
| REQ-AGENT-018 | 财报文本索引与可选 MinerU 解析 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-018.md) |
| REQ-AGENT-019 | 通用文件工作区和可追溯检索 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-019.md) |
| REQ-AGENT-020 | 下线旧财报读取工具 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-020.md) |
| REQ-AGENT-021 | File Workspace 原生 grep 对照 | AGENT | P1 | DEV_DONE | [文档](active/REQ-AGENT-021.md) |
| REQ-AGENT-037 | 投研金融数据中台 MVP | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-037.md) |
| REQ-AGENT-035 | Evidence 参考资料展示协议 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-035.md) |
| REQ-AGENT-034 | Source 归属与 Evidence 精确去重 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-034.md) |
| REQ-AGENT-032 | Failure Analyzer 离线失败归因 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-032.md) |
| REQ-AGENT-031 | 真实 Agent 自证端到端评估 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-031.md) |
| REQ-AGENT-030 | 可追溯计算凭证 | AGENT | P0 | DEV_DONE | [规格](active/REQ-AGENT-030.md) |
| REQ-AGENT-029 | 确定性 Claim Checker | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-029.md) |
| REQ-AGENT-028 | Claim–Evidence 绑定（第一阶段） | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-028.md) |
| REQ-AGENT-026 | Agent Runtime 与 RunCompleted Outbox | AGENT | P1 | DEV_DONE | [规格](active/REQ-AGENT-026.md) |
| REQ-AGENT-038 | AKShare 官方分类 Skill 驱动运行时发现 | AGENT | P1 | TESTING | [规格](active/REQ-AGENT-038.md) |

# 需求管理规则

本目录是投研 Agent 需求的单一事实来源。每个需求用唯一 `REQ-ID` 标识，Codex（开发）与 WorkBuddy（测试）均以此 ID 交接，不依赖聊天记录。

## REQ-ID 规范

- 格式：`REQ-<模块>-<三位序号>`，例如 `REQ-MEM-002`、`REQ-AGENT-014`。
- 模块段使用项目真实模块缩写：`API` / `AGENT` / `MEM`（memory-service）/ `EVAL`（测试与评测）/ `INFRA`（部署与工程）。
- REQ-ID 在项目生命周期内**不可重复使用**；需求取消后 ID 仍保留，不回收。
- 编号在 `backlog.md` 索引中分配，新需求先占号再写规格。

## 需求状态

状态取以下固定值，不得自造：

| 状态 | 含义 |
|---|---|
| `BACKLOG` | 已在索引登记，尚未编写规格 |
| `SPEC_READY` | 规格完成，待开发 |
| `DEVELOPING` | Codex 开发中 |
| `DEV_DONE` | 开发完成，待测试 |
| `TESTING` | WorkBuddy 测试中 |
| `FIXING` | 测试失败，缺陷修复中 |
| `PASS` | 验收通过，待发布 |
| `RELEASED` | 已发布 |
| `CANCELLED` | 已取消（ID 保留） |

## 目录用途

- `backlog.md`：需求**索引**（ID / 名称 / 模块 / 优先级 / 状态 / 文档路径），不重复需求正文。
- `templates/requirement-template.md`：需求规格模板，新需求复制后填写。
- `active/`：进行中需求的规格文件（状态非 `PASS`/`RELEASED`/`CANCELLED`）。
- `completed/`：已结束需求的规格文件（含已取消）。

## 管理规则

- 每个需求必须有明确目标、范围、验收标准和测试要求；验收标准必须可验证，避免"体验更好"这类模糊描述。
- 需求变更必须记录**变更原因**和**版本**到规格文件的"需求变更历史"，不静默改写。
- 架构事实引用 `docs/architecture.md`、`docs/service-contracts.md`、`docs/memory-v3-implementation.md`，本目录不复制架构全文。
- 需求归档时连同开发报告、测试报告的相对路径一并记录，便于追溯。

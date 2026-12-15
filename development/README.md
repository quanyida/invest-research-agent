# 开发管理（Codex）

本目录服务于 OpenAI Codex（主力开发 Agent）的开发与交接流程。

- `workflows.md`：需求准备 → 开发 → 测试 → 缺陷修复 → 验收发布的完整协作定义，**两个 Agent 必读**。
- `templates/developer-report-template.md`：开发交付报告模板。
- `templates/bug-report-template.md`：缺陷报告模板。
- `handoffs/`：跨 Agent 交接记录（按 REQ-ID / BUG-ID 命名）。
- `bug-reports/`：缺陷报告归档。
- `changelog/`：变更记录。

## 交接原则

Codex 与 WorkBuddy 不通过聊天记录交接，统一通过：REQ-ID、需求规格、Git 分支、Commit SHA、Git Diff、开发报告、测试报告、BUG-ID。所有交接材料落盘到对应目录。

Codex 的开发规范见根目录 `AGENTS.md` 的"项目级开发规范"章节。

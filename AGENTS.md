# andrej-karpathy-skills

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

# 项目级开发规范（投研 Agent）

> 本章节为 Codex 的项目级规范，与上方通用编码准则叠加生效。冲突时以本章节与用户指令为准。

## 项目背景

本项目是面向 C 端用户的垂直投研 Agent，按固定四段式输出回答（结论 / 依据 / 关键数据 / 待确认）。主要包含 API Service（:8000，对外入口 + `/ui/`）、Agent API（:8001，内网）、Agent Worker（消费 PG 队列）、memory-service（:8765，可选长期记忆 / 画像）、普通投研聊天与深度研究。

**真实架构以代码和 `docs/architecture.md`、`docs/service-contracts.md`、`README.md` 为准**，不要把上面的概述当作完整架构。

## 开发规范

- 每个开发任务必须关联唯一 REQ-ID（编号规则见 `requirements/README.md`）。
- 开发前先读取需求规格和相关架构文档，只分析当前任务涉及的代码。
- 禁止无必要地扫描整个仓库；禁止不修改与需求无关的代码。
- 不擅自改变已确认的架构决策；变更须在需求文档中记录并获批。
- 优先最小必要修改。修改数据库必须提供迁移及回滚方案。
- 新功能必须有对应测试；不得删除或降低测试断言来制造测试通过。
- 开发完成后必须生成交接报告（`development/templates/developer-report-template.md`），并记录 Git Commit SHA。
- 与 WorkBuddy 的交接只通过 REQ-ID、需求规格、分支、Commit SHA、Git Diff、开发/测试报告、BUG-ID，不通过聊天记录。

## 上下文管理规范

- 不重复读取已掌握且未变化的文件，不重复输出项目架构背景。
- 优先用代码检索定位目标文件，只读取必要片段。
- 测试优先运行目标模块，再跑相关回归。
- 不把冗长聊天记录作为跨 Agent 交接依据。

## Git 规范

- 分支命名：`feature/REQ-XXX`、`fix/BUG-XXX`。
- Commit 示例：`feat(memory): implement relationship building [REQ-MEM-002]`。
- 禁止未经用户批准直接合并 `main`。
- 完整协作流程见 `development/workflows.md`。

# 多 Agent 协同研发流程

两个 Agent 分工固定：

- **OpenAI Codex**：主力开发。需求分析、架构设计、业务代码开发、Bug 修复。
- **腾讯 WorkBuddy**：独立 QA。测试用例设计、自动化测试、回归测试、缺陷分析、测试报告。

GitHub 是唯一协作中心。两者**不通过聊天记录交接**，只通过落盘材料交接：REQ-ID、需求规格、Git 分支、Commit SHA、Git Diff、开发报告、测试报告、BUG-ID。

---

## 阶段一：需求准备

1. 用户提出需求。
2. 分配唯一 REQ-ID，在 `requirements/backlog.md` 登记索引。
3. 复制 `requirements/templates/requirement-template.md` 编写规格，放入 `requirements/active/`。
4. 明确：功能目标、涉及模块、验收标准、测试要求、依赖关系、风险。
5. 规格完成后状态改为 `SPEC_READY`，进入开发。

需求正文只引用架构文档（`docs/architecture.md`、`docs/service-contracts.md` 等），不复制全文。

## 阶段二：Codex 开发

1. 从 `main` 拉取最新代码。
2. 创建分支：`feature/REQ-XXX`（缺陷修复用 `fix/BUG-XXX`）。
3. 阅读需求规格与必要架构文档，只分析本任务涉及的代码。
4. 实现功能；数据库变更必须提供迁移及回滚方案。
5. 编写必要的基础测试，执行定向测试（优先目标模块，如 `.venv/Scripts/python.exe -m pytest <目标路径> -q`）。
6. 生成 `developer-report.md`（模板见 `templates/developer-report-template.md`），记录 Commit SHA。
7. 提交 Commit 并 Push。Commit 格式：`feat(memory): implement relationship building [REQ-MEM-002]`。
8. 创建 GitHub PR，关联 REQ-ID 与需求文档。
9. 状态改为 `DEV_DONE`。

**禁止**：未经用户批准直接合并 `main`；删除或降低测试断言制造通过；修改与需求无关的代码。

## 阶段三：WorkBuddy 测试

1. 获取 Codex 提交的指定分支。
2. 检查工作区是否干净，确认当前 Commit SHA 与开发交付报告一致；不一致则 `BLOCKED`。
3. 阅读需求规格、开发报告、测试计划和代码 Diff，独立理解需求。
4. 独立编写或补充测试用例（可新增测试代码，须在独立分支提交并注明 REQ-ID）。
5. 执行单元、集成及必要回归测试（项目全量：`python -m pytest tests -q`）。
6. 生成 `test-report.md`（模板见 `qa/templates/test-report-template.md`），结论用 `PASS` / `FAIL` / `BLOCKED`。
7. 将测试结果关联到对应 PR。

WorkBuddy **不得**修改业务代码、擅自改变需求、删除测试断言、篡改测试结果、测试未经确认的版本，也不得仅凭开发自测结果宣布通过。

## 阶段四：缺陷修复

1. 测试失败 → 生成唯一 BUG-ID，填写 `templates/bug-report-template.md`。
2. 缺陷报告记录：复现步骤、预期/实际结果、被测 Commit SHA、错误日志。
3. 状态改为 `FIXING`，交 Codex 修复。
4. Codex 在新提交中修复，记录修复 Commit SHA，交回 WorkBuddy。
5. WorkBuddy 针对**新 Commit** 重测该缺陷，并执行必要回归测试。

## 阶段五：验收与发布

仅在全部满足时判 `PASS`：

- 强制验收标准全部通过；
- 无未解决的阻塞性缺陷；
- 测试报告完整且记录了准确的 Commit SHA；
- 代码审查通过。

最终由**用户批准**合并 `main`。发布后记录 Git Tag，状态改为 `RELEASED`，规格文件移入 `requirements/completed/`。

---

## 交接材料清单

| 材料 | 产出方 | 存放位置 |
|---|---|---|
| 需求规格 | 用户 / Codex | `requirements/active/` |
| 开发报告 | Codex | `development/handoffs/` |
| 缺陷报告 | WorkBuddy | `development/bug-reports/` |
| 测试报告 | WorkBuddy | `qa/test-reports/` |
| PR | Codex | GitHub |

禁止把完整历史对话复制进任何需求或交接文档。

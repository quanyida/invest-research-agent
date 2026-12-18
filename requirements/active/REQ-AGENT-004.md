# 统一引用与逐轮来源展示

REQ-AGENT-004 · DEVELOPING · v1 · P0

## 背景与目标

[原始规格](../../docs/Answer-Eval/回答展示优化-v1.md)第一至二节记录引用失配、展示和检索失败问题。目标为对齐模型、校验、展示与评测协议，并按有效运行隔离来源。

## 范围与功能要求

- F1 按第三至五节统一工具、提示、校验和评测中的引用。
- F2 按第六至九节移除侧栏，安全渲染 Markdown、胶囊与本轮来源。
- F3 按第十至十二节对齐 SSE 与历史，区分检索失败和空结果，保护凭证。

涉及 Agent Service、API Service、packages、Agent Eval 和静态 UI。沿用 docs/architecture.md 和 docs/service-contracts.md，依赖 REQ-AGENT-003，不变更数据库、不引入新服务、二次生成或执行状态。

## 验收与风险

A1 至 A24 逐项对应原始规格第十三节同号场景。运行 pytest、浏览器交互与真实 Tavily 端到端测试，按第十四节交接。外部模型或搜索不可用时分别记录阻塞，独立验收由 WorkBuddy 完成。

## 需求变更历史

v1 · 2026-12-18 · 登记回答展示优化初版。

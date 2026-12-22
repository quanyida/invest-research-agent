# 回答取证、财务推导与评测核验

REQ-AGENT-006，P0，DEV_DONE，v1。依据《投研 Agent Answer Eval 暴露的回答质量问题优化》，基线为 main 的 a332779。[开发交付报告](../../development/handoffs/REQ-AGENT-006-developer-report.md)

## 目标与范围

逐题复核历史 Answer Benchmark 的终稿、工具、证据、计算及评分。沿用 AgentScope、Tavily、现有服务契约与 Eval Framework。改进公开原文取证、期间与单位、比较计算、归因边界及追问交付。核查 Reference 和六维裁判。生产逻辑不使用用例、期望或题目特有规则。保持题库、评分权重、阈值、模型及工具预算不变。

## 验收与测试

1. 对可复现缺陷补回归测试，运行相关模块及回归，检查禁网、题设计算和证据不足边界。
2. 本地启动 API、Agent API 和 Worker，用真实模型及 Tavily 前后各跑 60 题和 48 题双组对照。按同口径比较分类、逐题成败、Token、耗时与调用，区分评分修正和回答变化。单独披露缺失和退步。不运行全量 Memory Eval。
3. 提交含根因、方案、改动、典型案例、遗留问题及 SHA 的报告与草稿 PR。不合并。

## 需求变更历史

v1，2026-12-22，依据用户指定任务文档登记。

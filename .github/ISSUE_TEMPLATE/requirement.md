---
name: 需求（REQ）
about: 新建一条需求，立项后补写需求规格
title: "[REQ-XXX] 需求名称"
labels: requirement
assignees: ''
---

## 关联 REQ-ID

REQ-<模块>-<三位序号>（立项时在 requirements/backlog.md 分配）

## 需求背景

为什么要做，现状如何，引用事实来源。

## 目标

一句话描述完成后的可观察结果。

## 功能范围

本次要做的行为边界。

## 验收标准

逐条列出，必须可验证（给出判定方法或命令）：

- A1：
- A2：

## 优先级

P0 / P1 / P2

## 涉及模块

API Service / Agent Service / memory-service / web-search MCP / packages 等（参见 docs/architecture.md）

## 风险

已知风险与规避措施。

> 立项后请将完整规格写入 `requirements/active/`，本 Issue 只作跟踪入口，不复制规格全文。

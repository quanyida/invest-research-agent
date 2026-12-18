---
name: "local-calculator"
description: "本地确定性财务计算工具（测试数据源，验证 Skill+Script 接入模式）。用于年化收益率、涨跌幅等简单计算，无需外部网络和 API Key。当用户需要从已有数字算派生指标、且不需要行情数据时使用。"
metadata:
  version: "1.0.0"
  author: "refactor-test"
  tags: ["计算", "测试", "Skill+Script"]
  tools: ["local_calc_annual_return"]
---

# 本地财务计算（测试数据源 / Skill+Script 模式）

这是一个用于验证 **Skill + Script 接入模式** 的测试数据源：数据来源是一个纯 Python 脚本
（底层 SDK/函数），没有 MCP Server。它验证"新增数据源无需修改 Agent 核心代码"。

## 什么时候用

- 用户给出起始值、结束值、天数，要算年化收益率或涨跌幅。
- 只需要确定性计算、不需要联网取行情时。

## 可用工具（由 scripts/manifest.json 声明，底层调用本地脚本）

- `local_calc_annual_return`：按起止值和持有天数算年化收益率。

## 结果判读

- 返回 `annual_return_pct` 为百分比数值；`total_return_pct` 为区间总收益。
- 起止值必须为正数，天数必须大于 0。

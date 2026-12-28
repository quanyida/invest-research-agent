# REQ-AGENT-035：统一 Evidence 参考资料展示

基线 `977528f`（PR #48）；状态 DEV_DONE。

- Source 保留来源身份，Evidence 保留原始证据和引用，Presentation 仅供显示。统一 article/document/table/text/json 五种展示。
- 在 AKTools 完整响应仍可用时生成确定性、有大小上限并保留数字词法的 preview；历史 JSONB 和 SSE 使用同一份数据。
- 单独归档完整 MCP 返回；不改模型工具结果限长、证据编号、不迁移数据库、不改 Claim Checker 或 Calculation Receipt。
- 验收：100 行、超过 1,200 字的真实结构固定样本，20 行预览，原收全量可复核；支持可横向滚动的桌面/窄屏表格、刷新一致、历史回退、PDF 页链。
- 2026-12-28 v1 新增。

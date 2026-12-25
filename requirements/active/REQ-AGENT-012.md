# REQ-AGENT-012：接入官方 AKTools MCP

- 删除自建 AKShare 侧车和旧取数工具。
- 直接使用官方 AKTools 的三个只读 MCP 工具，复用 Run 权限、预算、超时和证据链。
- 未配置或连接失败不影响 Web Search、记忆和历史工具。不修改 System 或其他服务。
- 验收：检查模型工具 schema、真实 MCP 调用和失败行为；覆盖未配置、权限、预算、证据。

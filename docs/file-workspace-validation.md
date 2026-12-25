# REQ-AGENT-019 开发与验收

- 基线：main 128cde1。工作区独立分支，不改 API、Memory、数据库结构及现有服务环境。
- 变更：四个 AgentScope 工具（download_file / grep / read_file / list_files）、六种文件解析、会话隔离持久文件、按内容去重、版本和 TTL。原 read_filing_pdf 保留白名单及页级引用，复用 PDF 解析和已载入的官方 PDF 字节。
- Windows 完整回归：930 passed，2 skipped。覆盖 PDF/Office/文本、跨进程访问、隔离、过期、版本、网络拒绝及现有 PDF 工具。
- Windows 真实取证：先惠技术 688155 2022 正式年报。AKTools 检索接口与取数 → 下载巨潮 PDF（4,721,401 bytes）→ 下一 Run 恢复句柄 → grep 命中第 231 页 → read_file 返回 18,216,907.71 元和证据编号。没有在第二 Run 重复下载。
- 真实模型独立 AgentScope 验收：首轮真实 AKTools → download_file → grep → read_file，回答 18,216,907.71 元，引用第 231 页。第二轮 list_files → grep → read_file、无下载，回答同一金额，引用第 233 页。原独立脚本将第二轮页码硬编码为第 231 页，自动断言没有通过；第 233 页是年报另一处相同金额的有效披露。未以此宣称全站 API/Worker/模型端到端通过或生产多主机共享卷验收完成。
- Markdown/PPTX 工具链使用构造测试文件；扫描件 OCR 仍为可选能力，未执行真实 MinerU OCR 回归。共享卷配置与限制见 docs/file-workspace.md。

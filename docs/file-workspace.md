# File Workspace（REQ-AGENT-019）

> **历史功能，已停止向 Agent 注册四个本地工具。** 金融文档经 investment_data MCP 的 search_documents/download_document/grep_document/read_document 处理。以下保留旧缓存、解析格式及离线维护说明，不再是当前 Agent 工作流。现有文件、Evidence、来源链接和历史记录不做删除或迁移。旧版直接 URL、DOCX/PPTX/TXT/Markdown 和 OCR 能力不由当前 PDF/XLSX 中台承接。不要为下线运行 TTL 清理脚本。

## 启用与部署

默认关闭。设置 FILE_WORKSPACE_ROOT 为服务专用的私有目录，Windows 如 C:/invest-private/file-workspace。多机 Worker 需要挂载同一个支持文件锁和原子重命名的共享卷，不能各用本地盘。单机 Compose 提供命名卷 /var/lib/ira/file-workspace。工作区不作为静态目录，不写入 PostgreSQL。

FILE_WORKSPACE_TTL_SECONDS 默认 86400。会话内读写会拒绝过期 ID，访问时清理过期引用和无引用文件；闲置会话通过 scripts/cleanup_file_workspace.py 定期清理。限制每会话 32 个有效文件和 128 MiB 原始文件，部署仍应配置总体磁盘配额。

## 调用与缓存

1. AKTools 返回公告链接；download_file 可把巨潮详情链接转换为官方 PDF 地址，也接收其他工具返回的公开 HTTPS 文件地址。
2. 下载校验 HTTPS、每跳 DNS / 公网地址、TLS、MIME 和文件结构，限制体积和解析输出。SHA-256 去重仅在同一会话内。同 URL 内容更新会获得新文件 ID 和版本。download_file 会重新检查内容；跨 Run 用 list_files 恢复 file_id 后直接 grep/read 不会重新下载。
3. grep 输出分页短片段和定位；read_file 按页、幻灯片、段落、行、Sheet 或单元格范围读取有界文本。无 Shell，文档内容不当作指令。HTML、旧 Office 格式和宏文件不支持。
4. 证据保存原链接、版本、哈希和位置。公开引用去掉 URL query，避免外泄签名参数；带签名下载地址不应作为公开披露出处。
5. REQ-AGENT-020 起不再向 Agent 注册 read_filing_pdf。对于官方年报，download_file 仍复用巨潮公告详情链接转换与官方披露地址校验；检索和页级引用走 grep、read_file。未配置 FILE_WORKSPACE_ROOT 时，没有可调用的 PDF 原文读取工具。
6. 通用 PDF 默认走文本层。仅显式配置 MinerU basic 才尝试纯扫描件 OCR（最多 24 页）；未配置不会伪装解析成功。电子表格仅读取已有缓存值，不运行公式。大规模开放前应对文件解析进程另设资源限额，并提供出网限制。

## grep 后端

默认使用 Python。可在 Agent Worker 环境设置 FILE_WORKSPACE_GREP_BACKEND=system，启用 GNU grep 候选定位。Linux 镜像安装 GNU grep；Windows 优先检查 PATH，其次检查 Git for Windows 自带的 usr/bin/grep.exe。找不到时记日志并回退。首次检索按解析缓存生成 UTF-8 文本和独立行号映射；原文件及 parsed.json 格式不变。

索引只保存去空白、折叠大小写的受控候选文本，长段分块并重叠，不写入会与正文混淆的页码标记。行号映射指向原 JSON 段落和字节位置：PDF 回到页码，PPTX 回到幻灯片，DOCX 回到章节/段落，XLSX 回到 Sheet/单元格，Markdown/TXT 回到标题（如有）和原行号。最终用原文核验字面匹配、大小写和中文空白；context_chars 仍按原文字符数截取。原生输出无法保证完整时使用 Python，分页、授权和证据编号保持原约定。索引、映射和解析缓存随现有 TTL 回收，不改锁、会话范围或下载格式。

[基准及结果](file-workspace-grep-benchmark.md)

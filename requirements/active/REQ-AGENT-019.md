# REQ-AGENT-019：通用文件工作区

状态：DEV_DONE

从现有 AgentScope 工具接口接入 download_file / grep / read_file / list_files，支持 PDF、Markdown、TXT、PPTX、DOCX、XLSX。原公告 PDF 工具继续兼容，不新增独立服务、Shell 或数据库。

验收：定向验证 AKTools 详情链接到 PDF 证据、Markdown/PPTX 来源位置、跨 Run 和独立进程访问、越权拒绝、版本与过期、工具输出限制、网页跳转和 PDF 回归。真实模型端到端必须与本地配置验证，模拟工具不得计作真实模型结果。

配置和设计见 [File Workspace](../../docs/file-workspace.md)。

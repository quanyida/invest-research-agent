# 退役 Agent 本地 File Workspace 工具（2027-01-01）

基线：main `1925e0c00ad1332c22aea6f528e581d8ef4c6059`（PR61 合并提交）。

用户确认删除 download_file / grep / read_file / list_files，金融文档统一经 investment_data MCP。它们与金融中台文档发现、下载、搜索和读取功能重复；在真实研报 Trace ed9a78f13d98f9189eda777527ac47cc 中，list_files 仍作为另一条文档检索路径被调用。当前范围是退役四个 LLM 可调用工具，而非删除历史文件或拆除离线维护功能。通用 HTTPS 文件、DOCX/PPTX/Markdown/TXT 与可选 OCR 不属于现有 PDF/XLSX 金融中台契约，不再由这四个工具提供。

## 实际变更

- 删除 registry.yaml 中四个 Tool 注册与对应专用 tools/tool/file_workspace/adapter.py、__init__.py。
- 保留 file_workspace 底层历史缓存格式、离线读取/解析工具与历史维护脚本；不运行清理，不删除文件、DB、Evidence 或历史引用。既有旧名称的历史 Evidence/审计兼容逻辑保留。read_filing_pdf 原本就未向模型注册，不恢复。
- calculate_evidence、通用 Skill 阅读器、Memory/会话历史工具、41 个金融 MCP 和 93 个 typed views 均不改变。更新注册表文档及遗留配置说明。
- 历史 Schema fixture 原样保留；回归只排除用户明确退役的四个名字，保留其他 Schema 精确比较。旧通过 adapter 下载/grep/read 的专项调整为离线旧文件可读、旧读者复用原缓存、作用域隔离及退役工具不存在。新增 Chat/Research 实际 AgentScope model input 的 50 工具断言。

## 测试

- 真实运行中的中台 + 候选 ToolLoader 自省（不调用模型、不执行取数）：41 MCP + 9 本地/框架 Tool = 50；唯一生效 Skill research-document-workflow；四个旧工具不存在。
- 58 项注册、历史文件、原生 MCP、Evidence/引用专项通过。
- Windows + 隔离 PostgreSQL 16 全量回归：Agent/API/Eval/Trace 1267 passed（1 条既有依赖 warning）；金融中台 1530 passed；合计 2797 passed。生成检查全部通过（41 MCP / 93 typed views / 392/392 适配器；9 个兼容 Skill / 93 scripts）。
- 未重新运行真实 LLM；本次变更无需改变业务数据契约、Agent Loop、Guard、Memory、计算凭证或前端。不自动重启现有服务。

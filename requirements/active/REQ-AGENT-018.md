# REQ-AGENT-018：财报文本索引与可选 MinerU 解析

## 目标

保留 Agent 的只读工具 read_filing_pdf 与原始 PDF 页码引用。普通财报首次搜索用 PDFium 提取逐页文本，同一 Run 内复用最近一份财报的索引；pypdf 只抽取候选页或指定页的版式。不引入 Bash、Web Search、数据库变更或模型 System 注入。

## 可选 MinerU 后端

在独立 Python 3.12 环境安装 `mineru==4.5.2`，避免其依赖影响 Agent Worker。参见 [MinerU 官方安装文档](https://opendatalab.github.io/MinerU/quick_start/)。

在 **Agent Worker** 设置：

- `FILING_MINERU_PYTHON`：安装了 MinerU 的独立 Python 解释器绝对路径（Windows 为 `Scripts/python.exe`）。不设置时用默认轻量后端。
- `FILING_MINERU_TIER=flash`（默认），也可显式设为 `basic`。Flash 使用原生文字模式；扫描件用 Basic，模型需预先准备。应用不自动安装 MinerU，亦不在失败后悄悄切换后端。
- Worker 及其子进程需要可写的临时目录。解析仍受 `TOOL_TIMEOUT_SECONDS` 和 Run 剩余时间约束；复杂或首次拉取模型的任务先离线验证，再决定是否启用。不把解析超时标成未披露。

Worker 先以原有白名单下载文件，再以固定参数给本地 MinerU 临时文件路径，不把 URL、项目密钥或 shell 暴露给解析器。正常先用 PDFium 索引定位，仅把命中页交给 MinerU；明确页码时直接解析该页。缓存按原始物理页记录并返回有限片段，不向 LLM 发送全文。没有文字层且使用 Basic 时，关键字定位需要全文 OCR，长扫描件可能超过预算。

## 验收

- 默认后端与显式 MinerU 解析同一份先惠技术 2022 正报，不预填页码，搜索「一年内到期的租赁负债」能找到第 231、233 页及金额 18,216,907.71 元。
- 同一 Run 重复关键词和按页阅读复用缓存；测试空页、无命中、权限、下载限制与物理页号。
- 变更只进独立分支，未改本机正在运行的服务、数据库或 main。

## 本地验证记录（2026-12-25）

- 真实巨潮年报（288 页）：默认后端首次 5.70 秒，重复搜索 0.66 秒，指定页读取 0.66 秒；自然语言「一年内」可命中原表「1 年内」。关键词检索未预填页码。
- 使用项目真实模型和 AgentScope + read_filing_pdf 做单题验证：30.2 秒，回答金额正确且定位附注 43 / 47。模型输入含真实年报链接，未给页号和答案；不等同于完整 /chat 前端、AKTools 或全量 CFQA 验收。
- 回归：仅在测试进程显式设置 WEB_SEARCH_ENABLED=true，651 通过、2 跳过；默认关闭时 648 通过、2 跳过、3 个既有测试失败，均为测试预期工具列表含 Web Search。未改动版本复现三项失败。实际服务与配置未改动。
- 真正的 MinerU 4.5.2 Flash：同一个 read_filing_pdf 实测 13.53 秒（保留默认 30 秒预算），准确返回 PDF 第 231、233 页和 18,216,907.71 元；同一 Run 的重复搜索与定向读页均小于 0.01 秒。测试关闭 Flash 的版式置信度模型回退（MINERU_FLASH_LAYOUT_CONFIDENCE_THRESHOLD=0），未验证 Basic OCR 或全量 CFQA。整本 MinerU 推理在该机耗时 151.8 秒，未采用作为默认路径。

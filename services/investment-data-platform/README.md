# 投研金融数据中台：业务查询 API

单进程、回环地址、按需查询。独立于投研 API、Worker、Evidence 和 PostgreSQL。固定 AKShare 1.21.1 源码提交 `ab8af016925ab9aa0b02f366ac706e775cfa61b2`，范围仅为该提交的官方股票文档。

```powershell
cd services/investment-data-platform
uv sync
uv run python -m app.server
curl.exe http://127.0.0.1:8093/health
uv run pytest -q --confcutdir=.
```

MCP 使用 `http://127.0.0.1:8093/mcp`（stateless Streamable HTTP）。部署建议只在本机使用；不能暴露给不可信用户。数据根目录默认为当前目录下 `data/`；.env.example 列出可导出的变量。安装不替换 Agent 现有 AKShare 或环境，启用中台请看 Agent 工具注册说明。

- [架构、缓存和文件管理](docs/architecture.md)
- [30 个业务与文件接口及返回契约](docs/api-reference.md)
- [392 底层数据源到业务视图的映射台账](docs/business-interface-inventory.json)
- [官方接口清单](docs/akshare-stock-api-inventory.md)

安全边界：接口只在固定目录查找；禁止传凭据、文件路径和任意 URL；文件下载只接受发现阶段产生的可信引用 ID；只支持 PDF 和 XLSX（不支持 .xls）。本地磁盘占用与维护见 [文档存储维护](docs/document-lifecycle.md)。缓存及原始文档按查询保存，不预采集，也不是交易或行情数据库。
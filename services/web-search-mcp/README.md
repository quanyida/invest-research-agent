# web-search-mcp

独立的网页/新闻搜索 MCP Server，供 Agent 通过 Nacos 发现和调用。

## 后端选择

指定全国年度统计公报和单一报告年份时，优先从[国家统计局年度公报目录](https://www.stats.gov.cn/sj/tjgb/ndtjgb/)查找文章。目录发布日期和原文元数据须一致，查询中的完整发布日期也须匹配。返回原链接、发布日期、正文段落或带表头的表格行。按年份在服务进程内缓存一小时。不支持的年份、页面结构变化或官网超时走原有搜索，须检查返回的来源及版次。

示例查询为「国家统计局 2024年统计公报 2025年2月28日 表3 粗钢 钢材」。历史公报按报告年份定位，不受新闻时间窗口限制。

`WEB_SEARCH_PROVIDER=auto`（默认）按以下顺序选择：

1. `TAVILY_API_KEY` 已配置：Tavily Search API，覆盖通用网页。
2. `BOCHA_API_KEY` 已配置：博查 Web Search API，中文财经覆盖更好。
3. 都未配置：Google News RSS 兜底，仅新闻，无需 Key。

Key 只从环境变量读取，不会写入日志或仓库。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WEB_SEARCH_PROVIDER` | `auto` | `auto` / `tavily` / `bocha` / `google_news` |
| `TAVILY_API_KEY` | 空 | Tavily Key |
| `BOCHA_API_KEY` | 空 | 博查 Key |
| `WEB_SEARCH_MCP_HOST` | `127.0.0.1` | MCP 监听地址 |
| `WEB_SEARCH_MCP_PORT` | `8770` | MCP 监听端口 |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `15` | 上游请求超时 |

## 启动

```powershell
.\.venv\Scripts\python.exe services\web-search-mcp\server.py
```

MCP 端点：`http://127.0.0.1:8770/mcp`

## 注册到 Nacos

```powershell
.\.venv\Scripts\python.exe scripts\register_web_search_mcp.py
```

同名同版本重复执行会跳过；发布新版本：

```powershell
.\.venv\Scripts\python.exe scripts\register_web_search_mcp.py --version 1.0.1
```

## 工具

- `web_search(query, count=6, freshness="oneMonth")`
  - `count`：1-10
  - `freshness`：`oneDay` / `oneWeek` / `oneMonth` / `oneYear` / `noLimit`
## 时间范围

- `Tavily`：映射为 `days`。
- `博查`：直接透传 `freshness`。
- `Google News RSS`：映射为 `when:1d` / `when:7d` / `when:30d` / `when:1y`；`noLimit` 不加时间条件。

## 部署注意

- Nacos 里注册的 endpoint 必须能被**每个 Agent Worker 副本**访问；`127.0.0.1` 只适用于同机进程。
- 多副本生产建议把本服务独立部署为无状态服务，注册稳定的内网地址；不要让每个 Worker 各起一份后再共用一个 `127.0.0.1` 注册项。
- `TAVILY_API_KEY` / `BOCHA_API_KEY` 只放运行环境，不写入 Nacos 的 server specification。

# 注册中心驱动能力体系设计方案 v2（Nacos 直接作为控制面）

> 决策：控制面直接使用 **Nacos 3.3.1 AI Registry**，不再自建 toolhub 作为唯一事实来源。
> Skill 按 **交付物** 划分，不按数据源划分。
>
> 硬约束不变：新增 Skill / Tool / MCP 一律通过注册中心完成，不修改 `agent-service`、不重启。
>
> 本文所有 Nacos 接口与字段均按 `alibaba/nacos` tag `3.3.1` 源码与官方文档核对，未核实的点单独标注为"待验证"。

---

## 零、结论先行

| 问题 | 结论 |
|---|---|
| 控制面用什么 | Nacos 3.3.1（Skill Registry + MCP Registry + 统一资源搜索） |
| 工具怎么执行 | 全部走 MCP。Agent 只保留一个 MCP 执行器 |
| 存量 HTTP API 怎么办 | 两条路：自建薄 MCP Server，或 Nacos 声明 + Higress 协议转换 |
| 旧 toolhub / 静态工具代码 | 已彻底删除。Agent 只保留 Nacos 能力源与 MCP 执行器 |
| 还要不要 `TOOL_SPECS` | 不要，已删除 |
| 还要不要 `build_query()` 白名单 | 不要，已删除。参数由 MCP tool 的 `inputSchema` 约束 |
| 新增一个工具要改 Agent 吗 | 不要。注册 MCP Server 或新增 tool 即可 |
| 新增一个 Skill 要改 Agent 吗 | 不要。上传 ZIP 即可 |
| 最大代价 | 多一套 Nacos 集群（+MySQL），以及可选的 Higress；Nacos 不管执行、计费和租户授权 |

一句话架构：**Nacos 管"有什么"，MCP Server 管"怎么执行"，Agent 管"选哪个、什么时候调、怎么记"。**

---

## 一、职责边界

| 能力 | 归属 | 说明 |
|---|---|---|
| Skill 定义、版本、审核、分发 | Nacos Skill Registry | ZIP 包，内含 `SKILL.md` |
| Tool 定义、JSON Schema、启停 | Nacos MCP Registry | 以 MCP Server 为发布单位 |
| 工具执行 | MCP Server（数据面） | 独立进程/服务，可独立扩缩容 |
| 资源检索与路由 | Nacos 统一搜索 | 支持按自然语言查询 Skill / MCP |
| 租户可见范围 | Nacos 可见性 + 自有授权表 | Nacos 的 PUBLIC/PRIVATE 是按用户，不按业务租户 |
| 调用审计、计费、限流 | Agent + 自有 DB | Nacos 不记录业务调用 |
| 用户级记忆 | 现有 memory-service | 与能力注册无关 |

**明确不做的事**：不把业务调用日志写回 Nacos；不在 Nacos 里存上游明文密钥；不把 Agent 变成通用工作流引擎。

---

## 二、Nacos 3.3.1 事实核对

### 2.1 已核实的客户端接口

统一前缀：`http://<nacos>:8848/nacos/v3/client/ai`（默认 context path 为 `/nacos`）。

| 用途 | 方法与路径 | 返回 |
|---|---|---|
| 登录换 token | `POST /nacos/v3/auth/user/login` | `{accessToken, tokenTtl}` |
| Skill 分页搜索 | `GET /v3/client/ai/skills/search?namespaceId=&query=&tagsAll=&pageNo=&pageSize=` | `Result<Page<SkillBasicInfo>>` |
| Skill 下载 | `GET /v3/client/ai/skills?namespaceId=&name=&version=&label=&md5=` | ZIP 二进制；`304`；`ETag`、`X-Nacos-Skill-Md5`、`X-Nacos-Skill-Resolved-Version` |
| 统一资源搜索 | `GET /v3/client/ai/resources/search?namespaceId=&query=&resourceTypes=&tagsAll=&capabilitiesAny=&cursor=&limit=` | `Result<AiResourceSearchResponse>` |
| MCP 精确查询 | `GET /v3/client/ai/mcp?namespaceId=&mcpName=&version=` | `Result<McpServerDetailInfo>` |
| MCP 分页搜索 | `GET /v3/client/ai/mcp/search?...` | `Result<Page<McpServerBasicInfo>>` |

`Page<E>` 字段：`totalCount`、`pageNumber`、`pagesAvailable`、`pageItems`。
`Result<T>` 字段：`code`、`message`、`data`。

### 2.2 Skill 模型

`SkillBasicInfo` 只有四个字段：`namespaceId`、`name`、`description`、`updateTime`。
**结论：目录里拿不到 version、labels、tools。** 这些只能在下载 ZIP 后解析 `SKILL.md` 得到，或者从统一搜索的 `metadata` 里拿（待验证是否透出）。

Skill 生命周期（3.2.0 起支持）：

```text
draft -> reviewing -> reviewed -> online -> offline
```

同一 Skill 同时只能有一个工作版本（draft/reviewing/reviewed）。发布后内容不可改，改动必须新建版本。`latest` 标签自动指向最新 online 版本。支持自定义标签（`stable`、`canary`），**下载接口支持 `label` 参数**。

### 2.3 统一搜索模型（关键）

`AiResourceSearchItem` 字段：

```text
namespaceId, resourceType, resourceName, resourceVersion, displayName,
description, tags[], capabilities[], representativeQueries[],
metadata{}, createTime, updateTime, score
```

`resourceTypes` 取值：`skill`、`mcp`、`prompt`（源码常量 `AiResourceConstants`）。

这是本方案最重要的接口：**一次调用就能拿到"有哪些能力、各自版本、标签、能力词、代表性问法、相关度分"**，可以直接作为 Agent 的能力目录。

Nacos 对 Skill 的索引文本来自 `SKILL.md`，会抽取 frontmatter 的以下键（源码 `SkillMarkdownSearchTextExtractor`）：

```text
name, description, trigger, triggers, tag, tags, capability, capabilities,
usecase, usecases, use_case, use_cases, template, variable, variables,
tool, tools, resource, resources
```

正文只取标题和短段落，最多 8 段、每段 1000 字符。**因此 `SKILL.md` 的 frontmatter 写法直接决定检索质量**，不是可有可无的装饰。

搜索还支持 `tagsAll`（业务标签全匹配）与 `capabilitiesAny`（能力词任一匹配），以及游标分页 `cursor` + `limit`（上限 100）。

### 2.4 MCP 模型

`McpServerDetailInfo` 继承 `McpServerBasicInfo`，关键字段：

```text
name, protocol, frontProtocol, description, version,
versionDetail{version, is_latest},
remoteServerConfig{frontEndpointConfigList[], exportPath},
backendEndpoints[], frontendEndpoints[],
toolSpec{tools[], toolsMeta{}, securitySchemes[]},
resourceSpec, allVersions[]
```

`McpTool`：`name`、`description`、`inputSchema`、`outputSchema`、`meta`、`annotations`。
`McpToolMeta`：`enabled`、`invokeContext`、`templates`。
`McpEndpointInfo`：`protocol`、`address`、`port`、`path`、`headers[]`。

**Agent 拿到的就是 MCP 原生工具定义**，可直接转 `ToolDefinition`，不需要自定义的中间协议。

### 2.5 已确认的限制

| 限制 | 影响 | 应对 |
|---|---|---|
| Skill 目录只有 name/description | 首屏无法看到 tools/version | 详情按需下载；或用统一搜索的 metadata |
| MCP 查询只支持 `version`，不支持 `label` | MCP 无法按标签灰度 | 灰度用"版本号 + 配置映射"；Skill 才用 label |
| `toolsMeta.enabled` 在客户端详情里是否被过滤 **待验证** | 可能拿到已禁用工具 | 接入时验证；未过滤则 Agent 侧按 `toolsMeta` 过滤 |
| 无 Python SDK（AI 资源） | 必须手写 REST 客户端 | 封装 `NacosClient`，只暴露 6 个方法 |
| 3.3 默认开启客户端鉴权 | 匿名读 AI 资源默认关闭 | 服务账号 + token 自动续期 |
| 统一搜索依赖索引就绪 | 索引未建好时可能空结果 | 降级到 `/skills/search` 关键词检索 |

### 2.6 存量 API 转 MCP 的真相

Nacos 只做**控制面声明**：把服务、工具、参数、协议转换配置存下来。
真正把 HTTP 请求翻译成 MCP 调用的是 **Higress AI 网关**（`higress.mcpServer.enable=true`）。没有 Higress，声明不会自己变成可调用的 MCP Server。

这条路的优点是零代码；代价是多一个网关组件和一份 Redis（MCP 会话保持）。

---

## 三、目标架构

```text
┌──────────────────────────────────────────────────────────────┐
│ 控制面：Nacos 3.3.1                                           │
│  Skill Registry（ZIP + 版本 + 标签 + 审核）                    │
│  MCP Registry（Server + Tool + Schema + 端点 + 版本）           │
│  统一搜索（skill / mcp，按语义或标签）                          │
└───────────────┬──────────────────────────────┬───────────────┘
                │ ① 目录（5s 轮询/游标）          │ ② 详情（触发时拉）
┌───────────────▼──────────────────────────────▼───────────────┐
│ 数据面：agent-service（无状态，多副本）                         │
│  CapabilitySource → Catalog → Skill 选择 → 上下文注入           │
│  RunContext（锁版本）→ MCP Executor → 审计                     │
└───────────────────────────┬──────────────────────────────────┘
                            │ ③ MCP 调用（streamable http / sse）
        ┌───────────────────┼────────────────────┬──────────────┐
   ┌────▼─────┐      ┌──────▼──────┐      ┌──────▼──────┐  ┌───▼────┐
   │ ifind    │      │ tushare     │      │ web search  │  │ 内部数据 │
   │ MCP      │      │ MCP wrapper │      │ MCP wrapper │  │ MCP     │
   └──────────┘      └─────────────┘      └─────────────┘  └─────────┘
```

三条通道必须分离：

1. **目录通道**：只取 `resourceName / description / version / tags / capabilities / score`，KB 级。
2. **详情通道**：Skill ZIP（含正文与脚本）、MCP tool schema，MB 级，触发时取。
3. **执行通道**：MCP 协议，与注册中心解耦。

---

## 四、核心契约

### 4.1 Skill 包规范

Nacos 的 Skill 就是一个 ZIP，根目录必须有 `SKILL.md`：

```text
stock.one_pager/
├── SKILL.md
├── references/
│   └── checklist.md
└── scripts/            # 可选，仅沙箱执行
    └── build.py
```

`SKILL.md` 模板（frontmatter 字段与 Nacos 索引键对齐）：

```markdown
---
name: stock.one_pager
description: 当用户要求快速了解一家公司的业务、财务、风险与结论时，生成一页纸个股简报
triggers:
  - 一页纸
  - 快速看看这家公司
  - 公司基本面怎么样
capabilities:
  - 个股基本面
  - 财务摘要
  - 风险提示
usecases:
  - 用户给出股票名称或代码，要求快速判断是否值得进一步研究
tools:
  - ifind.stock_basic
  - ifind.stock_financial
  - web.search
tags:
  - deliverable:one_pager
  - domain:stock
---

# 个股一页纸

## 适用
...

## 不适用
完整估值模型、长篇深度报告。

## 步骤
1. 拉取基础信息与最新财务
2. 计算同比/环比
3. 输出四段：业务 / 财务 / 风险 / 结论

## 输出要求
- 必须带 as_of
- 每个数字必须能追溯到工具返回
```

约束：

- `description` 必须写"什么时候用"，不是"这是什么"。
- `triggers` 写用户原话，不写内部术语。
- `tools` 用 `server.tool` 或 `server.*` 形式，供 Agent 收窄工具集合。
- 单个 Skill 包建议 < 2 MB；脚本必须声明用途。
- 不要在 Skill 里写死数据源 URL 或密钥。

### 4.2 Tool 契约

Tool 就是 MCP tool，不做二次包装：

| Agent 字段 | 来源 |
|---|---|
| `name` | `<mcp_name>.<tool_name>` |
| `description` | `McpTool.description` |
| `parameters` | `McpTool.inputSchema` |
| `provider` | `mcp` |
| `channel` | MCP Server 的业务标签（如 `ifind`） |
| `timeout` | Server 级默认 + tool 级覆盖 |
| `cache_ttl` | Skill 或 Server 元数据声明，默认 0 |

`inputSchema` 直接作为函数调用 schema 注入模型，不再维护第二份参数定义。

### 4.3 统一输出信封（保留）

```json
{
  "ok": true,
  "data": {},
  "as_of": "2026-12-06T15:00:00+08:00",
  "source": "ifind",
  "citations": [],
  "truncated": false,
  "cost": {"upstream_calls": 1}
}
```

投研场景 `as_of` 与 `source` 必填。MCP 返回原文时由 Agent 侧补 `as_of`（取工具返回字段或调用时间），不允许留空。

### 4.4 能力目录模型（Agent 内部）

```python
@dataclass(frozen=True)
class CapabilityItem:
    kind: str            # skill | mcp
    key: str
    version: str
    description: str
    tags: tuple[str, ...]
    capabilities: tuple[str, ...]
    metadata: dict
    score: float = 0.0
```

目录只保留"能放进上下文的一行"，正文与 schema 不进目录。

---

## 五、Agent 运行时改造

### 5.1 能力源

Agent 只保留一个能力源，不再抽象双实现：

```python
class NacosCapabilitySource:
    def refresh(self, *, force: bool = False) -> bool: ...
    @property
    def degraded(self) -> bool: ...
    def skill_refs(self) -> list[SkillRef]: ...
    def catalog(self) -> list[dict[str, Any]]: ...
    def mcp_configs(self) -> list[MCPServerConfig]: ...
```

旧的 `HubSync`、`CAPABILITY_SOURCE` 切换、Toolhub 回退已删除。
### 5.2 Nacos 客户端要点

| 事项 | 做法 |
|---|---|
| 认证 | 启动时 `POST /v3/auth/user/login`，缓存 `accessToken`；401 时重新登录一次并重试 |
| 目录刷新 | `GET /v3/client/ai/resources/search?resourceTypes=skill,mcp&limit=100`，用 `cursor` 翻页 |
| 目录降级 | 搜索失败或空结果时保留上一次快照；单条 MCP 详情失败时保留上一次配置 |
| Skill 下载 | 带本地 `md5`，命中返回 `304`，不覆盖本地文件 |
| 解压 | 拒绝绝对路径、`..`、符号链接；限制单文件与总解压体积 |
| MCP 端点 | 优先 `frontEndpointConfigList`，按 `protocol` 补 scheme；为空则用 `remoteServerConfig` / `localServerConfig` |
| 工具过滤 | 按 `toolsMeta[tool].enabled=false` 生成 `disable_tools` |
| 超时 | 目录 3s，详情/ZIP 10s；ZIP 大小受 `NACOS_SKILL_MAX_BYTES` 限制；失败不阻塞主流程 |

### 5.3 刷新与缓存

| 缓存 | 键 | 失效条件 |
|---|---|---|
| 目录 | 全局 | 5s TTL，或 revision/内容哈希变化 |
| Skill ZIP | `(name, resolved_version, md5)` | 下载返回 200 且 md5 变化 |
| Skill 正文 | 物化后的目录 | ZIP 变化 |
| MCP 详情 | `name@version` | 5min TTL；版本变化立即失效 |
| 工具 schema | `(mcp_name, version, tool)` | 随 MCP 详情失效 |

目录刷新失败时沿用本地快照；本地快照也没有时，Skill 与 MCP 均为空，走无工具路径，不回退仓库 `skills/`，也不允许启动失败。

### 5.4 版本锁定

每轮 run 开始时固定：

```python
ctx.catalog_revision = source.revision
ctx.skill_versions = {item.key: item.version for item in selected_skills}
ctx.mcp_versions = {srv.name: srv.version for srv in selected_servers}
```

本轮内所有详情拉取和工具调用都带这个版本，避免"选 skill 时是 v1、执行时变 v2"。

### 5.5 每轮流程

```python
catalog = source.catalog()                       # 轻量
skills  = route_skills(question, catalog)        # 统一搜索 + 本地重排
allowed = narrow_tools(catalog, skills)          # 按 skill.tools 前缀
ctx.inject(render_catalog(skills, allowed))      # 只注入一行式目录

# 模型选中某个 skill 后
path = source.skill_detail(skill.key, ctx.skill_versions[skill.key])
ctx.load_skill_body(path)

# 模型调用工具时
server = source.mcp_server(tool.server, version=ctx.mcp_versions[tool.server])
result = mcp_executor.call(server, tool.name, args)
```

### 5.6 Skill 路由策略

两级：

1. **召回**：`/resources/search?query=用户问题&resourceTypes=skill&limit=20`。
2. **重排**：用 `trigger`、`capabilities`、`description` 做规则加权；同分时按 `tags` 命中数与更新时间。
3. **兜底**：召回为空时用全量目录做关键词匹配；再为空则不注入 skill，走通用工具。

不在 Agent 里做 embedding。语义检索交给 Nacos，规则重排保证可控。

---

## 六、Skill 按交付物拆分

### 6.1 拆分原则

- 一个 Skill = 一个**可验收的交付物**，不是一次数据查询。
- 交付物必须有稳定的输出结构（章节、字段、必带引用）。
- 数据源变化不应导致 Skill 变化；数据源通过 `tools` 声明。
- 同一交付物只允许一个 Skill，避免"个股简报 / 个股一页纸 / 公司速览"三份重叠。

### 6.2 首批清单

| Skill | 交付物 | 典型输入 | 依赖工具 | 验收 |
|---|---|---|---|---|
| `stock.one_pager` | 个股一页纸 | 股票名/代码 | 基础信息、财务、行情、新闻 | 四段齐全、数字带 as_of |
| `stock.earnings_review` | 业绩点评 | 股票 + 报告期 | 财报、公告、一致预期 | 超预期/低预期有归因 |
| `stock.deep_dive` | 个股深度报告 | 股票 + 关注点 | 财务、公告、行业、可比公司 | 有估值与风险章节 |
| `industry.landscape` | 行业格局 | 行业名 | 行业数据、公司列表、新闻 | 有产业链与竞争格局 |
| `macro.daily_brief` | 市场晨报 | 日期 | 指数、宏观、要闻 | 按资产类别分节 |
| `portfolio.review` | 持仓复盘 | 持仓列表 | 行情、财务、新闻 | 有归因与调仓建议 |
| `event.impact` | 事件影响分析 | 公告/新闻链接 | 公告、行情、可比事件 | 有传导链与情景假设 |
| `screening` | 条件选股 | 筛选条件 | 财务、行情、行业 | 返回名单 + 命中理由 |

### 6.3 不放进 Skill 的东西

- 单个数据接口的调用说明（那是 Tool 的 description）。
- 与交付物无关的通用投研知识（放 references，按需读）。
- 会随行情每天变化的结论（那是运行时输出，不是 Skill 内容）。

---

## 七、工具化与 MCP 化

### 7.1 现有工具的归宿

| 现有 | 现状 | 目标 |
|---|---|---|
| ifind | 已有 MCP 端点（`IFIND_MCP_URL`） | 注册进 Nacos，Agent 从 Nacos 发现 |
| tushare | 进程内 HTTP 调用 | 薄 MCP Server（一个文件、一个 tool 集合） |
| web search | 进程内 Tavily 调用 | 薄 MCP Server，或保留为平台内置工具（见 7.4） |
| 内部数据 API | 无 | Higress 声明式转换，或薄 MCP Server |

### 7.2 两条接入路径

**路径 A：自建薄 MCP Server（推荐给核心数据源）**

- 一个进程只包一个上游，工具名与上游一一对应。
- 优点：可控、可单测、可独立限流；不引入网关。
- 成本：每个数据源一份代码，但代码在 Agent 之外，符合硬约束。

**路径 B：Nacos 声明 + Higress 转换（推荐给长尾/内部 API）**

- 在 Nacos 控制台填写服务、工具、参数、`协议转化配置`。
- 优点：零代码，业务方自助。
- 成本：需要 Higress + Redis；排障链路更长。

建议：核心 3 个数据源走 A，长尾走 B。不要为了"统一"把核心链路压到网关上。

### 7.3 新工具接入 SOP（不改 Agent）

1. 在 MCP Server 侧新增 tool，或新部署一个 MCP Server。
2. 在 Nacos 创建/更新 MCP 定义，填 `name`、`description`、`inputSchema`、端点。
3. 提交审核 → 发布 → `latest` 指向新版本。
4. Agent 下一个刷新周期（≤5s）自动发现。
5. 若该工具属于某个交付物，更新对应 Skill 的 `tools` 列表（也是注册中心操作）。

全程没有 `agent-service` 的代码变更。

### 7.4 为什么不"全量 MCP 化"到极端

MCP 解决的是**进程边界与协议统一**，不解决：

- 渠道归因（哪个数据源、哪次调用、多少钱）；
- 结果缓存语义（行情 3s、财报 1 天）；
- 租户级鉴权与配额；
- 严格参数校验与错误码归一。

这些仍在 Agent 的 `ToolRuntime` 里做。因此"全量 MCP"指的是**定义与传输统一**，不是"把运行时治理也交出去"。

web search 这种平台级、无租户差异、强缓存的能力，可以保留为内置工具；是否 MCP 化按运维成本决定，不影响硬约束（新增业务工具仍然零改码）。

---

## 八、多租户与授权

### 8.1 隔离层级

| 层级 | 载体 | 说明 |
|---|---|---|
| 环境 | Nacos namespace | `dev` / `staging` / `prod` |
| 业务域 | Nacos 业务标签 | `domain:stock` / `domain:macro` |
| 租户 | 自有 `tenant_capability` 表 | 哪个租户能用哪些 skill/mcp/version |
| 用户 | 现有用户体系 + memory-service | 个性化记忆，不进 Nacos |

**不要一个租户一个 namespace**：Nacos namespace 数量增长会拖慢控制台与权限管理，且跨租户共享资源要复制多份。

### 8.2 授权判定

```text
可见 = Nacos 可见性允许
     ∧ 租户授权表允许（tenant_id, resource_type, resource_key, version_range）
     ∧ 资源状态为 online
     ∧ （可选）标签命中 tenant:<id>
```

Agent 拉目录时带租户上下文，先在本地过滤，再注入模型。工具调用前再过一次 `ToolRuntime.authorize()`，防止模型幻觉调用未授权工具。

### 8.3 密钥

- Nacos 里只放 `secret://` 引用或环境变量名，不放明文。
- MCP Server 的凭据由部署侧注入（K8s Secret / 环境变量）。
- 若必须用 Nacos 端点 `headers` 传凭据，接入时确认 Nacos 的加密能力（`encryptData` / `securitySchemes`），并限制该 namespace 的读权限。

---

## 九、版本、灰度、回滚

| 机制 | Skill | MCP |
|---|---|---|
| 版本号 | 语义版本，发布后不可改 | 同上 |
| 默认标签 | `latest` 自动指向最新 online | `latest` 自动指向最新 online |
| 自定义标签 | 支持（`stable` / `canary`），下载可带 `label` | 客户端查询不支持 label，只能指定 `version` |
| 灰度 | 按租户哈希选 label | 按租户映射到 version（配置表） |
| 回滚 | 把 `stable` 指回旧版本 | 把租户映射指回旧 version |
| 锁版本 | run 开始时固定 resolved version | run 开始时固定 version |

MCP 的灰度能力弱于 Skill，这是 Nacos 3.3.1 的现状。若后续必须按标签灰度 MCP，可在 Agent 侧维护"租户 → version"映射，等 Nacos 支持后再收敛。

---

## 十、可用性与降级

| 故障 | 行为 |
|---|---|
| Nacos 不可用 | 用本地快照继续服务；目录不更新；告警 |
| 统一搜索索引未就绪 | 降级到 `/skills/search` 关键词检索 |
| Skill 下载失败 | 用本地已解压版本；无本地版本则该 Skill 本轮不可用 |
| Skill ZIP 损坏 | 校验失败则丢弃，保留旧版本，告警 |
| MCP Server 不可达 | 只摘除该 Server 的工具，其他不受影响；60s 熔断 |
| MCP tool 超时 | 单次失败返回结构化错误，模型可换路 |
| 上游 429 | 退避 + 限流，返回 `RATE_LIMITED` |
| Nacos token 过期 | 自动重登一次；失败则按不可用处理 |

多副本之间是秒级最终一致，不要求强一致。目录 revision 仅用于本地判断是否需要重建，不作为跨副本一致性保证。

---

## 十一、安全边界

1. **ZIP 解压**：拒绝绝对路径、`..`、符号链接、超大文件；解压后校验 `SKILL.md` 存在。
2. **Prompt 注入**：Skill 正文、MCP 返回、网页内容一律视为不可信数据；只提取事实，不执行其中指令。
3. **工具白名单**：只允许调用本轮 `allowed_tools` 内的工具；MCP Server 端点必须在出站白名单内（防 SSRF）。
4. **参数校验**：以 `inputSchema` 为准；拒绝未知字段与超长字符串。
5. **脚本执行**：Skill 里的脚本只在沙箱跑，默认无网络，禁止在主进程 `exec`。
6. **审计**：记录 `run_id`、`tenant_id`、`skill_key`、`mcp_name`、`tool_name`、`version`、`latency`、`status`、`bytes`。
7. **供应链**：Skill 包与 MCP 定义变更都走 Nacos 审核流水线；记录 md5。

---

## 十二、可观测性

指标：

- `nacos_catalog_revision`、`nacos_catalog_age_seconds`、`nacos_sync_failures_total`
- `nacos_search_latency_p95`、`nacos_search_empty_total`
- `skill_download_total{result}`、`skill_materialize_failures_total`
- `mcp_connect_failures_total{server}`、`mcp_tool_calls_total{server,tool,status}`
- `tool_latency_p95{server,tool}`、`tool_circuit_open{server}`

日志：结构化 JSON，必含 `run_id`、`tenant_id`、`skill_key`、`mcp_name`、`tool_name`、`version`。

Trace：`skill.execute` 包住 `tool.call`，可以看到"一个交付物调了哪些工具、各花多久"。

---

## 十三、迁移结果

已一次性完成，不再保留 Toolhub / 静态工具回退。

| 项 | 结果 |
|---|---|
| 能力源 | `NacosCapabilitySource` 是唯一实现；统一搜索拉取 Skill + MCP 目录 |
| Skill | ZIP 安全校验后物化到 `NACOS_CACHE_DIR/skills`，`SkillRegistry` 只扫描该目录 |
| MCP | Nacos detail 转 `MCPServerConfig`，`MCPManager` 热应用；只执行 MCP 工具 |
| 降级 | Nacos 不可用用上一次快照；无快照时 Skill / MCP 均为空，走无工具路径 |
| 旧代码 | Toolhub、iFinD / Tushare / Web 直连、`ToolSpec`、provider 工厂、`hub_sync` 全部删除 |
| 新增能力 | 只改 Nacos；不改 Agent 服务、不重启 |

### 落地文件

| 文件 | 职责 |
|---|---|
| `packages/nacos_client.py` | 登录、统一搜索、Skill ZIP、MCP detail |
| `agent_service/core/nacos_source.py` | 目录同步、ZIP 物化、MCP 转换、快照 |
| `agent_service/mcp/manager.py` | 接收 Nacos 产出的 `MCPServerConfig`，热加载 |
| `agent_service/tools/tool_registry.py` | 只接收 MCP 工具定义，跳过非 MCP 定义 |
| `agent_service/skills/registry.py` | 只读 Nacos 物化目录，不回退仓库 `skills/` |
| `agent_service/worker/runner.py` | 周期 `refresh()` 后始终 `apply_configs()`；Manager 初始为空也必须加载快照 |
## 十四、验收测试

| 类型 | 用例 |
|---|---|
| 单元 | token 过期重登；ZIP 解压路径穿越；`304` 不覆盖本地；MCP 端点拼接 |
| 集成 | 上传新 Skill → 5s 内被检索到并注入；新增 MCP tool → 下一轮可调用 |
| 回归 | 现有 27 个工具输出与改造前字段级一致 |
| 故障 | Nacos 停机走本地快照；搜索索引空走关键词；MCP 单点故障不影响其他工具 |
| 灰度 | 租户 A 命中 `canary`，租户 B 仍用 `stable` |
| 安全 | 恶意 ZIP；Prompt 注入文本；未授权工具调用；SSRF 端点 |
| 压测 | 100 并发下目录刷新、ZIP 下载、工具调用 P99 |

---

## 十五、风险与开放问题

1. **Nacos 3.3 AI API 仍在演进**（ARD/RAD、Agent 管理 API 都在 3.3 调整）。必须锁版本，并把所有 Nacos 调用收口到一个客户端类，升级只改一处。
2. **统一搜索的召回质量未实测**。需要拿真实投研问题跑一批，比较"统一搜索"与"关键词 + 规则"的命中率，再决定默认策略。
3. **MCP 无 label 灰度**。短期用租户→version 映射；长期看 Nacos 是否补齐。
4. **Higress 的运维成本**。若长尾 API 不多，优先写薄 MCP Server，不要为了"零代码"引入网关。
5. **多租户授权不在 Nacos**。这是有意为之：Nacos 的权限模型面向"用户/资源"，不是"业务租户套餐"。自建一张表更简单，也更容易做计费。
6. **Skill 粒度**。按交付物拆，首批 8 个；新增前先问"这是不是一个可验收的交付物"，否则并入现有 Skill 的 references。
7. **Nacos 服务端要求 Java 17**，生产建议 3 节点 + MySQL 8；单机只用于开发。

---

## 附录 A：配置项

```dotenv
NACOS_ENABLED=true
NACOS_SERVER_ADDR=127.0.0.1:8848
NACOS_CONTEXT_PATH=/nacos
NACOS_NAMESPACE=prod
NACOS_USERNAME=agent-service
NACOS_PASSWORD=***
NACOS_ACCESS_TOKEN=              # 可选，优先于用户名密码
NACOS_CATALOG_TTL_SECONDS=5
NACOS_DETAIL_TTL_SECONDS=300
NACOS_TIMEOUT_SECONDS=3
NACOS_DETAIL_TIMEOUT_SECONDS=10
NACOS_CACHE_DIR=                 # 可选，默认 .cache/nacos
NACOS_SKILL_MAX_BYTES=2097152
```
## 附录 B：接口清单（按调用频次）

| 频次 | 接口 | 用途 |
|---|---|---|
| 5s | `/v3/client/ai/resources/search` | 目录 |
| 触发时 | `/v3/client/ai/skills?md5=` | Skill ZIP |
| 5min / 触发时 | `/v3/client/ai/mcp?mcpName=&version=` | MCP schema 与端点 |
| 按需 | `/v3/auth/user/login` | token |
| 降级 | `/v3/client/ai/skills/search`、`/v3/client/ai/mcp/search` | 关键词检索 |

## 附录 C：与旧自建注册中心方案的差异（旧方案已删除）

| 维度 | 旧自建方案（已删除） | Nacos 方案 |
|---|---|---|
| 版本 | 无 | 有（语义版本 + 标签） |
| 审核 | 无 | draft/reviewing/reviewed/online/offline |
| Skill 分发 | 自建 detail 接口 | 标准 ZIP + md5 + 304 |
| 工具定义 | 自建 ToolSpec | MCP 原生 schema |
| 检索 | 自建 capability 选择 | Nacos 统一搜索（含语义索引） |
| 控制台 | 自建 | Nacos 控制台 |
| 租户授权 | 无 | 仍需自建（不变） |
| 运维 | 一个 Python 服务 | Nacos 集群 + MySQL（+ 可选 Higress） |
## 附录 D：实际部署与验证记录（2026-12-06）

### 部署环境

| 项目 | 值 |
|---|---|
| 主机 | 阿里云 ECS `8.163.5.209` |
| 系统 | Alibaba Cloud Linux 3 x86_64 |
| JDK | 17 |
| 内存 | 1.8 GB |
| Nacos | 3.3.1，安装于 `/opt/nacos` |
| 托管 | systemd `nacos.service`，已 `enable` |
| JVM | `-Xms256m -Xmx512m -Xmn128m`，Metaspace 上限 256m |
| 端口 | `8848` Server API、`8080` Console、`9848/9849` gRPC |

管理员账号为 `nacos`，随机密码保存在服务器 `/root/nacos-admin-credentials.txt`（权限 `600`），未写入仓库。

### 网络访问

阿里云安全组未放行 `8848/8080` 公网访问，本机通过 SSH 隧道使用：

```powershell
ssh -N -L 8848:127.0.0.1:8848 -L 8080:127.0.0.1:8080 root@8.163.5.209
```

隧道建立后项目配置使用 `NACOS_SERVER_ADDR=127.0.0.1:8848`。当前联调隧道是临时进程，机器重启后需重新建立；生产环境应改为 VPC 内网直连并启用 TLS，不建议向公网开放 Nacos 端口。

### 本次联调修正

- `NacosClient.login()` 的 `tokenTtl` 按秒处理，不再误当毫秒，避免 15 秒重复登录。
- 统一资源搜索的 `resourceTypes` / `tagsAll` / `capabilitiesAny` 改为可重复数组参数，`limit` 限制在 1～100 并支持 `nextCursor` 翻页。
- `NacosCapabilitySource` 在版本未变时也会同步搜索结果的描述、标签和能力，修复同版本重新发布后元数据不更新的问题。
- Nacos 3.3.1 统一搜索返回的 `description` 实际取自版本 `commitMsg`；发布 Skill 时应把 `commitMsg` 写成能力摘要，不要写“initial upload”之类流水账。
### 已验证

- `POST /nacos/v3/auth/user/login` 登录成功，`globalAdmin=true`，`tokenTtl=18000` 秒。
- `GET /nacos/v3/client/ai/resources/search` 可正常返回资源目录。
- `skills/ifind-finance-data` 已打包上传为版本 `1.5.1`，`autoPublishIfNew=true` 首发上线。
- 搜索可返回 `skill/ifind-finance-data/1.5.1`，下载接口返回合法 ZIP。
- `NacosCapabilitySource.refresh(force=True)` 成功物化到 `.cache/nacos/skills/ifind-finance-data/SKILL.md`。
- `SkillRegistry` 可从 Nacos 物化目录加载该 Skill。
- 项目测试：`pytest tests`，`437 passed`。

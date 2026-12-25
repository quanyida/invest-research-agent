# 固定工具与工作流 Skill

固定工具的运行时声明在根目录的 `tool_configs/<name>/http.json`，不依赖任何 `SKILL.md`。
参照 [web-search](../tool_configs/web-search)。
目录名使用小写字母、数字和短横线。AgentScope 以 FunctionTool 执行，权限由现有白名单和 Run 身份控制。
固定工具的名称、描述和入参仅由 Toolkit 放在请求的 `tools` 字段，不再在 System 末尾注入工具指引。

仓库默认不附带工作流 Skill。需要时由部署方放置自定义工作流： `skills/<name>/SKILL.md`，front matter 至少包含 name 和 description。
初次请求只发送简介；模型需要时通过 AgentScope 的 Skill 工具读取正文。
`SKILL_CONTEXT_ENABLED=false` 仅关闭工作流说明，不关闭固定工具。
目录不存在或为空时，不向模型发送工作流目录或 Skill 读取工具。容器部署需要时，将已审核的目录以只读卷挂载到 Worker 的 `/app/skills`；源码部署可直接使用项目下的 `skills/`。放到工作流目录里的 `http.json` 不会被执行或注册。

## 声明 HTTP 工具

http.json 支持多个操作，名称全局唯一。只允许 GET 查询参数或 POST JSON，路径必须在部署方只读清单内。禁止动态 URL、自定义请求头和脚本。

```json
{
  "version": 1,
  "operations": [{
    "name": "demo_lookup", "description": "查询示例目录",
    "service": "demo", "method": "GET", "path": "/lookup",
    "parameters": {
      "type": "object", "additionalProperties": false,
      "properties": {"query": {"type": "string", "minLength": 1}},
      "required": ["query"]
    },
    "body": {"q": "$args.query", "limit": 5},
    "response": {"results": "$response.items"}
  }]
}
```

映射仅取顶层字段。缺省可选入参不发送，Schema 的 default 先填充再校验。禁止远程 Schema 引用。公开网页使用 results 列表，条目含 title、url、content 或 snippet、published_date 或 published_at。私有召回使用内置 memory、api 连接，用户、租户和会话身份由当前 run 提供，不能放入参数或 body 映射。

## 2. 审核连接与本地文件

在 Worker 的受控配置中设置连接与密钥。内置 tavily 只允许 POST /search，需要 TAVILY_API_KEY。memory 使用 MEMORY_SERVICE_URL，api 使用 API_SERVICE_URL 和 AGENT_INTERNAL_TOKEN。Memory Service 只开放内网 8765，配置它访问 API 的内部凭证，不再部署 8766 或独立搜索服务。不要把密钥写进工具文件。

新增公开服务的配置示例中，DEMO_TOKEN 是密钥环境变量名。只授权已确认没有写操作的接口。生产外部地址使用 HTTPS，执行器禁止重定向。已有连接与已授权路径可直接复用。

```dotenv
SKILL_SERVICES_JSON={"demo":{"url":"https://example.org","allow":["GET /lookup"],"token_env":"DEMO_TOKEN"}}
```

## 3. 部署与回退

将审核过的声明放在 tool_configs/<name>/http.json，仅允许部署方修改。每个文件上限 2 MiB，禁止符号链接。按目录名排序加载，重名操作会导致后加载的包被跳过。查看 Worker 日志中的 Skipping local tool 和本轮 plan.allowed。

API 与 Worker 使用同一版目录。自定义服务需在两端配置相同的服务名称和路径白名单，令牌值只交给 Worker。源码部署下一轮重新发现文件，修改环境变量后重启。容器部署重新构建并更新镜像。回退时恢复上一版目录或镜像，无需数据库迁移。

## 升级

旧自定义 HTTP 声明如在 `skills/<name>/http.json`，请将其迁移到 `tool_configs/<name>/http.json`。
原有 `SKILL_SERVICES_JSON` 接口、连接白名单和密钥变量仍可用；不需要数据库迁移。
## AKShare：官方 AKTools MCP

不再使用自建取数服务或旧的 AKShare HTTP 操作。清理 `SKILL_SERVICES_JSON` 中原有的 `akshare` 项，其他项保留。

在独立的 Python 环境中部署 [AKTools](https://github.com/akfamily/aktools)，例如：

```sh
pip install aktools==0.1.14 akshare==1.20.94
python -m aktools --host 127.0.0.1 --port 8080
```

Worker 配置 `AKTOOLS_MCP_URL=http://127.0.0.1:8080/mcp` 后重启。分容器部署时填写 Worker 可达的私有服务地址；令牌通过 `AKTOOLS_MCP_TOKEN` 提供（非回环地址带令牌时要求 HTTPS）。不设 URL 则关闭。服务不可达时保留原有工具。不要将服务暴露在公网。

Agent 读取官方 MCP 的工具描述和参数，直接调用 `search_interfaces`、`describe_interface`、`get_data`，不加载 Skill、不改 System。接口目录和字段说明不算财务数据；取数成功的结果进入证据链，模型仍需核对报告期、口径和单位。公开接口只传证券和数据查询参数，不传私人信息。

仅使用 AKTools 取公开资料时，设置 `WEB_SEARCH_ENABLED=0` 后重启 Agent Worker；该开关从工具列表中移除 Web Search，不影响历史或记忆。默认开启以兼容已有部署。AKTools 接口按问题选择：标准指标优先结构化接口；指定版本、原文或页码先定位公告，只有目录链接时明确未取得正文。

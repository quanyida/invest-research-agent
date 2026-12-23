# HTTP Skill 发布与回退

REQ-AGENT-002。API 和 Worker 从仓库根目录的 skills/ 读取工具。AgentScope 2.0.12 用 LocalSkillLoader 读取说明，用 FunctionTool 和 ToolMiddlewareBase 执行只读操作。无须为新增能力编写 Python。

## 1. 编写两份 UTF-8 文件

参照 [web-search](../skills/web-search) 或 [memory-recall](../skills/memory-recall)。目录名使用小写字母、数字和短横线。SKILL.md 的 front matter 必须包括同名 name、带引号的版本和 description。正文写清使用条件、证据核验、空结果和错误处理。

```markdown
---
name: demo
version: "1.0.0"
description: 查询示例公开目录
---
调用 demo_lookup。仅引用实际返回的条目，空结果说明未查到。
```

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

将审核过的两份文件放在 skills/<name>/，仅允许部署方修改。每个文件上限 2 MiB，禁止符号链接。按目录名排序加载，重名操作会导致后加载的包被跳过。查看 Worker 日志中的 Skipping local skill 和本轮 plan.allowed。

API 与 Worker 使用同一版目录。自定义服务需在两端配置相同的服务名称和路径白名单，令牌值只交给 Worker。源码部署下一轮重新发现文件，修改环境变量后重启。容器部署重新构建并更新镜像。回退时恢复上一版目录或镜像，无需数据库迁移。

## 可选：SEC 财报原件与本地计算

- SEC 财报读取：在 API 和 Worker 的部署设置中同时提供 `SEC_EDGAR_USER_AGENT`，使用运营方批准的组织名称和技术联系邮箱。未设置时不注册，不影响原 Tavily 链路。只查询 SEC 公开已提交的 10-K / 10-Q；输出区分财报期末与申报日期，且附实际原件位置。未命中片段不等于公司未披露。开发测试使用本地合成 HTTP 响应；开启生产前要单独确认真实官方接口和超时回退。
- 本地财务运算：`FINANCE_CALCULATOR_ENABLED=1` 时注册；默认关闭。只做白名单里的确定性运算，不执行模型生成代码。结果不是外部事实或引用，来源仍是输入的题设或合规证据。不要将数值单位或报告期元数据委托给计算器猜测。

两个开关都不修改数据库。调整部署变量后重启服务；关闭即可回退。

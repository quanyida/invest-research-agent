# HTTP Skill 发布与回退

REQ-AGENT-001。Worker 仅从 Nacos 获取 Skill，仓库中的目录是发布源。AgentScope 2.0.12 用 LocalSkillLoader 读取说明，用 FunctionTool 和 ToolMiddlewareBase 执行只读操作。无须为新增能力编写 Python。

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

## 2. 审核连接与发布包

在 Worker 的受控配置中设置连接与密钥。内置 tavily 只允许 POST /search，需要 TAVILY_API_KEY。memory 使用 MEMORY_SERVICE_URL，api 使用 API_SERVICE_URL 和 AGENT_INTERNAL_TOKEN。Memory Service 只开放内网 8765，配置它访问 API 的内部凭证，不再部署 8766 或独立搜索服务。不要把密钥写进 ZIP。

新增公开服务的配置示例中，DEMO_TOKEN 是密钥环境变量名。只授权已确认没有写操作的接口。生产外部地址使用 HTTPS，执行器禁止重定向。已有连接与已授权路径可直接复用。

```dotenv
SKILL_SERVICES_JSON={"demo":{"url":"https://example.org","allow":["GET /lookup"],"token_env":"DEMO_TOKEN"}}
```

在仓库根目录运行打包预检，脚本名沿用历史入口，对所有 Skill 通用。预检不联网。

```powershell
python scripts/register_web_search_skill.py --name web-search --dry-run
python scripts/register_web_search_skill.py --name memory-recall --dry-run
```

审核两份源文件并独立保存输出的 SHA-256。ZIP 根目录只能有这两个文件。版本不可复用。把下例占位符替换为对应 ZIP 的 64 位小写十六进制摘要。更新环境后滚动重启 Worker，确保进程读到新配置。升级时同时保留上一个可信版本，以便回退。

```dotenv
SKILL_TRUST_JSON={"web-search":{"1.0.0":"<web摘要>"},"memory-recall":{"1.0.0":"<memory摘要>"}}
```

## 3. 发布、验收与回退

在获授权的发布环境中，确认 Nacos 命名空间和版本，再去掉 dry-run 参数执行相同命令。该脚本会上传并强制发布，不能作为连通性检查。Nacos 必须按原始 ZIP 字节下发。若平台重打包，独立下载、核对内容与元数据后再批准新摘要。

Worker 启动和每个目录刷新周期检查新版本。校验失败保留仍可信的上个快照，首次失败不提供对应能力。网络异常时沿用缓存，成功查询确认下线后移除。缓存默认位于 .cache/nacos/verified，部署时只允许 Worker 写入。修改版本后检查日志中的 skill rejected 和 nacos_catalog_failed，并核对新会话 plan、工具结束事件及证据引用。检查无结果不产生引用，跨用户查询不返回他人内容。

回滚时将 Nacos 指向先前受信任的版本。紧急撤销时从可信配置移除对应版本并重启 Worker。无需数据库迁移。

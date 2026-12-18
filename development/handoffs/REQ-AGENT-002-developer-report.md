# 开发交付报告 · 本地工具目录

- REQ-ID 为 REQ-AGENT-002
- 分支为 feature/REQ-AGENT-002
- 实现提交为 b9d10795ea88f16c9988b4d3869bb5ac0377e0f1

## 实现内容与修改文件

| 文件 | 变更 | 验收结果 |
|---|---|---|
| packages/local_skills.py、agents/capability.py、api/routes/catalog.py | 新增与修改 | 两端使用相同的本地元数据与 HTTP 操作校验，发现两个包、七项操作 |
| packages/nacos_client.py、core/nacos_source.py、scripts/register_web_search_skill.py | 删除 | 移除远程发现、发布、缓存及 Worker 轮询 |
| 配置、Dockerfile、启动脚本及 docs/http-skills.md | 修改 | 镜像包含本地工具目录 |
| tests/test_local_skills.py 等 | 新增与迁移 | 覆盖本地发现、冲突、非法文件、目录展示及工具执行，退役远程协议测试 |

## 数据库变更
无。回滚需恢复上一版代码、对应部署配置及工具来源。

## 架构决策
用户批准以本地文件替代远程注册中心，见 [规格](../../requirements/active/REQ-AGENT-002.md)。保留 HTTP 服务、参数白名单和身份注入。

## 测试情况
在仓库根目录配置 PYTHONPATH 包含根目录和两个服务目录，使用独立临时目录运行以下测试，85 项通过。

```text
python -m pytest -q -p no:cacheprovider --basetemp=.runtime/test-REQ-AGENT-002 tests/test_local_skills.py tests/test_http_skills.py tests/test_tool_quota_removal.py tests/test_chat_context.py tests/test_research_split.py tests/test_worker_drain.py tests/test_worker_sweep_interval.py tests/test_worker_heartbeat_fence.py tests/test_source_naming.py tests/test_run_worker_finalize.py tests/test_sync_chat_proxy.py
```

隔离 AgentScope 会话使用原问题“京东方我记得和英伟达有合作”，关闭本轮持久化，实际调用 memory_search 和 web_search，均为 ok，verify 通过，done 正常。重启后 8000 和 8001 就绪，Worker 已启动。

## 已知问题与风险
未验证 Docker 构建和完整浏览器流程。本地 .env 旧配置已不被读取。工具文件需限制写权限，多实例须部署相同目录。Tavily 仍需密钥和联网。

## 下一步建议
WorkBuddy 独立验证普通聊天、深研引用、目录增删和多实例一致性。

# 单机中台架构

```text
Agent Skill -> fixed Script dispatch -> typed loopback MCP business query
  -> validated business view -> private Catalog/AKShare adapter
  -> whole normalized snapshot + SQLite TTL cache
  -> subject/date/field filter, source projection, business pagination
  -> Agent MCP governance -> immutable source parts -> RunResult Evidence
  -> approved document link -> reference_id -> validated download
       -> raw file (SHA-256 dedup) + SQLite metadata -> PDF / XLSX parser
       -> locator grep -> attributed read -> Agent's existing Evidence middleware
```

## 结构化缓存

键包括 provider、官方函数、固定目录提交、接口分类/契约和排序后的有效参数（包括可确定默认值）；分页参数不纳入，先存完整标准化结果，再进行业务级筛选、排序和分页；同源不同字段视图共享原始缓存。SQLite 使用 WAL，过期项不读，写入时清理；同进程同键加锁。接口级 cache_policy 决定时长：实时行情 30 秒，分钟行情 60 秒，当期资金流 120 秒，历史行情和历史资金流 1800 秒，财报与股东资料 3600 秒，公司资料 1800 秒，无法确认时默认 600 秒。字段或类型契约有异常的结果不写缓存。读取异常可以回源；没有 Redis 或跨进程缓存协调，不多 Worker 部署。

## 文件存储

发现接口将官方返回的文档记录映射为本地引用。下载服务只接受内部引用 ID，执行 URL 验证、类型与大小校验和内容哈希。DNS 解析一次，只拨已校验的数字公网地址，并核对实际 TCP 对端；DNS 等待纳入原 45 秒总下载期限，进程最多四个系统查询，饱和即失败。超时后丢弃迟到结果，不建立 TCP；TLS SNI、证书验证和 HTTP Host 仍使用原域名，不走代理、不跟随重定向。原文件、解析状态、版本和来源分别保存，不能因解析失败撤销原件。搜索用于定位；读取用于取得带页码或 Sheet/行号的正文，证据登记仍由 Agent 负责。保留所有可能被历史证据引用的版本；磁盘统计和保守清理见[文档存储维护](document-lifecycle.md)。

**DNS 长时间阻塞的运维处理。** 每个进程同时最多有 4 个未完成的系统 DNS 解析任务，解析等待计入原有 45 秒总下载期限。超时仅结束请求对解析结果的等待；迟到结果不会触发 TCP 连接。若 4 个解析任务均长期阻塞，新下载请求会立即收到 `Document DNS resolver is busy`，不再排队。当前实现不能强制终止系统 DNS 调用；如果它们一直不返回，需要重启受影响的进程以释放解析名额，并排查系统 DNS。建议采集包含 `resolver is busy` 的下载错误，在日志和运维监控中统计重复出现的次数并对持续饱和告警。

## 时限

MCP 等待有硬上限，两秒内不能获得运行槽就返回 BUSY。至多四个并发阻塞操作，超时后槽位等底层调用实际结束才释放，避免重试把上游压垮。个别 AKShare 接口内部 HTTP 不能被 Python 线程取消，服务不承诺终止正在运行的上游调用。网络验证报告中记录接口级失败/超时。
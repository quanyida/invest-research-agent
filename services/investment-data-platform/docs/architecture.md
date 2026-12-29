# 单机中台架构

```text
Agent Toolkit / Skill -> loopback MCP
  -> Catalog (pinned Doc + source schema)
  -> AKShare callable -> normalize -> SQLite TTL cache -> bounded response
  -> approved document link -> reference_id -> validated download
       -> raw file (SHA-256 dedup) + SQLite metadata -> PDF / Excel parser
       -> locator grep -> attributed read -> Agent's existing Evidence middleware
```

## 结构化缓存

键为 provider、官方函数、固定目录提交和排序后的有效参数（包括可确定默认值）；分页参数不纳入，先存完整标准化结果再切片。SQLite 使用 WAL，过期项不读，写入时清理；同进程同键加锁。实时行情 60 秒，资金流 120 秒，指定的历史行情 1800 秒，财务 3600 秒，其他默认 600 秒。读取异常可以回源；响应区分命中、空数据及错误。没有 Redis 或跨进程缓存协调，不多 Worker 部署。

## 文件存储

发现接口将官方返回的文档记录映射为本地引用。下载服务只接受内部引用 ID，执行 URL 验证、类型与大小校验和内容哈希。原文件、解析状态、版本和来源分别保存，不能因解析失败撤销原件。搜索用于定位；读取用于取得带页码或 Sheet/行号的正文，证据登记仍由 Agent 负责。

## 时限

MCP 等待有硬上限，两秒内不能获得运行槽就返回 BUSY。至多四个并发阻塞操作，超时后槽位等底层调用实际结束才释放，避免重试把上游压垮。个别 AKShare 接口内部 HTTP 不能被 Python 线程取消，服务不承诺终止正在运行的上游调用。网络验证报告中记录接口级失败/超时。
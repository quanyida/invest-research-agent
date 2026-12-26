# REQ-AGENT-021：File Workspace 原生 grep 对照

状态：DEV_DONE。生产默认仍为 Python：真实语料对比未发现值得切换的延迟收益。保留 GNU grep 为显式选项，便于复现实验。

- 不改四个工具的调用约定、AgentScope 注册、解析器、引用或会话生命周期。
- 受控索引及映射文件随原文缓存淘汰。缺 GNU grep、异常输出或不适合无损预选的查询时使用原 Python 搜索。
- 兼容性和基准见 [验收记录](../../docs/file-workspace-grep-benchmark.md)。

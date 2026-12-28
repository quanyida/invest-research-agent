# REQ-AGENT-030：可追溯计算凭证

状态：DEV_DONE

- 新增 Run-bound calculate_evidence，支持 sum、mean、add、subtract、multiply、divide、percentage_change、weighted_mean。仅用当前 Run 的合法原子事实；模型不能提供输入数值、表达式或代码。
- 凭证包含有序输入、来源、权重（如有）、表达式、哈希、结果、单位、精度、Run 和版本。固定 Decimal，内部精度 72，输出最多 8 位小数，ROUND_HALF_EVEN。
- Checker 从原证据重建输入和凭证，只有引用匹配且同口径不冲突才判 recomputed。source 与 linked 的旧规则保留。
- 复用 Evidence JSONB 和现有事务；仅成功落库后发送可用凭证。历史消息可读回完整凭证和原证据，不新增 DB 表或迁移。
- 验收包括真 Toolkit/Collector 的固定样本，SQL 事务回滚、历史重放、跨租户隔离、全量回归。不改回复，不运行代码、线上模型或上游请求。

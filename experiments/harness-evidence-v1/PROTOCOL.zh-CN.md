
# Harness Evidence v1：预注册与运行协议

## 发布门（在评测新改动前固定）

1. 对冻结的 investment_capability_v1 全部 48 题评分。原问题、期望、适用维度、权重、配对算法、Qwen3.6-flash 裁判与无外部证据处理均不修改。两边答题模型完全相同：deepseek/deepseek-v4.1-flash-1214；temperature=.2、thinking=false、8,192 输出 Token；普通聊天 180s、3 步、8 次工具预算；上下文、端点、超时也记入清单。
2. 现行门槛：两个独立完整的真实 48/48 配对批次，各批投研减普通均分至少 **+1.0** 且各批的 95% 题级配对 bootstrap 下界 **>0**。bootstrap 为 Random(21)、10,000 次、双侧百分位区间。两个批次必须是同一冻结候选版本和同协议；新库、新账号、不同观测摘要，不复用回答或裁判缓存。未完成或单次突破不能通过，展示全部尝试而非只挑最好的一次。
3. 两组唯一外部数据操作都是 Tavily web_search；原裁判只识别 web_search，禁止把 SEC-only 或其它新外部检索暗中纳入这一主门。产品组保留生产提示、Skill、状态/事件与内部历史工具，普通组仍是中立提示、进程内、仅 Tavily；这衡量**端到端产品差距**，不能单独归因为某个 Harness 改动。若另做因果测试，需在两个可对照的生产版本用同一可用 registry、同源快照和仅一个变化，另报，不混入主门。
4. 所有外部搜索都仍是真实动态结果，同等访问不保证同材料。线上时延包含调度/队列/落库，仅作描述。题干/期望不得用于生产优化；不得在工具描述、合规策略里硬编码题号、题设标记或已知题目答案。Tool trace 与正文分开，裁判分与人工复算分开。C 类至少附逐题“固定计算完整 / 来源支持独立”审计。对未评分、服务配额和搜索失败如实列出分母与阻塞。

## 固定种子回归 vs 隔离留出

- 快速且免费：回放原 48 冻结台账验证算术；另外写小的通用合成回归覆盖数值与单位、省略题设、时期/归属、外部证据仅支持一个子主张、依据不足正确保留和正文同时有两种矛盾结论。合成回归只验证检测能力，不宣称真实模型质量。
- 在候选提交冻结前，可由独立评审在工作树与产品开发线程之外密封 ≥24 条新题（A/B/C 各≥8）。不只换代码或缩放数字：重选公司、期间、证据来源、正反方向、报告期及 A/C 的计算结构，且对照有证据/无证据两种材料。B/C 证据使用可追溯的独立原始资料快照，真值与候选输出分开；仅发布哈希、组别、生成日期和审计手续。持有独立评审先锁规则，再揭题；若泄露或依据题库反复调优，作废重封。可追加作独立外推诊断，本 v1 门槛仍优先要求两批 48 完整独立运行，不以小样本补偿失败。
- 如环境相同需做 before/after：用各自冻结 SHA、同安装依赖和同一份服务配置启动隔离栈，fresh conversation，原 48 无写入历史或记忆，原问法/顺序/分片数一致。若做冻结检索版，应同时回放**两边共同可访问**的固定资料库；不能拿某个历史运行返回过的查询与实时路径直接相比。该数据快照路径尚未实现为本 runner 的运行模式。

## 入口

    python experiments/harness-evidence-v1/run_live.py --out <unique-scratch> --env-file <root-env> --memory-env <memory-env> --pg-bin <pg-bin> --confirm-live
    python experiments/harness-evidence-v1/judge_paired.py --live <scratch>/live --scores <scratch>/scores --memory-env <qwen-judge-env>
    python experiments/harness-evidence-v1/summarize.py --live <scratch>/live --scores <scratch>/scores --protocol <scratch>/protocol.json --out <new-report>
    python experiments/harness-evidence-v1/gate.py --run <report1>/pairs.jsonl <scratch1>/protocol.json --run <report2>/pairs.jsonl <scratch2>/protocol.json

真实操作先核对 Tavily 配额，两组异常不得替换为 Mock 或伪造来源。调度按相同分片批次完成，两次用不同实验目录和全新数据库；生产用户文件不被触碰。公布脱敏分数/明细和稳定报告，不将抓取正文、密钥或整份运行日志提交到代码库。

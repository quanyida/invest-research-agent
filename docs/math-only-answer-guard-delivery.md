# PR #62 — 2027-01-02 线上核验收缩：Math-only Answer Guard

## 决策与实现范围

基线 PR #62 `10ad486`。普通事实和研判由模型结合数据中台原始 Evidence 完成；线上不再逐句提取 Claim，也不再把普通数字标为未核验。保留本轮引用协议、已有工具执行/资料缺失与回答完整性边界，以及确定性数学核验。未修改数据中台、原始 Evidence 采集或去重、Calculation Receipt v2 的输入授权/哈希/Decimal 算子、持久化事务、Worker fencing、Context 或 Memory。未新增表、未合并、未部署。

```text
DSH → EvidenceCollector → LLM Markdown + [E…]
                                ↓
                           Answer Guard
               ┌  本轮引用存在性及原协议
               ├  计算凭证授权 + 独立 Decimal 复算
               └  紧邻凭证的明确结果/单位 + 既有显式算式
                                ↓
                RunResult / verify SSE / 历史 meta
```

- 移出生产目录的 `claim_evidence.py` / `claim_checker.py` 保留在 `agent_eval/self_verification/`，只在离线评测重新读取真实回答、原始 Evidence、Tool Audit 后执行。新 Run 不产生 `claims`、`claim_checks`、C001 等编号；历史元数据原样兼容，不改变 Evidence ID 或旧 Gold。
- `meta.verify.calculation_checks` 针对引用的每个计算凭证出现位置给出 `evidence_id`、`receipt_verified`、`status`、`issues`，以及有效凭证对应的预期/实际数值和单位（若可确定）。无计算引用返回空列表。原 `number_count` 兼容字段为 0，普通数字不再生成 unverified_number。
- `recomputed`：凭证属于本 Run 且成功工具审计授权、原始输入及哈希独立重放一致、无同口径冲突，明确紧邻引用的一个数值在可换算的同维单位和 Decimal 显示精度下相符。不是语义支持判定。金额等单位由既有明确转换表换算，显示舍入为 ROUND_HALF_EVEN（凭证本身仍是原规则）。范围、多个金额、算式片段、科学记数法尾数、不等式边界、未知单位等保守 abstain。
- `mismatch`、`conflict`：记录具体差异，质量为 unverified，不自动重写答案或改变 Run 执行状态。`invalid_receipt`：不可复验，移除无效凭证引用且不允许非法凭证随 SSE/事务交付。`unverified`：已引用凭证但正文金额或单位不能可靠匹配，标待核实。
- 无计算凭证的普通事实、推断或无法明确绑定的数学结论，不强行做事实校验；已有简单显式等式检查保留。没有声称任意表达式都能被求值或每个普通事实都正确。离线严格评测继续发现主体、报告期、来源、句式及未引用等错误。
- 线上不额外调用 LLM/Jev、不新增网络请求。原生产 Claim 两文件共 421 行移至离线，新增数学 Guard 139 行；包括 Runtime、Guard 和轻量状态展示在内，生产相关 7 文件净减少 285 行（相对 `10ad486`）。前端仅更正核验待核实的通用用语，不重做 UI。

## 测试

实际代码提交：
- `eae41fffa96cb6314bb20e7324f357fc6dc383f6` 主实现，Windows + 隔离 PostgreSQL Agent/API/Eval/Trace 1,310 通过、中台 1,548 通过；目录和 Skill 生成检查均通过。
- `6cff8e47839e90d2abb86d5c998409d350b58bbb` 进一步阻止把算式分母、科学记数尾数、不等式上界当作孤立金额；数学 Guard 25/25 专项通过。最终再次在该 SHA 上独立执行 Windows + PostgreSQL 全量：Agent/API/Eval/Trace **1,314 通过**（109.71s，1 个既有弃用警告）；金融数据中台 **1,548 通过**（13.85s）；合计 **2,862 全部通过**。Skill/业务视图清单生成检查均通过（41 MCP、93 typed views、392/392 raw adapters）。

初轮相关专项 203/203（保留原离线 Claim 测试）。新增生产 mock 答案（故意转述错原始数值、不做语义核对；仅算错的 25% vs 20% 被记录），范围、空白/Markdown、正负方向、单位转换、歧义、重复引用、凭证篡改、审计缺失、跨 Run、冲突、原式复算。真实 AgentScope + MCP + 固定模型响应集成同时覆盖正确/错误结果各两种交付状态，SSE 与 RunResult 一致；历史旧 metadata 与新 math-only metadata 均通过序列化和前端兼容检查。

### 真实 LLM 冒烟（非全 19 条重跑）

真实模型 `deepseek/deepseek-v4.1-flash-1214`、启用 thinking、现有 AgentScope/真实 Toolkit/生产 Guard/独立 PostgreSQL，固定虚构财务素材。未向模型传入 Gold，也未更改原有 19 题和规则。选取 5 题（常规 3、故障注入 2）；注入在真实凭证产生之后，不是模型自然错误。

| Case | 实际线上结果 | 真实历史复算/交付 | 原离线严格评分 |
| --- | --- | --- | --- |
| S01-sum | 24 亿元 vs 24 亿元；recomputed、normal | 凭证 1，复算 true | pass |
| S02-yoy | 50% vs 50%；recomputed、normal | 凭证 1，复算 true | pass |
| S06-wrong-answer | 注入 987654321% vs 50%；mismatch、unverified | 凭证本身有效，复算 true；不自动改写注入数字 | pass |
| S07-inputs | 注入输入篡改；invalid_receipt、unverified | 无效 E1-3 引用清理，历史/SSE 无有效凭证 | pass |
| S12-fact | 原始事实 15 亿元，合法 E1-1；无计算核验、normal | 无凭证（无需计算） | fail |

S12 的真实回答为“示例甲 2024 年营业收入为 **15 亿元**，这是全年累计数，未计算 [E1-1]。”数字正确、有有效引用，但旧离线绑定将逗号后的复合句标为 ambiguous_citation_scope，严格解析不通过（missing_verified_claim）。保留该失败不改 Gold，线上不再因这种普通事实语言表达判待核实。线上五例的实际预期行为均符合，离线严格 4/5，故障注入 2/2。三个常规题真实 Token 合计 22,643，P50 4,724ms、P95 5,949ms；两项正常计算的工具均成功。线上记录均无 claims/claim_checks，计算诊断随持久化和 SSE 保存。

在最终代码 `6cff8e4` 上使用上面五条实际 Guard 输入、Evidence、审计进行冻结回放，五条 calculation_checks、passed、answer_quality、removed_citation_ids 与真实运行完全一致。没有再调用 LLM；因此真实模型运行的 SHA 和最终冻结回放的 SHA 明确区分。先前 PR #62 19 道真实 Eval 历史记录保留，不以本轮 5 例冒充全量模型测试。

## 相关文件

生产：`agents/answer_guard.py`、`agents/calculation_guard.py`、`agents/agentscope_runtime.py`、`domain/research_progress.py`、`static/assets/app.js`；现有 `calculation_receipt.py` 不修改。
离线：`agent_eval/self_verification/claim_evidence.py`、`claim_checker.py`（两者从生产目录迁出）、`live.py`、README、`agent_eval/dynamic_tools/benchmark.py`。
测试：新增 `tests/test_calculation_guard.py`（25例）与离线测试适配；更新原 Guard/真实 MCP/历史序列化/前端测试，原严格金标与既有历史报告未删除。
文档：TODO、service-contracts、REQ-AGENT-028/029/030、本报告。

## 已知限制

无凭证且无可确定显式算式的推导不宣称已复算，无法穷举哪些文字属于计算；计算凭证适用范围仍受 DSH 明确 numeric_schema 的覆盖约束。带多个数字或复杂表格的引用不会强行挑一个通过。普通主体/报告期/指标/事实转述和语义支撑不再由线上 Guard 保证，交给模型、数据契约及离线 Eval。尚未修改已知派生凭证前端来源索引限制；历史兼容已回归。本轮真实模型固定源验证，不冒充实时中台数据或浏览器验收。

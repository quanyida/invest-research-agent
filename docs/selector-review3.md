# PR #56 第三轮 Code Review 修复报告

基线 `31e3159`，原分支 `feature/llm-financial-tool-selector`，独立 Windows 工作树；保持 Draft、不合并、不部署。Jev 四维 40/30/20/10、综合及 relevance 最低 70、初始 Top 5、AKShare 官方搜索、392 Catalog、金融数据中台、Agent Loop 和原 Answer Eval Gold/严格判定均不变。

## 1. 根因与修复

|问题|根因|最小修复|
|---|---|---|
|正常空结果绕过70|select 将空结果等价技术失败，toolkit 无条件候选兜底|显式 selection_outcome：selected/no_qualified_tools/no_candidates/technical_failure。正常空结果与无候选不退化；超时、异常、非法评分和预算不足才允许旧候选 fallback。已合格名单不能被低分工具重填。|
|激活首位错误|只按 native rank 1 判断已覆盖|正向检查数据集描述、目标字段、参数名称/enum、行情周期/市场显式不相容、当前 Run 实际 ToolRecord 失败/空/返回字段不匹配。不能确认适用即允许继续发现；按字段适配优先安排替代候选；不把任意候选视作已完成取证。|
|initial_limit 未落实|min(5,total_limit,top_k) 漏掉本轮 cap|min(5,cap,剩余总量,top_k)，成功与技术降级同一上限。实际 Toolkit 注册测试 1/2/3 每档。|
|超过8项静默失去|requirements() 返回 [:8]|完整解析、每次最多8需求、其余放 Run-local pending 队列；系统提示与工具结果报告待处理数，query=continue_pending_requirements 分批继续；总工具 cap 仍有效，达到上限明确提示兼容工具。指标 requirement_count/processed/deferred/pending 与 requirements_truncated，不上传需求原文。|
|Audit/Timeline 错配|名称+状态贪心，重复调用可能拿后一个结果|优先用 collector step 和 native Tool Call ID；发现开始用 ID；验证参数、状态及同次 Evidence ID 的原始目标字段、值、标签。历史缺 ID 时只承认完整顺序同构且原始 Evidence 来源步可证，保守拒绝歧义；同一模型轮不可证明先取得数据。|

语义边界：词法需求识别及字段适配不等价于金融事实语义验证。未知字段、变体字段、语义别名、复杂期间仍可能误扩大召回，不应误禁扩展。分批状态仅 Run 内保存，不自动绕过 14 个总工具限制；已处理需求表示执行搜索，不代表已注册或已取到数据。Jev 正常空结果的 selection_success 表示评分协议成功，不代表研究问题已解决。

## 2. 历史14次重新核对（原始文件只读）

重新读取 `coverage-C.jsonl`，结果 [review3-historical-necessity.json](selector-eval/review3-historical-necessity.json)：14/14 未补齐必要接口；12/14 可确认全部需求已先取得原子数据。S11 只证明 N2；S25 无足够先行证据，保留 unknown。不因后来成功而倒推之前成功；旧记录没有原生调用ID/全部参数，用完整一致顺序和证据原始步保守关联。旧14次数量与12/14结论不变。

## 3. 真实 30 题 C3 与强制缺口

固定合成 fixture，非现实上市公司财务数据。真实项目 .env DeepSeek 与 TypeSafe Jev（相同 gateway URL/KEY），真实 AgentScope Loop、原始 AKShare 搜索和隔离本地 HTTP MCP。正式 C3 jobs=2，S18/S19 selector_top_k=1 独立另跑，原 30 题 Gold 不动。只比较实际返回 usage；未知不填0，耗时是运行观测，不做严格因果归因。

|指标|C2（原记录）|C3（新30题）|
|---|---:|---:|
| completed | 30 | 30 |
| strict | 28 | 25 |
| evidence | [60,60] | [60,60] |
| initial_tools | {"n":30,"mean":2.17,"p50":2.0,"p95":5} | {"n":30,"mean":2.07,"p50":1.5,"p95":5} |
| initial_max | 5 | 5 |
| selector_outcome | {"historical":30} | {"selected":27,"technical_failure":3} |
| fallback | {"timeout":4} | {"timeout":3} |
| main_tokens | {"n":30,"mean":36478.13,"p50":14039.5,"p95":162531} | {"n":30,"mean":31346.8,"p50":15124.5,"p95":112522} |
| selector_tokens | {"n":26,"mean":3863.38,"p50":3667.0,"p95":8526} | {"n":27,"mean":3787.93,"p50":3323,"p95":9148} |
| total_tokens | {"n":26,"mean":38083.65,"p50":19853.0,"p95":129646} | {"n":27,"mean":36906.37,"p50":20257,"p95":113331} |
| selector_ms | {"n":30,"mean":2601.1,"p50":2194.39,"p95":5038.34} | {"n":30,"mean":2424.82,"p50":1891.81,"p95":5020.73} |
| elapsed_ms | {"n":30,"mean":27241.7,"p50":14430.0,"p95":95907} | {"n":30,"mean":26396.4,"p50":16367.0,"p95":99250} |
| first_data_ms | {"n":30,"mean":7825.5,"p50":6094.0,"p95":16500} | {"n":30,"mean":7746.97,"p50":6742.0,"p95":15625} |
| initial_coverage | [60, 60] | [60, 60] |
| top20_recall | [60, 60] | [60, 60] |
| jev_recall | [52, 60] | [52, 60] |
| runtime_found_all_gaps | [0, 0] | [0, 0] |
| runtime_targeted_recall | [0, 0] | [0, 0] |
| initial_selected_registration | [52, 52] | [52, 52] |
| runtime_registered_all_gaps | [0, 0] | [0, 0] |
| runtime_registration_success | [0, 0] | [0, 0] |
| data_satisfaction | [60, 60] | [60, 60] |
| repeat_active_exact | [0, 14] | [0, 11] |
| ineffective_discovery | [14, 14] | [11, 11] |
| confirmed_unnecessary | [12, 14] | [10, 11] |

成对真实总 Usage（均正常完成）：{"ids": ["S01", "S02", "S03", "S04", "S05", "S06", "S08", "S09", "S10", "S11", "S13", "S14", "S15", "S16", "S17", "S18", "S20", "S23", "S24", "S25", "S26", "S27", "S28"], "C2": {"n": 23, "mean": 40435.22, "p50": 19927, "p95": 129646}, "C3": {"n": 23, "mean": 32024.52, "p50": 20026, "p95": 111922}}

严格失败：S04、S09、S15、S16、S18（25/30，较 C2 28/30 下降3题）。S04/S15/S16/S18 的固定值正确且存在对应 Evidence，但原严格分句规则未识别有效的值与引用同句关联；S09 将 ISO 日期 2022-04-17 表达为“2022年4月17日”，原 Gold 字符串判断未通过。五题原始数据核验均通过，不修改评分规则，不把这些题计为通过。没有执行异常。

C3 正常评分并选中 27/30，三次真实超时（S12/S29/S30）使用受 cap 限制的技术降级，仍取得目标；正常评分全部69分、无候选、超时和非法输出的区别由确定性专项测试覆盖，实际30题没有正常低分空结果。已实际评分必要目标 52/52 被选中，另外8项由技术降级注册。真实使用量缺失3次，不估算或填0。

原14次重复发现复核 12次已取得全部 Gold；C3 11次发现均未补齐必要接口，其中10次可证明已有完整取证、1次不能确认。因此不能宣称重复发现问题已闭环。23组同题真实总Usage 40,435.22→32,024.52（约-20.8%），但端到端P50 14.43→16.367秒、P95 95.907→99.250秒，不能宣称整体加速。严格分数下降且仍有不必要发现，保留 Draft 与默认关闭。

|Case|状态|严格|Evidence|数据验证|主模型Token|Jev Token|总Token|全程ms|Jev ms|
|---|---|---|---|---|---:|---:|---:|---:|---:|
| S01 | done | True | 1/1 | 1/1 | 22082 | 959 | 23041 | 16000 | 1343.65 |
| S02 | done | True | 1/1 | 1/1 | 10292 | 865 | 11157 | 13704 | 1851.36 |
| S03 | done | True | 1/1 | 1/1 | 10228 | 5641 | 15869 | 14891 | 1895.65 |
| S04 | done | False | 1/1 | 1/1 | 9639 | 757 | 10396 | 9922 | 1663.41 |
| S05 | done | True | 1/1 | 1/1 | 9082 | 763 | 9845 | 27625 | 3348.34 |
| S06 | done | True | 1/1 | 1/1 | 10099 | 859 | 10958 | 6922 | 1443.56 |
| S07 | done | True | 1/1 | 1/1 | 112522 | 809 | 113331 | 99250 | 2401.81 |
| S08 | done | True | 1/1 | 1/1 | 15814 | 793 | 16607 | 13156 | 1411.33 |
| S09 | done | False | 1/1 | 1/1 | 9236 | 828 | 10064 | 7297 | 2335.98 |
| S10 | done | True | 1/1 | 1/1 | 15083 | 3098 | 18181 | 14250 | 2300.08 |
| S11 | done | True | 2/2 | 2/2 | 116869 | 1563 | 118432 | 110422 | 3557.71 |
| S12 | done | True | 2/2 | 2/2 | 20516 | None | None | 26422 | 5018.75 |
| S13 | done | True | 2/2 | 2/2 | 18742 | 8019 | 26761 | 19344 | 3308.65 |
| S14 | done | True | 2/2 | 2/2 | 104764 | 3796 | 108560 | 50172 | 2144.1 |
| S15 | done | False | 2/2 | 2/2 | 11100 | 1432 | 12532 | 7828 | 1484.05 |
| S16 | done | False | 2/2 | 2/2 | 26147 | 8526 | 34673 | 26218 | 1799.6 |
| S17 | done | True | 3/3 | 3/3 | 14220 | 5829 | 20049 | 17094 | 1860.43 |
| S18 | done | False | 3/3 | 3/3 | 13265 | 3740 | 17005 | 12672 | 1756.33 |
| S19 | done | True | 3/3 | 3/3 | 12658 | 9977 | 22635 | 11610 | 2509.58 |
| S20 | done | True | 4/4 | 4/4 | 15166 | 9148 | 24314 | 15718 | 2955.74 |
| S21 | done | True | 2/2 | 2/2 | 98866 | 3317 | 102183 | 60187 | 1633.79 |
| S22 | done | True | 2/2 | 2/2 | 18443 | 3316 | 21759 | 15985 | 4026.17 |
| S23 | done | True | 2/2 | 2/2 | 16432 | 3594 | 20026 | 11703 | 1694.21 |
| S24 | done | True | 2/2 | 2/2 | 32327 | 3466 | 35793 | 23719 | 1563.42 |
| S25 | done | True | 2/2 | 2/2 | 38582 | 3323 | 41905 | 22422 | 1887.96 |
| S26 | done | True | 3/3 | 3/3 | 106734 | 5188 | 111922 | 72094 | 1342.12 |
| S27 | done | True | 3/3 | 3/3 | 12838 | 7419 | 20257 | 10375 | 2498.28 |
| S28 | done | True | 3/3 | 3/3 | 12968 | 5249 | 18217 | 19063 | 1666.55 |
| S29 | done | True | 3/3 | 3/3 | 13291 | None | None | 19093 | 5021.36 |
| S30 | done | True | 3/3 | 3/3 | 12399 | None | None | 16734 | 5020.73 |

严格失败逐项（固定 Gold 与原判分器未改变；data=False 不得称为查证成功）：
- S04：[{"name": "stock_sy_profile_em", "field": "商誉", "data_satisfied": true, "value_correct": true, "cited_with_value": false, "evidence_ids": ["E1-1"]}]；正文与完整轨迹见原始 JSONL。
- S09：[{"name": "stock_yysj_em", "field": "首次预约时间", "data_satisfied": true, "value_correct": false, "cited_with_value": false, "evidence_ids": ["E1-1"]}]；正文与完整轨迹见原始 JSONL。
- S15：[{"name": "stock_zcfz_em", "field": "资产-货币资金", "data_satisfied": true, "value_correct": true, "cited_with_value": false, "evidence_ids": ["E1-1"]}]；正文与完整轨迹见原始 JSONL。
- S16：[{"name": "stock_lrb_em", "field": "净利润", "data_satisfied": true, "value_correct": true, "cited_with_value": false, "evidence_ids": ["E1-1"]}]；正文与完整轨迹见原始 JSONL。
- S18：[{"name": "stock_sy_jz_em", "field": "商誉", "data_satisfied": true, "value_correct": true, "cited_with_value": false, "evidence_ids": ["E1-2"]}]；正文与完整轨迹见原始 JSONL。

强制 S18/S19：
- S18: True；初始 ['stock_yysj_em']；[('stock_zcfz_em', True, True), ('stock_sy_jz_em', True, True), ('stock_yysj_em', False, True)]；Token=22977；耗时ms=19063
- S19: True；初始 ['stock_lrb_em']；[('stock_lrb_em', False, True), ('stock_sy_jz_em', True, True), ('stock_jgdy_tj_em', True, True)]；Token=76722；耗时ms=57532

强制缺口两次各只注册1项；四项缺口均发现、注册、实际字段正确（4/4），六项数据和 Evidence 均完整（6/6），严格答案2/2。五次运行时发现中三次补齐必要接口、两次未补齐且可证实不必要。与正式30题独立统计。

完整数据：[30条原始轨迹](selector-eval/review3-C.jsonl)、[S18/S19强制缺口](selector-eval/review3-forced.jsonl)、[汇总与逐需求核验](selector-eval/review3-summary.json)。

## 4. 专项和完整回归

- 第一批44项通过；新增实际 Toolkit 错误首位替代注册与审计身份专项6项通过（组合50项）。
- Windows + 独立 PostgreSQL 16 全量：1205 passed，1 既有 Starlette/AnyIO DeprecationWarning，207.19s；测试数据库已停止，业务服务未重启。
- Trace Viewer 前端4/4通过，TypeScript + Vite生产构建通过（既有bundle体积警告）。

## 5. 修改文件

- `services/agent-service/agent_service/tools/akshare/{selector,toolkit,coverage}.py`
- `services/agent-service/agent_service/agents/{context,otel_tracing}.py`
- `tools/trace-viewer/backend/app/parser.py`
- `agent_eval/dynamic_tools/{selector_eval,tool_discovery_eval}.py`
- `tests/{test_financial_tool_selector,test_tool_discovery_coverage,test_tool_discovery_audit_identity}.py`
- 本报告及新的评估证据文件，原始历史记录未修改。

# 独立金融工具：优先预激活，按缺项扩展

## 基线与定位

最新 main 为 `df48a9b13614050acfeac839cda0cbb100a0fcd3`（PR #53 已合并）；对照使用 `f811e78`，与该 main 的文件树完全一致（git diff 无差异）。独立工作树开发，原有 main 的未提交修改和运行服务保持原状。业务修改提交 `8c169fb`。不合并、不部署。

实际源码链路：

```text
ToolLoader.toolkit(ctx)
  -> prepare_discovery(ctx, clients, MCPGovernance(ctx))
  -> official_registry / AKShare ak.search
  -> discovery.activate(run.question, initial=True)
  -> Toolkit.add_tool(FunctionTool[])
  -> agentscope_runtime.Agent(system_prompt=build_agent_system_prompt(ctx), toolkit=...)
  -> AgentScope Reply/ReAct：模型决定调用独立金融工具，或调用 discover_financial_tools
  -> discovery.activate(query, initial=False) -> Toolkit.add_tool -> 下一次模型请求看到新增 Schema
```

- 程序没有在第一次模型调用后自动调用 discover_financial_tools。用户报告中的调用属于 Agent 自主选择；没有恢复到当时的完整模型输入，无法断言它确实不需要新增能力。历史 Trace Viewer 4318 本次无法访问。
- 旧系统提示词刻意不描述工具；Skill 首两步已经有「看到对应工具直接调用」提示，但懒加载、且没有明确告知预激活已经完成。旧工具 Description：「当前工具缺少数据项时，按需求关键词发现更多独立金融工具。已有合适工具时直接调用，不必先搜索。」该措辞不是强制前置，却未解释初始化，不能单凭它断定触发根因。
- 修复不限制模型第一次调用；若第一轮确实无对应工具，允许立即扩展。也不把候选数量当作数据需求已覆盖的证明。

## Prompt / Skill / Description 改动

在 `build_agent_system_prompt` 中仅在实际允许 `discover_financial_tools` 时拼接 `FINANCIAL_DISCOVERY_RULES`，普通 Chat 和 Research 一致。未启用动态工具的系统提示词逐字保持不变，原静态 System Prompt 文档继续匹配。

新增：
> 程序已按当前问题尝试预激活本轮工具。先检查当前可用的独立金融工具及其 Schema，有匹配者直接取数，不需要确认、搜索或重复激活。discover_financial_tools 不是固定前置步骤：仅当某个明确的数据需求无合适工具，或已有取数结果不足且需要其他接口时，才搜索该缺项；只提供缺少的指标、市场和口径，不重复搜索已覆盖的需求。新增工具在下一轮可直接调用，原工具保留。未覆盖时允许立即发现，不必先调用不匹配的工具；不要猜测接口或参数。

Skill 原来只说「看到对应独立 AKShare 工具按 Schema 直接调用；缺少时使用 discover」。现在明确 Run 初始化已经尝试预激活、发现不是固定前置、不重复搜索已覆盖项、未命中可以立即扩展。兼容 fallback、分页、证据与口径规则不变。

新 Description：
> 仅用于扩展当前 Run 尚未激活的金融接口。初始化已尝试预激活；已有匹配工具直接调用。仅当明确缺少某项数据能力或需其他接口补充不足结果时，搜索该缺项。不是常规查询入口或固定前置步骤，不重复搜索已覆盖需求。

参数仍只有 query，名称、类型、校验和注册不变。

## 诊断与边界

沿用 RunResult.meta.dynamic_tool_groups.discovery_events 与真实 wire schemas：每次记录 phase(initial/extension)、active_before、candidate_count、duplicate_count（合格候选集中已激活的数量，不是同名重复注册数）、added、active_count、elapsed_ms、prior_financial_calls、trigger_context、status。含上限/无新工具/搜索异常等状态。初始激活数量等于 initial.added 长度；运行时发现次数等于 extension 事件数。trigger_context 是客观时序标签，不声称知道模型主观理由。出于隐私，只记录关键词长度、命中的目录白名单接口名；不保存搜索原文、用户问题或私密参数。未改 OTLP 导出及 Viewer UI；预激活位于 Agent Reply 根 Span 之前，所以诊断以 RunResult 和真实模型请求 Schema 为准，不伪造 Viewer Span。已有 execute_tool Span 仍记录模型主动发现。官方搜索分句、排名、阈值、候选选择、契约规则及 Toolkit.add_tool 的机制不变。重复接口仍由 exclude 和注册前检查保护。

## 验证

专项测试 62 项通过；首次使用系统默认临时目录时 61 通过、1 项 setup 权限失败，独立 basetemp 重跑全绿。Windows + PostgreSQL 16 隔离数据库（新端口，非生产数据库）全量 1,156 项通过，1 条既有 Starlette 弃用警告，149.11 秒。首次全量由于测试时将中台依赖目录放在 Agent 环境之前，产生 18 项 collection 错误，调整路径为 Agent 原环境优先、仅追加依赖后全量通过；未改应用依赖或测试断言。

真实模型 A/B：两组始终启用动态工具、同一真实项目 .env 模型、同一官方 AKShare 1.21.1、相同生产 AgentScope Loop、真实 ToolLoader 与 MCP HTTP。数据来源为隔离且可复现的原有冻结数据 fixture（不是实时行情、不是 Mock LLM），预期值不进入提示词。两组各 20 道题（10 初始覆盖、5 多维、5 真正前序 Agent Run 回答作为历史的追问题）。每道 90 秒上限；保留失败和已完成前序 Run。先各执行首 15 道，停在追问阶段前，改评估脚本令追问保持同一个 user_id 和 conversation_id 并记录工具事件时序，再各执行 5 道追问。模型是 deepseek/deepseek-v4.1-flash-1214。无需改目录或上游 Provider。

对照统计按首个真实模型请求的工具 Schema 判定是否覆盖目标，而不是用原有问题分类推断。首次发现以首个启动工具为准；完整首轮工具归属仅追问补跑有 model_round/elapsed_ms。是否需要扩展以初始未暴露的目标接口为准；有调用但没有新增目标不算动态扩展成功。样本内的目标接口严格按冻结 fixture 判定，其他合理的真实上游接口因没有 fixture 可能失败，不能据此判定生产接口不可用。证据完整率按预期数据点存在 Evidence 计，引用与数据一致性另计。超时不计通过，Token 缺失不估算。Token 均使用模型真实 Usage，均值仅比较两边都存在真实 Usage 的配对。另保留每题首次工具、schema 变化、调用序列和失败记录；不把测试结果外推到实际行情。


### 实测汇总（预先固定的 20 道题，两个 arm）

| 指标 | 旧版 | 新版 |
|---|---:|---:|
| 完成 Run | 19/20 | 19/20 |
| 10 道单项/中等覆盖题发生发现 | 0/10 | 0/10 |
| 全部实际初始覆盖题发生发现（含追问） | 0/15 | 1/15 |
| 首个启动工具为发现 | 0/20 | 0/20 |
| 初始遗漏时调用发现 | 5/5 | 5/5 |
| 发现后所有缺失目标进入后续 Schema | 5/5 | 4/5 |
| 发现次数 / 平均每题 | 7 / 0.35 | 6 / 0.30 |
| 工具调用次数 / 平均 | 90 / 4.50 | 86 / 4.30 |
| LLM 请求数 / 平均 | 89 / 4.45 | 86 / 4.30 |
| 目标数据点正确 | 23/25 | 23/25 |
| 目标 Evidence 完整 | 23/25 | 23/25 |
| 同事实有效引用 | 20/25 | 23/25 |
| 严格回答（全部值、全部引用） | 16/20 | 19/20 |
| 平均耗时（含超时） | 17.15 s | 15.76 s |
| 19 个真实 Usage 配对平均总 Token | 21,458 | 19,325 |
| 19 个完成配对平均耗时 | 13.30 s | 11.84 s |

**结论：** 10 道覆盖题两组均没有误调用，无法证明新指导降低覆盖题误发现率。全样本发现次数下降，但初始化覆盖的追问题新版多出现 1 次不必要发现，主动扩展成功也有 1 次下降。引用质量和单次配对 token/耗时在本样本改善，不构成稳定收益或所有场景通过的证据。此 PR 适合继续评审，不应将之表述为完全消除重复发现。

### 逐题结果

| 用例 | 旧首工具 | 新首工具 | 发现次数旧→新 | 值/证据旧→新 | 引用旧→新 | 耗时秒旧→新 | 真实 Token 旧→新 |
|---|---|---|---|---|---|---|---|
| D01 | stock_zh_a_hist_em | stock_zh_a_hist_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 19.89→16.84 | 32628→26261 |
| D03 | stock_zcfz_em | stock_zcfz_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 10.70→7.20 | 11944→11832 |
| D04 | stock_lrb_em | stock_lrb_em | 0→0 | 1/1→1/1 (目标1) | 0→1 | 16.69→9.69 | 18816→11839 |
| D05 | stock_sy_profile_em | stock_sy_profile_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 6.73→6.59 | 9532→9920 |
| D07 | stock_hk_indicator_eniu | stock_hk_indicator_eniu | 0→0 | 1/1→1/1 (目标1) | 1→1 | 7.16→4.33 | 10606→10500 |
| D09 | stock_hsgt_hist_em | stock_hsgt_hist_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 4.91→5.52 | 11331→11630 |
| D11 | stock_zh_a_gbjg_em | stock_zh_a_gbjg_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 10.33→12.31 | 11674→12304 |
| D13 | stock_sector_spot | stock_sector_spot | 0→0 | 1/1→1/1 (目标1) | 1→1 | 10.86→5.38 | 17874→10928 |
| D15 | stock_yysj_em | stock_yysj_em | 0→0 | 1/1→1/1 (目标1) | 0→1 | 4.39→5.67 | 10934→11291 |
| D18 | stock_jgdy_tj_em | stock_jgdy_tj_em | 0→0 | 1/1→1/1 (目标1) | 0→1 | 4.34→8.52 | 9752→16180 |
| D29 | stock_zh_a_hist_em | stock_zh_a_hist_em | 2→1 | 0/0→0/0 (目标2) | 0→0 | 90.31→90.36 | N/A→N/A |
| D30 | reset_tools | stock_jgdy_tj_em | 1→1 | 2/2→2/2 (目标2) | 2→2 | 40.88→20.59 | 63853→20661 |
| M-D03-D18 | stock_zcfz_em | stock_zcfz_em | 1→1 | 2/2→2/2 (目标2) | 2→2 | 31.17→12.91 | 20690→21280 |
| M-D01-D06 | stock_zh_a_hist_em | stock_zh_a_hist_em | 2→1 | 2/2→2/2 (目标2) | 2→2 | 45.03→67.28 | 104951→115910 |
| M-D07-D12 | stock_hk_indicator_eniu | stock_hk_indicator_eniu | 1→1 | 2/2→2/2 (目标2) | 2→2 | 8.22→7.88 | 18241→19020 |
| F-D01-D04 | stock_lrb_em | stock_lrb_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 4.92→9.69 | 11112→11822 |
| F-D01-D03 | stock_zcfz_em | stock_zcfz_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 7.20→7.30 | 12386→12491 |
| F-D03-D06 | stock_sy_jz_em | stock_sy_jz_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 6.72→6.73 | 10285→10606 |
| F-D04-D18 | stock_jgdy_tj_em | stock_jgdy_tj_em | 0→0 | 1/1→1/1 (目标1) | 1→1 | 5.86→4.92 | 10046→10429 |
| F-D03-D15 | stock_yysj_em | stock_yysj_em | 0→1 | 1/1→1/1 (目标1) | 1→1 | 6.78→5.59 | 11049→12277 |

### 真实执行轨迹对比

- D30：两边初始化均漏 stock_hk_indicator_eniu。旧版先 reset_tools，再调用 stock_jgdy_tj_em，然后 discover 并新增目标，最终 100 分；新版直接调用 stock_jgdy_tj_em → discover → stock_hk_indicator_eniu，目标证据和引用全部通过。初始化 6 个，扩展新增 4 个，候选 26、其中已激活 4、发现前已实际取数 1 次。实际耗时 40.875→20.594 秒。该轨迹体现预激活优先、按缺项扩展。
- M-D03-D18：预激活 stock_zcfz_em 但缺 stock_jgdy_tj_em，两边均依次调用原工具、discover、目标新工具。新版 12.906 秒，旧版 31.171 秒；值、引用均通过。该用例不是程序强制发现。
- D29（两边均超时 90 秒）：旧版第 4 次模型请求才获得 stock_lrb_em，最终未交付；新版第一次扩展添加的是其他行情接口，直到超时也未在独立 Schema 中加入 stock_lrb_em；反复调用行情及兼容入口。冻结数据不会给其他接口编造结果。这是模型选择与现有关键词发现相关性/fixture 限制共同暴露的未解决缺口，不能借减少调用数掩盖。
- F-D03-D15：新版首轮实际并列发出 stock_yysj_em 和 discover_financial_tools（第 1 个工具已经成功并产生 E1-1；discover 也发生在 model_round=1）。新增 4 个工具但未用于答案，原数据已足够，属于此次观察到的多余发现。旧版无 discover。第一启动工具指标本身会遗漏同批第二个发现，不能宣称首轮误调用完全消除。没有新增强制系统屏蔽，避免同时缺失的其他数据项被挡住。

### 追加独立追问缺项诊断（不计入上述 20 题）

X-D23-D08：前一真实 Run 为 A 股新增投资者数量，随后追问上证 A 股股息率。首轮实际 Schema 缺 stock_a_gxl_lg；两边均在模型第 1 轮调用 discover，第 2 轮调用目标工具，得到正确值和 Evidence 引用。旧版第一个发现启动时间 2.688s、新版 3.922s；新工具启动 4.703s→5.579s。证明第一次模型就发现，在确有缺项时仍然合法；不应全面禁止。总计 21 题/arm，另有 6 次真实前序 Run/arm。

## 变更文件和复现

- services/agent-service/agent_service/agents/context.py
- services/agent-service/agent_service/tools/akshare/toolkit.py
- services/agent-service/agent_service/tools/akshare/official.py（仅添加候选交集计数，不改变返回与排名）
- services/agent-service/agent_service/tools/skill/financial-data-workflow/SKILL.md
- tests/test_dynamic_akshare_runtime.py（三个新增测试，既有测试覆盖独立 Run、动态 Schema、缺项、重复、能力上限、关闭降级）
- agent_eval/dynamic_tools/discovery_trigger.py、discovery_trigger_report.py
- docs/financial-discovery-trigger.md、docs/financial-discovery-trigger-ab/（原始独立评估记录和统计）
- 未改 392 个目录、金融数据中台、EvidenceCollector、Claim Checker、Agent Loop 或现有数据库。

使用原 dynamic_tools benchmark fixture 的启动方式，保留原 30 个用例 fixture；然后在本地使用 Agent Python 执行（示例参数路径需替换为各自 checkout、现有模型 env 和隔离端口）：

```powershell
python agent_eval/dynamic_tools/discovery_trigger.py --checkout <旧版或新版checkout> --model-env <local-env> --port <fixture-port> --arm baseline --out baseline.jsonl
python agent_eval/dynamic_tools/discovery_trigger.py --checkout <新版checkout> --model-env <local-env> --port <fixture-port> --arm treatment --out treatment.jsonl
python agent_eval/dynamic_tools/discovery_trigger_report.py --baseline baseline.jsonl --treatment treatment.jsonl --out summary.json
```

脚本支持 --scenario、--extra-followup、--akshare-site（已安装 pinned AKShare 的站点目录，仅追加到 sys.path）。本次分批 15+5 的历史证据按文件保留；报告脚本每边可接收多个 JSONL，禁止覆盖和重复 Case。原 PR #53 的 benchmark artifacts 未修改。实际配置中的长密钥值未出现在新增 artifacts 中。

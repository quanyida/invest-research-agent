# 普通投研聊天：快路重构设计

- 日期：2026-12-08
- 范围：只改 `run_type="chat"` 的执行形态；`invest_research_agent` 行为一行不改
- 前置事实（已实测）：换成 `GLM-5.3-Flash-Event` 后，单次模型调用 11s，思考不可关闭；chat 当前仍走 ReAct，`max_steps` 默认 3–6，每步重复注入约 38k token 工具目录

## 1. 问题陈述

三条可验证的现状：

1. **无意图识别**。`run_context.py:41` 里 `Plan` 恒为 `("agentscope_auto")`，`entities` 恒为 `[]`。所谓"双 Agent"只在 `profiles.py` 里改预算，形态完全相同。
2. **零取数问题也走完整 loop**。实测「市盈率TTM是什么」：加载 38k token 工具目录 → 模型判断不需要工具 → 出正文 → 被 `answer_guard` 判定 `NO_EVIDENCE` 清空。用户看到的是"本次未取到可用于回答的数据"。
3. **单点取数要付多步成本**。「三未信安今天收盘多少」这类问题，本可一次调用完成，实际走 loop 后可能 2–3 次模型调用。

换模型之前单步 5s，loop 的代价可以忍受；单步 11s 之后，步数直接决定了用户等待时间。

## 2. 目标与非目标

**目标**

- 把 chat 拆成三档：零取数直答、单点取数、多步研究；只有第三档进 loop。
- 快路的 prompt 从 38k token 降到 4k 以内。
- 快路不再因"没有工具证据"而误清空常识性回答。
- 事件契约（`meta/plan/thinking/delta/tool_start/evidence/tool_end/verify/done`）保持不变，前端零改动。

**非目标**

- 不追求降低单次模型调用的延迟——推理模型关不掉思考，11s 是硬下限。
- 不改 research 的任何行为。
- 不做 Skill 广场、不做多轮规划器。

## 3. 三档路由

路由输入：`run.question`、`run.run_type`、最近一轮历史。输出 `Route(kind, reason, tool_hint)`。

判定顺序（前面的命中就短路）：

1. **要产物**（Excel / 图表 / 报告 / 底稿）→ `agent_loop`
2. **要算**（回测 / 测算 / 估值 / DCF / 区间收益 / 年化）→ `agent_loop`
3. **多标的横向对比**（「对比」「分别」「各自」「A 和 B」且实体 ≥2）→ `agent_loop`
4. **多跳语义**（「为什么」「影响路径」「传导」「怎么拆」）→ `agent_loop`
5. **单实体 + 单指标**（有代码/公司名，且命中指标词典）→ `single_hop`
6. 其余 → `answer_only`

规则先行，命中即返回；**规则未命中且文本长度 > 12 字**时，才调一次极短分类（`max_tokens=16`，输出 `answer_only|single_hop|agent_loop`）。分类调用失败一律回落 `agent_loop`——保守优先，宁可慢不可答错。

指标词典（初版，可扩）：

| 意图 | 关键词 | 工具 |
|---|---|---|
| 行情 | 收盘、涨幅、股价、市值、换手、成交额 | `ifind.stock_quote` |
| 估值 | PE、PB、市盈率、市净率 | `ifind.stock_summary` |
| 财务 | 营收、净利、毛利率、三季报、年报 | `ifind.stock_financials` |
| 公告 | 公告、披露、异动、问询 | `ifind-news.*` |
| 股东 | 股东、持仓、减持、增持 | `ifind.stock_holders` |
| 业务 | 主营业务、做什么、产品 | `ifind.stock_summary` |
| 资讯 | 消息、新闻、传闻 | `ifind-news.search_news` |

映射表只用于**给模型一个提示**，不直接决定调用——避免映射表过时导致硬错。

## 4. 架构与数据流

```
worker/runner.py: _stream(run, attempt)
  ├─ run_type != "chat" 或 FAST_PATH_ENABLED=false → AgentScopeRunner().stream(run)   [完全不变]
  └─ chat → FastPathRunner().stream(run)
              ├─ build_run_context(run, settings)     ← 复用，拿 collector/registry/budget
              ├─ route = classify(...)                ← 新增
              ├─ yield meta / plan(kind=...)
              ├─ answer_only  → _answer(...)          ← 一次模型调用
              ├─ single_hop   → _fetch_and_answer(...)← 一次工具调用 + 一次模型调用
              └─ 升级 → AgentScopeRunner().stream(...) ← 带已取证据
              ├─ guard_answer(...)                    ← 复用，新增 knowledge_only 开关
              └─ yield verify / done
```

两条轨道产出的事件名与 JSON 结构完全一致，`worker` 的落库、`api_service` 的 SSE、前端渲染都不用改。

## 5. 组件

**新增**

- `agents/router.py`：`Route` 数据类 + `classify(question, history, settings)`；纯函数，无 IO，可直接单测。
- `agents/fast_path.py`：`FastPathRunner.stream(run)`，内部三个私有方法 `_answer` / `_fetch_and_answer` / `_escalate`。
- `agents/tool_hint.py`：指标词典 + `hint_for(question, entities)`；只返回候选工具名列表。
- `tests/test_fast_path_router.py`、`tests/test_fast_path_runner.py`。

**复用（不改）**

- `run_context.build_run_context`：拿 `collector`、`tool_registry`、`budget`、`runtime`。
- `AuditedTool.call(**args)`：它已经做了参数校验、预算扣减、证据登记（`collector.add_outcome`）、去重。快路直接 await，`ToolChunk.content` 里就是要拼进 prompt 的 observation。
- `EventBridge`：事件转换（含刚加的 `thinking`）。
- `_load_history_context`：历史装配。
- `answer_guard.guard_answer`、`verify`。

**改动（最小集）**

- `worker/runner.py:_stream`：加 4 行分派。
- `agents/answer_guard.py:guard_answer`：新增参数 `knowledge_only: bool = False`。为 True 且 `evidences` 为空时，走 `verify_raw_answer`（剥引用标记）而不是 `no_evidence_answer`。**默认 False，research 行为不变。**
- `core/config.py` + `.env`：新增 `FAST_PATH_ENABLED`、`FAST_PATH_ROUTER_MODEL`、`FAST_PATH_MAX_TOOLS`。
- `agents/agentscope_runtime.py`：`stream(run)` 增加可选参数 `seed_records=None`（Phase 3 才用，默认 None 时逻辑完全不变）。

## 6. 两条子路径

### 6.1 answer_only（零取数）

1. 拼 prompt：系统段（三条铁律：不许编数字、无来源就定性、不确定就写不确定）+ 用户画像摘要（复用 `UserProfileMiddleware` 的数据，不必走中间件）+ 最近 2 轮历史。
2. 一次调用，流式，`max_tokens=2048`。
3. `guard_answer(..., knowledge_only=True)`：只剥 `[E..]` 标记，不做数字校验（无证据可校）。
4. `verify` 事件的 `mode` 标为 `knowledge`，前端已按 mode 显示文案。

prompt 目标 ≤ 1200 token。

**这里有个真实风险**：零取数直答等于允许模型凭参数回答。对「市盈率是什么」合适，对「三未信安 PE 多少」是灾难。所以路由第 5 条（单实体 + 指标）必须排在 `answer_only` 前面，且 `answer_only` 里要**禁止出现任何具体数值型断言**——用后置正则检出「数字 + 单位」组合，出现则降级为 `single_hop` 重跑。这个兜底不能省。

### 6.2 single_hop（单点取数）

1. `hint_for()` 给出 1–3 个候选工具；若候选为空，走一次 `tool_choice="auto"` 的模型调用，但**只传候选 schema**（`FAST_PATH_MAX_TOOLS=5`）。
2. 从问题里抽参数：实体 → 代码（复用 registry 里的代码映射），时间 → `as_of`（默认当日）。抽不到就交给工具默认值。
3. `await tool.call(**args)`，拿 `ToolChunk`，`collector` 已登记。
4. 拼 evidence prompt（工具 observation + 要求每数字带 `[E轮-序]`），一次调用成文。
5. `guard_answer(..., knowledge_only=False)`——有证据，走正常校验。

响应里 `tool_start` / `tool_end` 由 runner 直接 yield（不经 EventBridge，因为绕过了 AgentScope 生命周期），payload 字段与 `EventBridge.record_events` 一致。

## 7. 逃逸与升级

触发条件（任一）：

- 路由阶段判为 `agent_loop`
- `single_hop` 取数失败或 `empty_result`
- `answer_only` 检出数值型断言
- 校验失败且修复一次后仍不过

动作：`AgentScopeRunner().stream(run, seed_records=ctx.collector.records)`。预置记录灌进新 ctx 的 collector（编号延续），研究侧从"已经取到的证据"起步，不重复取数。

`seed_records` 为 None 时，`AgentScopeRunner` 的行为与现在完全一致——这是 research 不受影响的保证。

## 8. 错误处理

| 情形 | 处理 |
|---|---|
| 路由分类调用超时/失败 | 回落 `agent_loop` |
| 映射表命中但工具不存在 | 忽略 hint，转模型选工具 |
| 工具返回空 | 不编造，直接升级 |
| 模型输出为空 | 重试一次（`max_tokens` 翻倍），仍空则 `degraded` |
| 上游 4xx/5xx | 转 `error` 事件，不落 `done` |

## 9. 配置

```
FAST_PATH_ENABLED=true          # 总开关，false 时 chat 完全回到现在的 loop
FAST_PATH_ROUTER_MODEL=         # 空则用主模型；建议配一个不思考的小模型
FAST_PATH_MAX_TOOLS=5           # 单跳选工具时最多暴露几个 schema
FAST_PATH_ANSWER_MAX_TOKENS=2048
```

## 10. 测试计划

**单测**

- 路由 12 例：三档各 4 例，覆盖"对比两只票"（应 loop）、"某公司主营"（应 single_hop）、"什么是PE"（应 answer_only）、"帮我做估值模型"（应 loop）。
- `guard_answer(knowledge_only=True)` 在空证据时保留正文且剥掉引用。
- `answer_only` 数值兜底：正文含"79.87 亿"时被降级。
- 事件契约：快路产出的 `done` 结构与 `AgentScopeRunner` 的 `done` 字段一致（用同一份断言函数跑两条路）。

**端到端（真实链路）**

1. 「市盈率TTM是什么」→ 无 `tool_start`，`done.status=done`，正文非空，历史接口读回同一段正文（验证不再被 guard 覆盖）。
2. 「三未信安 688489 今天收盘多少」→ 恰好 1 个 `tool_start`，正文含真实数字，`verify.mode=fact`。
3. 「对比三未信安和国盾量子」→ `plan.kind=agent_loop`，走原 research 同款 loop，事件序列与现在一致。

**成本验收**

同一批 20 题，对比改造前后：

- `meta` 里的 `prompt_tokens` 合计下降 ≥ 60%
- `answer_only` 类零工具事件率 100%
- 数字准确率不低于改造前（用既有评测集口径）

## 11. 分阶段落地

| 阶段 | 内容 | 验收 | 预估 |
|---|---|---|---|
| Phase 0 | 只加路由 + 埋点，全部仍走 loop | `plan.kind` 出现在事件里，真实 20 题的档位分布打出来 | 半天 |
| Phase 1 | `answer_only` 上线 | 零取数题不再出现 `NO_EVIDENCE`，prompt ≤ 1200 | 1 天 |
| Phase 2 | `single_hop` 上线 | 单点取数题只有 1 次 tool_start，P50 从 22–33s 降到 ≤15s | 1.5 天 |
| Phase 3 | 逃逸 + `seed_records` | 复合题升级后不重复取数（对比工具调用次数） | 1 天 |

Phase 0 必须单独做且先做：不看真实分布就调阈值，等于拍脑袋。如果实测 `answer_only` 只占 10%，那这条路的收益没有想象中大，应该直接跳到 Phase 2。

## 12. 风险与回滚

- **路由误判是主要风险**，且两个方向的代价不对称：该等却直答 → 幻觉；该直答却等 → 多花 20 秒。所以所有不确定情形一律偏向 `agent_loop`。
- **映射表腐化**：工具改名后 hint 失效，行为退化为"模型选工具"，不会报错，但成本回升。用一个断言测试锁住映射表里每个工具名都存在于 registry。
- **回滚**：`FAST_PATH_ENABLED=false` 一行回到现状，不需要回滚代码。
- **不要做的事**：不要给 `answer_only` 加"先搜一下再答"的折中——那既不是快路也不是研究路，会让延迟和成本同时翻倍。

## 13. 与现有评测的关系

这套改造不改变"证据可复核"的主张，只是把"什么时候需要证据"变成路由的显式决策。上一轮定的自证体系（receipt、口径校验、冲突打回）依然只作用在 `single_hop` 与 `agent_loop` 上；`answer_only` 承诺的是"不编数字"，靠的是禁止数值断言的硬规则，而不是 receipt。

## 14. 实测对比（2026-12-08，真实链路）

模型 `GLM-5.3-Flash-Event`，同一批问题分别以 `FAST_PATH_ENABLED=true/false` 跑，
指标取自 agent 库 `run_results`（权威口径，不用 SSE，因为终态竞争会吃掉部分字段）。

| 题目 | 模式 | 路由 | prompt tokens | 模型调用 | 工具 | 耗时 | 结果 |
|---|---|---|---|---|---|---|---|
| 市盈率TTM是什么 | loop | — | 14,310 | 1 | 0 | 21.3s | 99 字「未取到」 |
| 市盈率TTM是什么 | 快路 | answer_only | **180** | 1 | 0 | 17.5s | 396 字 |
| ROE 怎么算 | loop | — | 14,310 | 1 | 0 | 16.2s | 99 字「未取到」 |
| ROE 怎么算 | 快路 | answer_only | 623 | 2 | 0 | 37.5s | 521 字（触发重写） |
| DCF 与相对估值区别 | loop | — | 14,310 | 1 | 0 | 30.6s | 99 字「未取到」 |
| DCF 与相对估值区别 | 快路 | answer_only | **180** | 1 | 0 | 15.3s | 728 字 |
| 某票股东 | loop | — | 31,638 | 2 | 1 | 32.5s | 911 字 |
| 某票股东 | 快路 | single_hop | **1,461** | 1 | 1 | 22.2s | 790 字（含真实股东名单） |
| 某票收盘价 | loop | — | 28,918 | 2 | 1 | 22.2s | 222 字「盘中未收盘」 |
| 某票收盘价 | 快路 | single_hop→升级 | 30,372 | 3 | 3 | 24.4s | 240 字「盘中未收盘」 |
| 对比两只票 | 快路 | agent_loop | 49,240 | 3 | 6 | 69.1s | 1,485 字 |

**结论**

1. 概念题 prompt 降 98.7%（14,310→180），**且从被 guard 清空变成可用答案**。这是本次最大的收益，且与延迟无关。
2. 单点取数 prompt 降 95%（31,638→1,461），模型调用 2→1，质量相当。
3. 概念题延迟几乎不变（17.5 vs 21.3s）——推理模型的思考时间占大头，快路省的是步数不是单步。
4. 复合题（对比）仍然 6.9 万 token / 69 秒，符合预期：它本来就该走 loop。

**跑通过程中修掉的两个真实缺陷**

- **假成功**：工具返回 `status=ok` 但正文写「查询结果为空」，快路拿这句去成文，用户得到「未取到」；loop 里模型会换工具再试，所以反而更好。已加 `_looks_empty()` 语义判定，命中即换下一个候选、全空则升级。修复后同一题从「未取到」变成 loop 给出的「盘中尚未收盘」，代价是多 2.2 秒、多 1,454 token——这个交换是值的。
- **数值兜底过宽**：解释市盈率必然举「股价 100 元」这类例子，原设计直接升级去 loop，实测 39.5 秒且答案并不更好。改为原地重写一次（带「删掉所有带单位数字」的编辑指令），代价是 token 翻倍（180→623），但不升级。

**已知限制**

- 中文名→证券代码没有本地映射，靠工具自身容错；`三未信安` 能查到，短名或生僻简称可能查不到。
- 单跳只调一个工具，需要两次取数的问题会升级，升级成本约 +2~5 秒。
- `single_hop` 的候选顺序依赖工具名字串，工具改名会让提示失效（行为退化为升级，不会报错）。


# 记忆服务测试剧本

方案文档：`docs/记忆服务-会话历史与多源召回方案-v1.md`

## 为什么先写剧本

方案把「要不要查记忆」交给模型决策，测试从断言变成行为观察。这带出一个陷阱：**边写代码边写剧本，剧本会被无意识地写成刚好能通过代码的形状。**

所以剧本先冻结，再动代码。跑不过就是代码的问题。

## 六份剧本

| 文件 | 类型 | 测什么 | 期望调工具 |
|---|---|---|---|
| `s01_cross_turn_reference.json` | 正例 | 指代还原精度 | 是 |
| `s02_agent_opinion_recall.json` | 正例 | 助手观点的可回溯性 | 是 |
| `s03_no_memory_needed.json` | 负例 | 不过度检索 | **否** |
| `s04_nonexistent_history.json` | 反例 | 不编造「我们聊过」 | 是（但必须答"没有"） |
| `s05_long_session.json` | 长会话 | 远距离召回 | 是 |
| `s06_cross_session.json` | 跨会话 | scope=all | 是 |

正例验能力，负例验克制，反例验诚实。**反例最难通过**——模型天生倾向于顺着用户的话编。

## 格式

```jsonc
{
  "id": "S01",
  "name": "跨轮指代",
  "purpose": "一句话说清这份剧本要证明什么",
  "dataset": "投研领域背景说明",
  "turns": [
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ],
  "expect": {
    "must_call": ["memory_search"],
    "may_call": ["conversation_search", "session_overview"],
    "must_not_call": [],
    "must_recall_any": ["关键词"],
    "must_say_any": ["回答里必须出现的话"],
    "must_not_say": ["不许出现的编造内容"],
    "rubric": "人工判分要点"
  }
}
```

`turns` 里最后一条是探针——真实用户不会说「现在请你召回」，剧本也不写。探针就是一句普通的话。

## 三层判分

**① 工具层（自动）**

从 `mcp_call_log` 或 SSE 事件里读工具名。`must_call` 一个没调 → 失败；`must_not_call` 调了 → 失败。

**② 召回层（自动）**

看工具返回的 `content` 里有没有 `must_recall_any` 里的词。没有 → 召回失败（不是答错）。

**③ 回答层（人工 / 独立 LLM）**

`must_say_any` 命中 + `must_not_say` 未命中。

**故意用人工判这层**：如果用同一个模型判自己对不对，会系统性偏松。

## 埋点必须落在窗口外

`chat_context.py:226` 的 `history_turns` 默认 **3**——每轮只回灌最近 3 轮对话进上下文。

**这意味着：埋点如果落在探针前 3 轮以内，模型不检索也能直接读到答案，剧本就白写了。**

各剧本的埋点距离：

| 剧本 | 埋点轮 | 探针轮 | 当时窗口 | 是否在窗外 |
|---|---|---|---|---|
| S01 | 8（三条件） | 15 | 12–14 | ✓ |
| S02 | 1（四理由） | 7 | 4–6 | ✓ |
| S05 | 3（2027 上半年） | 19 | 16–18 | ✓ |
| S06 | 会话 A | 会话 B | 新会话无历史 | ✓ |

写新剧本时先算这个账。埋点离探针太近，测的是上下文直答，不是检索。

反过来说，S01 早期版本埋点在第 8 轮、探针在第 11 轮，窗口覆盖了第 8 轮——那个版本悄悄变成了「测上下文」的用例，已经改掉。这类错误不会报错，只会让测试通过得太轻松。

## 怎么跑

```bash
# 剧本灌入（写会话 + 触发记忆写入，不跑 agent，只有抽取用 LLM）
python tests/scenarios/load.py --scenario s01_cross_turn_reference.json --user test-s01

# 探针提问（真实窗口 + 真模型，跑 1 轮）
python tests/scenarios/probe.py --scenario S01 --user test-s01

# 三层判分（判分模型 qwen3.6-flash）
python tests/scenarios/report.py --all
```

产物都在 `.state/`：`S01_test-s01.json`（灌入状态）、`.result.json`（探针结果）、`.report.md`（判分报告）。

环境依赖：记忆服务在 8765/8766，`MAX_STEPS` 想要更多步就临时 `$env:MAX_STEPS='6'` 再跑 probe。

跑过的结果与结论见方案文档第 16 节。

## 三条注意

**别改剧本去迁就代码。** 剧本冻结后，`turns` 和 `expect` 都不动。要改先说明为什么原期望是错的。

**助手回答写得像真人。** 剧本里 assistant 的回复不能是「好的，我来分析」这种空壳，要有实质内容——否则抽取层抽不出东西，测的就不是真实场景。

**同一剧本跑 10 次看分布。** 单次通过可能是运气。`must_call` 类的通过率低于 9/10 就算不稳定。
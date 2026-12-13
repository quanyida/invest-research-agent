# my-agent-testing：配置驱动的 Agent 对话测试框架

验证三件事，顺序固定：

1. **写进去了吗** —— 查 PostgreSQL，记忆条目存在、内容正确
2. **召回出来了吗** —— 看这一轮上下文装了几轮历史、有没有真的碰过记忆
3. **回答对不对** —— 交第三方模型按自然语言指令判

新增场景只写 `cases/*.yaml`，不动 `core/` 任何一行。

---

## 1. 安装

```bash
cd my-agent-testing
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.testing.example .env.testing                # 填 DSN / 裁判 key
```

`core/__init__.py` 会自动读 `.env.testing`，不覆盖已存在的真实环境变量，所以 CI 里直接注入环境变量也行。

---

## 2. 跑

```bash
# 只校验 YAML 结构，不联网（改用例后先跑这条）
pytest test_main.py -k schema -v

# 跑全部用例
pytest test_main.py -v

# 跑单个用例
pytest test_main.py -k memory_conflict -v

# 让失败信息更完整
pytest test_main.py -v --tb=long -s
```

单独执行一个用例（不经过 pytest，用于调试）：

```bash
python -m core.runner cases/memory_conflict.yaml
```

---

## 3. YAML Schema

```yaml
case_id: memory_conflict_001          # 必填，唯一
description: 一句话说明这个用例验什么
logic_user_id: pytest_mem_conflict    # 逻辑标识 → 派生成 xxx@pytest.local
setup:
  clear_db: true                      # 注册拿到 UUID 后清空该用户记忆
turns:
  - user_input: 用户说的话
    label: pref_tech                  # 可选，断言时按 label 定位这一轮
    expect_write: {kind: profile, contains: [科技]}   # 可选，只记录不硬判
    expect_recall: true               # 可选，标在 probe 轮上
assert_db: {...}                      # 见下
assert_payload: {...}                 # 见下
judge_llm:
  instruction: >-                     # 自然语言判据，写清"什么情况判不通过"
    ...
```

### assert_db 两种写法

简单键值（只查 content，适合冒烟）：

```yaml
assert_db:
  risk_preference: 激进型
```

结构化（推荐，能验"旧记忆失效"）：

```yaml
assert_db:
  kind: profile
  active_contains:  [科技]     # 有效记忆里必须有
  expired_contains: [高股息]   # 必须存在但 valid_until 非空
  forbid_active:    [高股息]   # 有效记忆里不许有
  must_source: agent_generated # 可选
  min_count: 1
  max_count: 3
```

### assert_payload 支持项

| 键 | 含义 |
|---|---|
| `max_context_turns` | 装进上下文的历史轮数上限（对 `history_turns` 计数） |
| `must_contain_memory` | 记忆关键词；先查 DB 活跃记忆有没有，再要求本轮真的碰过记忆 |
| `must_recall_memory` | 本轮记忆必须被用上，路径不限：调工具 / `memory_hits>0` / L4 注入层自报 `memory_recall_chars>0` |
| `must_call_memory_tool` | 本轮必须调用 memory_search / conversation_search 等（只在验证"工具面本身"时用） |
| `must_not_contain` | 仅在 raw payload 模式下生效 |

---

## 4. 三个必须知道的现实约束

**① 拿不到发给 LLM 的完整 payload。**
被测服务的 `llm_calls` 表只存 token 数，不存 prompt 原文；SSE 也没有 payload 事件。
所以 `payload_assertion` 默认走 **meta 级间接判定**：`history_turns` 长度 + `memory_hits` + 记忆工具调用 + DB 活跃记忆。
返回值里的 `evidence` 会标 `direct / indirect / weak`，别把间接证据当成精确结论。

如果以后服务端落盘了真实 payload（或你自己加了个 debug 端点），把 `TurnTrace` 换成 `dict` 传给 `assert_payload_rules`，就会自动走 raw 级精确匹配。

**② 409 是常态，不是异常。**
上一条 assistant 落库有 3~19 秒延迟，期间 `chat` 接口返回 `CONVERSATION_BUSY`。
runner 内建指数退避重试（默认 8 次，累计约 100 秒）；如果还是过不去，说明服务端真的卡住了，再查 `chat_runs`。
跑长回答用例时不要把这个次数调小：`CHAT_DETACH_SECONDS` 之后要等 API 的结果对账，最多再压 30 秒。

**②' 超过 30 秒的回答要续读，不是拿空。**
`POST /chat` 在 `CHAT_DETACH_SECONDS`（默认 30）后主动断流并发 `run_detached`，
客户端应改走 `GET /api/v1/messages/{id}/events?after_seq=N`。runner 已实现（`follow_detached`）。
不实现这一步，凡是超过 30 秒的回答都会被记成"空回复"，看起来像 Agent 挂了，其实是协议没跟完。

**③ 写入是异步的，DB 断言要留时间。**
抽取走 `create_task`，一轮抽出多条时每条间隔 2~3 秒，最后一条可能在 SSE `done` 之后 5 秒才落库。
`test_main.py` 里已内建 `_wait_memory_settled()`：轮询到条数连续两次不变（最多 20 秒）再断言。
如果你的抽取更慢，改这个函数的 `max_seconds`，不要改断言本身。

---

## 5. 为什么用户 ID 是逻辑标识

真实 `user_id` 是注册时生成的 UUID，YAML 里没法写死。所以 `logic_user_id` 只用来派生固定邮箱：

```
pytest_mem_conflict → pytest_mem_conflict@pytest.local
```

同一用例重复跑会命中同一用户，`clear_db` 才有意义；不同用例互不干扰。

---

## 6. 断言不短路

一个用例里六层判据（链路 / 窗口 / 召回 / DB / Payload / 裁判）是**全跑完再一起报错**的，不是第一个失败就抛。
原因：真实链路一次 15 轮要 8 分钟、几十万 token，短路等于后面四层观测点全部白跑。失败信息形如：

```
s01_cross_turn 共 3 处不通过：

[probe] 要求召回，但本轮没有调用记忆工具
...
[Payload] 无法证明记忆被注入 ...
...
[Judge] 裁判判不通过：...
```

## 7. 离线回放（复核不重跑）

每次跑批都会把每轮证据落到 `runs/<case_id>.traces.json`。断言失败后用回放复核，不再调用被测服务：

```bash
# 全量复核：DB + Payload + 链路 + 裁判（只有裁判花 1 次 LLM）
python -m core.replay runs/s01_cross_turn.traces.json cases/s01_cross_turn.yaml

# 零 token：只复核 DB / Payload / 链路
python -m core.replay runs/s01_cross_turn.traces.json cases/s01_cross_turn.yaml --no-judge
```

改断言逻辑时先回放验证，确认判据本身没写错，再决定要不要重新跑真实链路。

## 8. 目录

```
my-agent-testing/
├── core/
│   ├── __init__.py           # Settings（env 注入）+ TurnTrace + 失败信息格式
│   ├── runner.py             # YAML → 多轮对话 → CaseRun
│   ├── db_assertion.py       # 记忆写入 / 失效断言
│   ├── payload_assertion.py  # 窗口限制 + 召回证据
│   ├── llm_judge.py          # OpenAI 兼容裁判，结构化输出
│   └── replay.py             # traces.json → 离线重跑断言
├── cases/
│   ├── memory_conflict.yaml  # 偏好冲突（6 轮，probe 在第 6 轮）
│   └── s01_cross_turn.yaml   # 跨轮指代（15 轮，probe 在第 15 轮）
├── runs/                     # 每次跑批的 traces.json（证据，别删）
├── test_main.py
├── requirements.txt
├── .env.testing.example
└── README.md
```

# Agent Eval

从仓库根目录用项目 Python 运行。通用核心在 `agent_eval/core/`，只依赖标准库。参考 [OpenEvals](https://github.com/langchain-ai/openevals) 的组合评分器和轨迹比较思路。统一使用 `python -m agent_eval`，旧版评测脚本已移除。

外部题库与对照实验见 [投研 Agent 外部 Benchmark 选型](../docs/Answer-Eval/external-benchmarks.md)。

## 包边界

整个 agent_eval 目录可以独立复制。离线执行时从它的父目录运行 Python 3.12。核心、规则、记忆匹配、文件和报告只用标准库。HTTP 采集需 httpx。六维裁判重放需要 pydantic 2。在线采集另需 httpx、psycopg 3，依赖本地服务与父目录 .env 的 AGENT_DATABASE_URL。在线 --judge 沿用项目 services/agent-service 的模型客户端与配置，独立环境可传 --reviews 回放。Git 缺失或目录未受版本管理时，运行版本信息留空。

- [框架接入指南](FRAMEWORK.md) 包含架构图、用例与观测格式、黑盒和白盒语义、HTTP 和轨迹采集、电商示例及旧数据兼容方式。
- [core](core/) 只依赖标准库，包含模型、评估器、评分和报告。领域扩展接口见 [DomainPack](core/extensions.py)。
- [answer](answer/) 负责基准、参考筛查、裁判、工具使用、投研能力与专项报告。
- [Answer 用例目录](answer/cases/) 统一维护题库。[用例编写与加载](answer/cases/README.md) 说明输入、期望、评估器和历史格式的对应关系。
- [memory](memory/) 负责写入、召回、Trace、V3 采集、校准和复核。各领域的 cases、rubrics 和 tests 就近维护。
- [adapters](adapters/) 对接 API、实时会话、HTTP 和离线记录。[domains.py](domains.py) 和 [collectors.py](collectors.py) 组合领域扩展和采集插件。
- 统一入口为 `python -m agent_eval`。collect、run 和 score 支持 `--eval answer` 或 `--eval memory`，省略时保留原有行为。跨领域示例配置为 `alternative.json`。
- [兼容入口](_compat/) 支持旧模块导入和专项命令。CLI 对随包迁移的旧题库和 Rubric 路径提供回退，已有文件优先。直接读取文件请使用新路径。
- 运行 `python -m pytest agent_eval` 检查评分、采集、裁判与参考规则，需 pytest、httpx、psycopg 3 与 pydantic 2。

## 投研业务入口

在 collect、run 或 score 上选择一次 `--eval memory` 或 `--eval answer`。collect 把选择写入 run.json，后续 score 自动继承，旧采集也能在 score 时指定。run 和 score 在 `--out` 下分别按体系生成 `memory_eval/` 或 `answer_eval/`，内含 report.md、report.json 和 results.jsonl。采集文件仍在运行目录根部。省略选择且原采集没有标记时兼容旧路径（run 写 score/，score 直接写 --out）。compare 和 report 读取新旧文件。

- **Memory Eval** 以记忆管理为目标。回答可以是验证记忆使用或泄漏的探针。主测、专项、四层记忆和 V3 专用采集及校准回放均归入此类。
- **Answer Eval** 以交付质量为目标。内置回答规则、benchmark、six、tool_usage 和投研 V2 的 judge 可共用一份观测和报告。Tool Usage 可单测过程。Investment 用 investment-v2.json 和 --verdicts 复用原判决。证据和任务完成只按用例要求检查，不预设工具名称。

组合用例在同一步的 expectations.answer 放回答期望，expectations.process 放过程期望，mode 设为 combined。Rubric 按期望 ID 绑定 target、evaluator、weight、threshold、required，可用 expectation_ref 追加指标。每条声明的期望都需有规则。使用投研 V2 的 quality 时保留原参考对象和版本。工具评分读取 tool_decisions，也可从已记录的 tool_calls 投影。黑盒缺失过程观测显示 N/A，白盒缺轨迹会标出采集失败，已记录的空调用列表按真实零次评价。见 [组合回放测试](tests/test_business.py)。

## 投研专业能力对照（Answer Eval）

[investment_capability_v1](answer/cases/investment_capability_v1.jsonl) 共 48 题。A 只用题设，B 要求联网，C 同时要求计算与核验。两边使用同一份问题，不传参考要求。投研组走本地聊天，普通组使用相同模型、AgentScope 和 Tavily 工具，不加载投研提示词或 Skill。需要仓库服务依赖、配置好的 qwen3.6-flash 与 Tavily、本地 PostgreSQL、API、Agent API 和 Worker。每次选择新的输出目录，在线采集与裁判均产生费用。

```powershell
$p = ".venv/Scripts/python.exe"
$d = ".eval_data/capability-01"
& $p -m agent_eval.answer.capability --out "$d/live"
foreach ($arm in "agent","baseline") {
    & $p -m agent_eval.answer.capability_review "$d/live/$arm" "$d/scores/$arm"
}
& $p -m agent_eval.answer.capability_report "$d/pairs.jsonl" --export "$d/live" "$d/scores"
```

采集写标准 cases、observations 和 run 清单。裁判读取冻结记录，按[七维标准](answer/rubrics/investment_capability_v1.json)在每题适用维度内归一化，输出 verdicts.json 和 answer_eval/ 报告。A 意外搜索、研究检索出错或空返回、缺少轨迹不计总分。未搜索时 B 无网页证据，C 的证据分只保留题设部分（最高 50）。工具次数不加减分。只在两侧都有分数时配对。

以下命令分别用于离线复算公开明细和在本地重放单组完整裁判缓存，均不调用模型。对照组使用相应的 baseline 路径。不同采集不能直接用通用 compare。

```powershell
& $p -m agent_eval.answer.capability_report docs/Answer-Eval/investment_capability_v1.jsonl
& $p -m agent_eval score --eval answer --run "$d/live/agent" --rubric agent_eval/answer/rubrics/investment_capability_v1.json --verdicts "$d/scores/agent/verdicts.json" --out "$d/replay/agent"
```

复核混合题时，可用 `--audit LIVE NOTES` 将逐题标注绑定到两组最终正文。下例使用原实验本地归档。

```powershell
& $p -m agent_eval.answer.capability_report docs/Answer-Eval/investment_capability_v1.jsonl --audit .eval_data/REQ-EVAL-021/live docs/Answer-Eval/optimization/calculations-before.jsonl
```

标注 JSONL 每题一行，含 `id` 和两组 `agent`、`baseline`。各组记录 `answer_sha256`、`quotes`（最终正文中的连续原句）及 `result`（correct、missing、wrong、conflict）。复核人先通读定稿并复算。程序检查覆盖、指纹和引文位置，统计正确交付、同时取到网页材料及与裁判的分歧。漏答的引文只定位相关段落，不能单凭引文判断全文缺失。新采集需要重新标注。该检查不参与评分。

## 快速运行

每次选择新的输出目录。示例用项目虚拟环境，在线运行需要本地 API、Agent、Worker 与相应依赖。只连接本地开发库。测试会注册临时账号并产生真实调用成本。seeded 还会向本地 Memory V3 主动写入两条测试数据。

```powershell
$p = '.venv/Scripts/python.exe'
$d = ".eval_data/demo-$([guid]::NewGuid())"
& $p -m agent_eval run --eval memory --cases agent_eval/cases/memory/long_term/special/seeded.jsonl --live --out $d
& $p -m agent_eval score --run $d --profile agent_eval/alternative.json --out $d/alt
& $p -m agent_eval compare $d/memory_eval/report.json $d/alt/memory_eval/report.json
& $p -m agent_eval report $d/alt/memory_eval/report.json
```

换成同目录的 memory.jsonl 可检查自然对话中的偏好更新。seeded 通过本地 /v3/memories 显式准备数据，/v3/search 为独立探针。注入正文仅由本机 agent_eval.memory.trace worker 在评测请求范围内采集，聊天 SSE memory_context 只返回字符数。未启用本机采集时正文检查不可评估。actor 分隔账号，session 分隔会话。跨账号测试同时更换了租户，不覆盖同租户权限矩阵。

```powershell
$a = ".eval_data/bench-$([guid]::NewGuid())"
& $p -m agent_eval collect --eval answer --format benchmark --cases agent_eval/answer/cases/answer_benchmark_v1.jsonl --frozen .eval_data/REQ-EVAL-008/round2/regression/frozen.jsonl --out $a
& $p -m agent_eval score --run $a --judge --out $a/first
& $p -m agent_eval score --run $a --reviews $a/first/answer_eval/reviews.jsonl --profile agent_eval/alternative.json --out $a/second
```

冻结文件路径仅为本地示例。可将 --frozen 和路径换为 --live 采集新回答。--judge 显式调用现有 answer_eval 模型配置，换模型后用新输出目录。--reviews 按输入摘要复用判决。缺判决时六维检查不可评估。数值、单位及拒答筛查与六维裁判各占一半，均必过，筛查仅表示文字命中，不能证明语义正确。六维内部沿用原权重，可通过 quality.dimensions 整体替换六个权重。

导入旧记忆数据用 `run --format legacy --cases agent_eval/cases/memory/long_term/main/cases.jsonl --frozen <旧明细.jsonl> --out <新目录>`。旧探针可能截断，只按可见证据判定。pending 列出待补回答探针，旧数据中的模拟助手文本不算真实回答。

## 长期 Memory Eval 用例格式

长期 Memory 的 Main、可执行专项 smoke、Trace 都使用 core 的 TestCase/Step。
JSONL 一行一例，外层为 id、version、domain、mode、metadata、rubric_ref、steps，
步骤只提交 input 给采集器，期望放在 expectations.answer / expectations.process。
评分规则留在 memory/rubrics，不写进用例。内置 Memory 用例按 rubric_ref
自动选标准；需要实验重评时显式传 --rubric。

| 数据集 | 文件（相对于 agent_eval/cases/memory/long_term） | 运行方式 |
|---|---|---|
| Main | main/cases.jsonl，main/memory_calibration.json | V3 批量采集；review 用同一冻结观测分别评原版和校准版 |
| Special | special/seeded.jsonl，special/memory.jsonl，special/scenarios.md | Seeded 检查显式写入，Memory 检查自然对话。T01–T09 只有历史规范和证据，不计作可执行用例 |
| Trace | trace/cases.jsonl | 打开 Memory/Worker trace 采集钩子，通过通用 CLI 运行或重放 |

Main 的历史对话原文、时间和角色保存在 metadata.transcript。写入和检索探针留在
process.write / process.search。旧版丢弃原因和 scoring 标签仍可回放核查，不额外增加原来没有的评分项。
历史 JSONL 观测只通过 --format memory-process / legacy 导入；不要新建旧式用例。
历史 case 路径可用于定位新文件，不能拿新用例覆盖已有冻结运行目录。
汇总报告不把三类结果混成一个通过率；会话摘要评测和 Answer Eval 不变。

## Conversation Summary Eval · 标准 JSONL

在 agent_eval/cases/memory/conversation_summary 下：

- dialogue.jsonl 是数据夹具，不是用例。每行一轮，含两条有角色和稳定 ID 的消息、时间、
  request_id 和 run_id。产品采集仍使用原来的 100 轮历史和原始 ID。
- 根 cases.jsonl 是 26 条 answer_only 问题定义；各题自带原有回答匹配标准。
- 六个子目录各有 cases.jsonl，分别保存分段、总览、重建、召回、原文回溯、Token 的过程检查。
  过程用例通过 question_case_id、segment 或 boundary 定位已知素材，不复制问题正文。
  162 项过程检查与 26 道问题的 A/B 回答准确率独立呈现。
- 所有用例走同一个 Memory JSONL Loader；答题标准和过程标准分别绑定 summary-answer 和
  summary-process Rubric。mock_responses.json 仍是按边界索引的模型响应夹具，不是用例。
- JSON 仍用于评分报告、配置和收集产物；--summary-replay 支持用新版 Case 重评旧 collection.json。
  不需要导入已经删除的旧 Gold 格式。

## REQ-EVAL-012 · 独立评分标准

新用例在 Step 的 expectations 下按 answer、process 声明期望值。每个键对应 Rubric 的一个 criterion id。只有实际声明的期望参与计分。一个 Case 至少包含一个期望，允许有仅准备上下文的步骤。

| Case.mode | 整个场景必须出现的期望 |
|---|---|
| answer_only | 仅回答 |
| process_only | 仅过程，必须显式声明 |
| combined | 回答和过程，可分布在不同步骤 |

包含回答时允许省略 mode。不能在同一步混用 expectations 和旧版内联检查。期望值可以是 false、0、空数组或结构化对象，不能为 null。未采集到 target 时对应检查不可评估，已采集到的空数组可以正常评分。

一个过程用例及其独立标准如下。

```json
{"id":"search","version":"1","mode":"process_only","steps":[{"input":{"question":"查询最新财报"},"expectations":{"process":{"tools":["search"]}}}]}
```

```json
{"id":"tool-use","version":"1.0","criteria":[{"id":"tools","target":"events","evaluator":"trajectory","type":"tool","mode":"superset","required":true}]}
```

每个评分标准有独立 id、version 和不重复的检查 ID。target 是观测字段路径。规则可带 weight、threshold、required 和评估器参数。未绑定的期望会报错，未使用的规则不会增加分母。contains_all 和 contains_none 对列表逐项检查成员关系，对字符串按子串判断。Profile、Case、Step 的 checks 可覆盖权重和否决配置，不能替换独立标准的目标路径、评估器或用例期望。

```powershell
$p = ".venv/Scripts/python.exe"
& $p -m agent_eval collect --cases agent_eval/cases/memory/long_term/trace/cases.jsonl --live --out .eval_data/trace-v2
& $p -m agent_eval score --run .eval_data/trace-v2 --rubric agent_eval/memory/rubrics/memory-trace.json --out .eval_data/trace-score
& $p -m agent_eval run --format memory-process --cases agent_eval/cases/memory/long_term/main/cases.jsonl --frozen $historicalRows --rubric agent_eval/memory/rubrics/memory-process.json --out .eval_data/process-01
```

第一条命令依赖下文的本地跟踪进程。第三条命令中的 $historicalRows 指向已有的旧记忆采集 JSONL，搭配当前标准格式的 Main 用例使用。memory-process 只评估真实过程，回答仍待补时可沿用 legacy。两种口径的覆盖率和通过率不可直接比较。

collect 不读取评分标准。score 和 run 使用 --rubric，Python 入口为 `assess(cases, observations, profile, plugins, rubric=rule)`。报告保存完整 Rubric 和每项最终配置。更换标准后对同一 run 重新 score，输出到新目录，用 compare 对比两份 report.json。

## 兼容旧版内联用例和评分

每行一个有 id、version、domain、steps 的场景。每一步仅 input 进入驱动。answer 和 process 是检查 ID 到规则的映射，可独立省略。纯过程场景需显式声明 process_only。组合参考文本、数值和禁答项的例子如下。

```json
{"id":"demo","version":"1","steps":[{"input":{"question":"该指标是多少？"},"answer":{"metric":{"evaluator":"contains","expected":"收入"},"amount":{"evaluator":"number","expected":{"value":42,"unit":"亿元","tolerance":0.1},"required":true},"avoid":{"evaluator":"absent","expected":"美元"}},"process":{"lookup":{"path":"events","evaluator":"trajectory","type":"tool","mode":"superset","expected":["search"]}}}]}
```

- 内置 exact、contains、absent、regex、number、trajectory 和 judge。数值按相同单位的绝对容差匹配，复杂口径另写插件。轨迹支持 strict、unordered、subset、superset，方向是实际相对期望。path 从观测按点分路径读取。
- 原生冻结行格式为 `{"id":"demo","rows":[{"input":{"question":"该指标是多少？"},"observation":{"status":"done","answer":"收入42亿元","events":[]}}]}`。省略 events 表示无记录，空数组表示确实未调用。领域扩展可在 observation 下增加字段。Python 的 collect(args, driver) 可传异步生成器，接收一组输入，逐步 yield 含 observation 的字典。
- Python 调用 assess(cases, observations, profile, plugins)，观测按 (case_id, step_index) 索引。插件映射名到函数 fn(value, spec)，返回 result(百分制得分或 None, 理由, 证据)，可另附 passed=False。model_judge(cache, invoke) 接受自定义裁判函数与可保存的字典，按模型、版本、输出和期望计算键。将字典保存为 JSON 后可通过 --verdicts 离线重放。CLI 不动态执行用例里的代码。
- 规则默认值依次由用例中的检查定义、Profile.checks、Case.checks、Step.checks 逐字段覆盖。方案需要 version。weight 为正，threshold 默认 85，required 默认 false。检查、步骤、场景逐层对有分项归一。必过失败或显式采集要求未满足时判失败。必过缺失、评分器异常或全部无法评分时无法判定。其他场景按阈值判定。仅执行步骤不计分。覆盖率按可评检查占比，无法判定场景计入通过率分母。
- run.json 记录版本、来源和快照 SHA-256。cases.jsonl 与 observations.jsonl 不覆盖，重评前校验摘要。results.jsonl 和 report.json 保留有效配置、评分证据和原因，report.md 便于阅读。compare 只接受同次采集。脱敏包含凭据字段、账号标识、邮箱等，无法保证自然语言中所有隐私都被识别。仅使用测试数据，原始产物留在本地。

## REQ-EVAL-011 · 按步骤选择采集器

在 Step 的 input 中设置 `"collectors": ["agent", "research", "memory"]`。agent 生成回答、调用事件和计时，research 生成投研证据，memory 采集记忆。省略列表时保留旧版轻量采集，不启动额外跟踪或等待异步写入。显式选择 memory 才启用真实链路跟踪。采集选择控制输出字段和插件钩子，基础聊天仍执行同一套 API 和数据库快照。只做写入的 seed_preference 步骤不走聊天钩子。

从仓库根目录运行。使用本地 API、Agent API 和原有依赖，分别在两个终端用下列入口替代普通 memory-service 和 worker，避免其他 worker 消费同一队列。第三个终端执行评测。三个进程需要共享同一仓库目录。

```powershell
.venv/Scripts/python.exe -m agent_eval.memory.trace memory
.venv/Scripts/python.exe -m agent_eval.memory.trace worker
.venv/Scripts/python.exe -m agent_eval run --cases agent_eval/cases/memory/long_term/trace/cases.jsonl --live --out .eval_data/trace-01
.venv/Scripts/python.exe -m agent_eval score --run .eval_data/trace-01 --out .eval_data/replay-01
```

| 观测字段 | 来源 |
|---|---|
| memory.job / writes | 按租户、用户、请求和会话只读查询本地 55434 memory 库的抽取任务、落库条目和替代事件。等待入队约 4 秒，已入队最多轮询约 30 秒。只有 done 且无落库条目才返回空数组 |
| memory.recall | L4 实际 hybrid_search 有序候选，complete 指该次返回的全部结果 |
| memory.assembly | 打包前的画像、文档标题、筛选后记忆和打包后的 text |
| memory.context | AgentScope 注入事件或快速路径 system 消息中的记忆段。表示进入上下文，无法证明模型采用 |
| memory.mcp | Agent 主动调用 memory_search 的返回。无调用时缺失 |
| memory.ranking | probe=true 时额外执行的独立检索 |
| memory.history | 同一步同类事件超过一次时保留全部，主字段指最后一次 |

采集器使用独立本地进程内的观察钩子，不修改生产服务或返回协议。仅对注册评测账号按请求暂存到 .eval_data/traces，读取后清理。中断时可能残留明文片段，评测仅使用合成账号和数据。未开启跟踪时无法获得 L4 候选，评分按缺失数据处理。分数和检查覆盖率独立统计。

### 注册自定义采集器

在受信任的 Python 入口传入插件，JSON 只选择名称。project 接收原始执行行，返回互不冲突的顶层字段。可选 live 钩子是异步上下文管理器，在真实聊天前进入、快照完成后退出。自定义 driver 负责自己的执行生命周期。已标准化的 observation 直接回放，score 不加载采集器。

```python
from agent_eval.collectors import Collector
from agent_eval.__main__ import collect

plugins = {"duration": Collector(lambda row: {"seconds": row["wall_ms"] / 1000})}
# 在异步入口中调用，步骤 input.collectors 选择 ["agent", "duration"]
await collect(args, collectors=plugins)
```

## REQ-AGENT-007 v1.3 · Memory Eval 两个独立子集

```text
agent_eval/
├── cases/memory/
│   ├── long_term/{main,special,trace}/
│   └── conversation_summary/
│       ├── segment_quality/    ├── overview_quality/
│       ├── overview_rebuild/   ├── retrieval/
│       └── raw_recall/         └── token_efficiency/
└── memory/                    # 既有 Collector/评估器及两个子集入口
```

在已安装项目依赖的 Python 环境、仓库根目录执行。摘要执行需本机 PostgreSQL 的 `initdb` 和 `pg_ctl`；如果已加入 PATH 可省略 `--pg-bin`。每次输出目录必须是新的。

```powershell
$pg = "C:/Program Files/PostgreSQL/16/bin"
# 一起运行：长期记忆独立报告 + 摘要 Mock 快速回归
python -m agent_eval.memory --suite all --pg-bin $pg --out .eval_data/memory-all
# 只跑长期记忆；有既有 V3 采集目录时带上 --long-term-replay <目录>
python -m agent_eval.memory --suite long-term --out .eval_data/memory-long-term
# 只跑摘要真实模型（会产生成本）
python -m agent_eval.memory --suite conversation-summary --mode live --env-file .env --pg-bin $pg --out .eval_data/memory-summary-live
```

- 长期记忆 S1–S8 的 45 例 / 49 探针和原始评分未改，主测、Trace 和 T01–T09 原始规范分别归档，旧路径仍可读。`--long-term-replay` 使用原评分器对指定 V3 录制打分（v1/v2），不重新调模型。未指定录制时只生成清单及历史专项证据，不假报重新跑了 T01–T09；新录制沿用下节 V3 采集。历史专项没有统一可执行脚本。没有恢复 LongMemEval-S 或 S01。
- 摘要复用 PR #17 的合成 100 轮和 26 题，输入、来源和期望单独存放。用临时 PostgreSQL 双库、产品 Worker、内部 API 的 FastAPI TestClient、ChatContextBuilder 和新建 AgentScope 对象；不访问已有开发/生产数据库，性能数字不是上线 RTT。
- 默认 `--mode mock` 回放冻结的模型 wire 响应并注入一次错误短 ID；不发真实回答请求、不计算真实回答正确率。Mock 使用 tiktoken cl100k_base（首次可能需准备词表）。
- Live 最终上下文取服务商 usage；L1/L2/Hint/注入原文按同一单消息封装发 1 输出 token 的请求，再减空消息基线。可能额外为数十次短请求，组件计量不相加为最终上下文。缺失计为未知，绝不用字节数代替。
- `long-term/report.{json,md}` 和 `conversation-summary/report.{json,md}` 分开。摘要另有 `cases.jsonl`（逐项证据、评分和失败原因）及 `collection.json`（原始观测）。`--summary-replay <collection.json>` 只评分，不触发模型或 DB；`--strict` 让摘要存在失败项时返回 1。损坏样本对照检验评分器能识别历史退化，不混入真实模型统计。

## REQ-EVAL-013 本地 Memory V3 实测

在仓库根目录运行。开发库需已初始化，使用 memory-service 的 .env，限定 127.0.0.1 的 55434 端口和 memory 库。模型与向量服务会产生真实调用。每批独立租户，按案例分用户、按日期分会话，数据库保留测试数据。输出目录须为新目录。

```powershell
$p = ".venv/Scripts/python.exe"
& $p -m agent_eval.memory.v3 .eval_data/local45
& $p -m agent_eval.memory.review .eval_data/local45 --out .eval_data/local45-score/memory_eval
```

采集入口从固定用例向本机临时 HTTP 服务提供原文，缺少助手轮时补“收到。”以满足抽取任务的完整性要求。实际执行 V3 抽取、写入、查库、混合检索和 L4 组装。未经过聊天生成、在线消息 API、异步队列或 Dreaming，组装文本不代表模型已经采纳。

离线评分用同一份记录分别执行 v1 和 v2。v1 把 V3 类型和动作映射回旧格式。v2 使用 cases/memory/long_term/main/memory_calibration.json 覆盖指定场景，沿用其余用例的语义要求。每个用户轮独立检查写入，缺失原始记录按未知处理。允许明确列出的附加条目，不允许任意多写。独立标注的助手研究结论不计入用户写入。市场别名、空格和限定的同义表达可归一，检查时间、数值、归属、否定与已落库版本。对重复陈述检查最终无新增副本，未观察到 duplicate 事件时不推断底层去重动作。

定向复测可在采集目录后追加案例 ID。评分命令支持多个采集目录，后者按完整案例替换前者，报告 sources 记录每例来源。全量与合并结果应独立报告。

## REQ-EVAL-014 · 投研 Answer Benchmark V2

十个独立场景位于 answer/cases/investment_research_v2。每行包含用户输入、环境、停止预算和末轮 quality 期望。多轮先用新账号提问，再以同一会话追问。第一轮作为上下文，不参与计分。每轮超时 210 秒，执行次数取 steps 长度。参考快照、推导及容差不传入聊天接口。截止时间是问题要求，在线检索本身并未回滚到历史时点。

本机按 .env 启动开发服务及 Worker。以下给出本次隔离入口的复现方式，常规 8000 入口健康时可省略另起 API 并把采集行替换为 python -m agent_eval collect --live --cases $file.FullName --out "$d/full/$name"。真实采集与裁判均会产生费用。按场景串行即可，首次实测各场景并发、场景内串行。

```powershell
# 单独终端
.venv/Scripts/python.exe -m uvicorn api_service.main:app --app-dir services/api-service --host 127.0.0.1 --port 18000
```

```powershell
$p = '.venv/Scripts/python.exe'
$d = ".eval_data/bench-v2-$([guid]::NewGuid())"
foreach ($file in Get-ChildItem agent_eval/answer/cases/investment_research_v2/*.jsonl) {
    $name = $file.BaseName
    & $p -c "from agent_eval import api; from agent_eval.__main__ import main; api.API=api.API.replace(':8000/',':18000/'); main()" collect --live --cases $file.FullName --out "$d/full/$name"
    if ($LASTEXITCODE) { throw $name }
    & $p -m agent_eval.answer.investment "$d/full/$name" "$d/v24/$name"
    if ($LASTEXITCODE) { throw $name }
}
& $p -m agent_eval.answer.investment_report "$d/full" "$d/v24"
& $p -m pytest agent_eval -q -p no:cacheprovider --basetemp=".eval_data/t$([guid]::NewGuid().ToString('N').Substring(0,8))"
```

investment 调用现有 answer_eval 客户端生成模型判决，使用方案 investment-v2.4。通用 --judge 是历史六维合同，不能用于本题库。重评会校验原始采集哈希、步骤和输入，重新绑定题库参考，保留新快照及判决。仅计最终回答，不规定工具路径。按事实25、证据20、推理20、完整15、时效10、风险10加权。必须达到85、满足必答项、通过单位容差及指定日期核对且没有硬失败。硬失败分六类，须可定位到回答原文。无实质内容的服务错误模板为零分。正常交付的回答按内容评判，质量诊断单独统计。缺失判决按 unknown 统计，平均分排除 unknown，通过率分母包含全部用例。

离线仅重放已保存的可信判决，不联网、不再调用模型。每个场景的结果在 answer_eval 子目录（兼容历史 score 子目录），汇总为 v24/summary.json 和 failures.jsonl。原始采集文件可能包含第三方数据，留在本地。

```powershell
$r = "$d/v24/finance"
& $p -m agent_eval score --eval answer --run "$r/run" --rubric agent_eval/answer/rubrics/investment-v2.json --verdicts "$r/verdicts.json" --out "$d/replay-finance"
& $p -m agent_eval report "$d/replay-finance/report.json"
```

## REQ-EVAL-015 · V2 原始失败归因

本命令面向 014 的固定归档。先用原判决回放 100 题，核对原始采集、评分文件、成绩和 60 个未通过 ID，再合并 answer/cases/investment_v2_audit.tsv 中逐题复核的主次因。人工编写的归因只适用于此归档。429、末轮工具调用次数、超期引用为独立信号，不能直接确定根因。

```powershell
$p = '.venv/Scripts/python.exe'
$d = ".eval_data/REQ-EVAL-015/$([guid]::NewGuid())"
& $p -m agent_eval.answer.investment_audit .eval_data/REQ-EVAL-014 $d
```

输出 audit.md、audit.jsonl、summary.json。另选新目录并追加 --diagnose 可对原 8 条 unknown 调用 answer_eval 模型，会产生费用。独立版本 diagnostic-015 核对多行引用，保留全部行号和每个标签的一条有效原文，排除仅含题设数值的编造指控。每题单独保存判决和校验错误。模型仍可能把错期或错字段误标为编造，诊断结果不回填原报告。


## Conversation History v2: tool-selection regression

Fresh --suite conversation-summary runs use the 100-turn fixture, real L1
jobs, a disposable PostgreSQL cluster, the internal API route via TestClient,
and AgentScope's real Toolkit. --mode live --env-file PATH uses only the
configured LLM fields; --mode mock scripts tool calls and cannot measure
model tool initiative or answer accuracy. Neither mode in this suite includes
the separate long-term Memory Service; use Seeded/Trace for that boundary.

Use --out with a new path for every run. collection.json records tool
trajectories; cases.jsonl reports expected, actual, result, and measured token
usage. Evidence presence in a tool response is an observable precondition,
not proof that the model used the evidence. Tool limits and a duplicate-query
check are separate from answer grading.

Frozen v1 captures remain replayable with --summary-replay PATH using the
original Gold and scorer. Fresh v2 marks obsolete L2 and mandatory-injection
Token checks as N/A, rather than passes. Former L2 factual assertions are
additionally evaluated against L1 without overwriting their old scores. The
new token observation measures v2 input/output usage; it is not comparable
to v1's injected versus uninjected context measurements.

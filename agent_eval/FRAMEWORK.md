# Agent Eval 接入指南

默认命令 `python -m agent_eval` 使用投研领域包。接入其他 Agent 时，提供自己的输入适配器、用例、Rubric 和必要的评分器。下方的商品描述示例能在 Python 3.12 标准库环境中独立运行。

## 先跑一次电商示例

从仓库根目录执行。每次用新的输出目录，`-S` 禁用第三方包。示例只使用两件虚构商品，不访问网络。

```powershell
$p = ".venv/Scripts/python.exe"
$s = "agent_eval/examples/shop"
$d = ".eval_data/shop-" + [guid]::NewGuid().ToString("N")
& $p -S -m agent_eval.examples.shop collect --cases "$s/cases.jsonl" --live --out "$d/run"
& $p -S -m agent_eval.examples.shop score --run "$d/run" --rubric "$s/basic.json" --out "$d/basic"
& $p -S -m agent_eval.examples.shop score --run "$d/run" --rubric "$s/strict.json" --out "$d/strict"
& $p -S -m agent_eval.examples.shop compare "$d/basic/report.json" "$d/strict/report.json"
& $p -S -m agent_eval.examples.shop report "$d/strict/report.json"
```

[适配器和领域评分器](examples/shop/__init__.py)只实现了商品描述生成和特征覆盖计数。[基础规则](examples/shop/basic.json)给名称更高权重。旅行杯和随行杯都通过，平均 95.83 分。[严格规则](examples/shop/strict.json)复用 `features` 期望，增加 `contains_all` 必过项。随行杯漏写便携提绳，降到 58.33 分，两题平均 79.17 分。两次 `score` 都只读同一个 `run`。

## 架构与依赖方向

```mermaid
flowchart TD
    CLI["命令行或 Python 调用方"]
    subgraph Pack["领域包"]
        C["用例及 Rubric"]
        P["格式转换、行投影、领域评分器"]
    end
    subgraph Ext["扩展"]
        A["AgentScope / 自定义 RuntimeAdapter"]
        B["Live / HTTP / Trace / Offline"]
        A --> B
    end
    subgraph Core["通用核心"]
        T["TestCase"]
        K["Collector 接口"]
        O["Observation"]
        R["EvaluatorRegistry + Rubric"]
        S["Assessment"]
        D["Report / Compare"]
        T -->|仅执行输入| K
        K --> O
        O --> R
        T --> R
        R --> S --> D
    end
    CLI --> T
    C --> T
    C --> R
    P -.注册.-> R
    P -.投影.-> B
    B -.实现.-> K
    O --> F["冻结文件及 SHA-256"]
    F -->|重评| R
```

| 边界 | 负责的工作 | 入口 |
|---|---|---|
| Core | 规范化数据、校验输入与规则、绑定评分器、按层加权、生成报告和对比 | [core](core/)、[rubric.py](core/rubric.py) |
| Extensions | 运行被测 Agent、对接 HTTP、导入轨迹或离线观测、注册受信任的代码 | [adapters/](adapters/)、[extensions.py](core/extensions.py) |
| 投研领域包 | Answer 参考筛查、六维裁判、Tool Usage、Investment V2 数据与裁判、专项报告 | [domains.py](domains.py)、[investment.py](answer/investment.py)、[investment_report.py](answer/investment_report.py) |
| 记忆扩展 | 旧案例转换、写入和召回规则、V3 校准与生命周期。专用数据库采集仍在项目侧 | [memory.py](memory/evaluation.py)、[memory_review.py](memory/review.py)、[memory_v3.py](memory/v3.py) |

`__main__.py` 负责命令行、脱敏、文件和默认领域选择。`core` 不导入项目服务、数据库客户端、投研规则或任何 Agent Runtime。独立包可使用自己的 [入口](examples/shop/__main__.py) 调用 `main(pack=PACK, adapter=describe)`。JSON 只能引用已经注册的名字，不能指定需要加载的 Python 代码。

## 数据与采集契约

[模型](core/models.py)使用可直接 JSON 序列化的字典。下表右列是冻结文件和 Python 评分器看到的字段。重复提供别名且值冲突会报错。

| 对象 | 可接受的输入 | 规范化结果 |
|---|---|---|
| TestCase | `case_id`、`version`、单轮 `request` 或 `input` | `id`、`version`、`steps[0].input` |
| 多轮 | `steps` 内逐轮给 `input` 或 `request`，可有准备步骤 | 按顺序向同一适配器传递输入列表。步骤号从 0 开始 |
| 期望 | `expected_outcome`，含 `answer` 或 `process` 下的检查名和值 | `steps[i].expectations`。顶层期望属于最后一步，原内联检查继续有效 |
| 说明 | `name`、`description`、`environment`、`stopping_criteria`、`rubric_ref`、`tags`、`metadata` | 停止条件存为 `stop`。这些字段记录用例上下文，实际执行策略由适配器实现。重评由显式传入的 Rubric 决定 |
| Observation | `case_id`、`step`、`request`、`final_answer`、`execution_status`、`execution_trace` | `case`、`step`、`input`、`answer`、`status`、`events` |
| 扩展观测 | `evidences`、`memory_observations`、`token_usage`、`latency_ms` | `evidence`、`memory`、`usage`、`wall_ms`。`tool_calls`、`llm_calls`、`citations`、`error`、`metadata` 和扩展字段按原名保留 |

`normalize_case` 与 `normalize_observation` 在进入评分前统一字段。步骤输入和采集身份必须匹配。观测字段可省略，`null` 表示未取得，`[]` 表示已观测且为空。缺少模型判决时按数据不足处理，可补判决缓存，不要求重跑 Agent。

| 采集入口 | 数据源及格式 |
|---|---|
| `--live` | 默认 `AgentScopeAdapter` 复用 `live.chat` 和 `api.snapshot`。显式选择 memory 仍经 `memory/capture.py`、`memory/trace.py`，按请求隔离。`collectors.py` 中的原 `Collector(project, live)` 是行投影和钩子 |
| `--http URL` | 以每步原始输入为 JSON 请求体发起 POST，同一用例共享 HTTP 会话。响应应为单个 Observation 对象。超时或 HTTP 失败记录错误类型。只向可信端点发送测试输入 |
| `--trace FILE` | 按用例和步骤读取导出的轨迹。`trace` 可为事件列表或含 `tool_calls`、`llm_calls` 等字段的对象，也可直接传 `execution_trace` |
| `--frozen FILE` | 接受 JSON 数组、单个 JSON 对象或 JSONL。可直接导入 `observations.jsonl`，也保留 `id + rows`、投研原始行和旧记忆格式 |

单行黑盒观测和白盒轨迹示例分别如下。两行代表两种可选数据源，同一个用例步骤只允许一条记录。

```jsonl
{"case_id":"demo","step":0,"request":{"q":"查询"},"final_answer":"已找到"}
{"case_id":"demo","step":0,"request":{"q":"查询"},"final_answer":"已找到","trace":[{"type":"tool","name":"search"}]}
```

[Collector 接口](core/collection.py) 的 `collect(case_id, inputs)` 异步逐步返回观测。`collect_steps` 负责核对身份、执行输入和步数。运行时适配器只需实现 `async def adapter(inputs)` 并逐步 `yield` 响应。执行输入取自 `steps[].input` 的深拷贝，框架不传期望、阈值或评分规则。接入 LangGraph 等运行时可在适配器内管理会话、调用图并转换输出，当前包没有引入此类依赖。

## 评分与重评

`mode` 继续声明期望分组，可选 `answer_only`、`process_only`、`combined`。独立的 `observation_mode` 可以在用例或步骤上设置。步骤设置优先。

| 观测模式 | 缺失与失败处理 |
|---|---|
| `auto`（默认） | 仅有回答时，缺失的过程检查记为 N/A。已有部分轨迹但缺少某个指标所需字段时记数据不足 |
| `black_box` | 只需输入和最终输出。未取得的过程目标记 N/A，已观测的值仍参与对应检查 |
| `white_box` | 要求取得轨迹。字段缺失时列入 `collection_errors` 并判场景失败。用例或步骤可用 `required_fields` 精确列出必须采集的观测路径，例如 `["memory.recall","tool_calls"]` |

每个评分器接收 `(case, observation, spec)`。`spec` 含已绑定的 `expected`、观测路径 `path`、`threshold`、`weight`、`required` 和评分器自己的参数。推荐只读输入并返回 `result(score, reason, evidence, ...)`。可以直接在 `DomainPack.evaluators` 注册函数，也可对单次评估使用 [EvaluatorRegistry](core/evaluator.py)。

```python
from agent_eval.core import EvaluatorRegistry, assess, result

def feature_coverage(case, observation, spec):
    features = spec["expected"]
    hits = [x for x in features if x in observation["answer"]]
    return result(len(hits), "商品特征命中数", hits, max_score=len(features))

registry = EvaluatorRegistry()
registry.register("feature_coverage", feature_coverage)
# cases 和 rubric 可直接取自 examples/shop，observations 用 (case_id, step) 作键。
report = assess(cases, observations, {"version": "v1"}, registry=registry, rubric=rubric)
```

原有 `fn(value, spec)` 插件可继续传给 `assess(..., plugins)`，或使用 `value_evaluator(fn)` 适配。规则、程序和裁判共用同一条汇总路径。`model_judge(cache, invoke)` 仅在显式提供 `invoke` 时请求新判决。CLI 的 `--verdicts` 读取已有模型缓存。`--reviews` 和 `--judge` 仍专用于默认投研包的 Answer 六维评估。

[统一结果](core/models.py)包括 `evaluator_id`、`score`、`max_score`、`passed`、`reason`、`evidence`、`details`、`status`。投研的维度和硬失败等旧字段继续保留。

| 检查状态 | 分数和判定 |
|---|---|
| `scored` | 包括真实的 0 分。满分默认 100，其他量表保留原始得分，判定和加权时换算成百分制 |
| `not_applicable` | 指标不适用，分数和通过标记均为 null |
| `insufficient_data` | 缺少观测、证据或判决，无法可靠评分 |
| `error` | 评分器执行异常。仅记录异常类型，其他检查继续执行。非法分数、错误的规则契约仍会拒绝评分 |

检查、步骤、场景逐层按有分项归一。必过项失败或采集要求未满足时场景失败。必过项缺分、评分器异常或全场景缺分时场景无法判定。其他情况按场景阈值判定。覆盖率分母保留全部已绑定检查，通过率分母保留全部场景。报告用 `evaluation_statuses` 分列上述状态。

`collect` 只采集，`run` 在采集前预校验评分配置并执行一次 `score`。新规则可通过 `expectation_ref` 复用已冻结的期望，不改用例、不增加运行次数。`target` 或 `requires` 依赖的新字段缺失时，报告的 `recollect` 和终端会列出用例、步骤及待采集字段。注册时也能指定 `registry.register(name, fn, requires=["tool_calls"])`。重评不调用运行时，始终写新目录并核对两个快照的 SHA-256。

## 迁移与限制

| 原入口 | 现在的实现与兼容方式 |
|---|---|
| `agent_eval.__init__` | 继续导出 `assess`、`rule`、`model_judge`、`validate` 等，内部使用 `core/models.py`、`core/evaluator.py`、`core/assessment.py` |
| `__main__.collect / score` | 保留旧参数和命令。采集改用 `adapters/` 和 `collect_steps`。`core/report.py` 负责 Markdown 和按场景、步骤、分组、检查 ID 对比 |
| `domains.benchmark / reference / legacy / writes / probe` | 题库转换见 [Answer Loader](answer/cases/loaders.py)，参考校验和记忆评估分别见 `answer/reference.py` 和 `memory/evaluation.py`。原导入路径仍可调用。`domains.evaluators(reviews)` 兼容双参数插件 |
| `memory_review.replay` | V1、V2 使用同一个 Memory 领域注册表和 Core，保留独立采集、匹配、校准和生命周期规则 |
| Investment V2 审计 | 对历史 `degraded` 汇总使用当时的统计口径，只在核对旧结果时排除新加的四个结果元数据字段。全量保留原判决、配置、依据、分数、顺序和指纹检查 |

原 Case、Rubric 和冻结文件均无需批量改写。`compare` 只接受同一采集，按检查 ID 显示新增、移除和配置变化。来自不同采集的报告要分开阅读。脱敏不能识别自然语言中的所有隐私，真实观测、账号和模型判决保留在本地。

当前 HTTP 适配器面向一次请求返回一个 JSON 响应的接口。专有鉴权、流式协议、特定运行时的图状态和停止策略应由对应适配器处理。进一步接入新领域时，先用离线样本确认字段和分母，再为必须依赖内部轨迹的指标声明采集要求。

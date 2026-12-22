# 开发交付报告 · Answer Eval 用例格式与加载入口统一

| 项目 | 内容 |
|---|---|
| REQ-ID | [REQ-EVAL-023](../../requirements/active/REQ-EVAL-023.md) |
| 开发分支 | `feature/REQ-EVAL-023` |
| 比对基线 | `5743f6f7bc738b6f85c9999cfa8bc9eedca0e652` |
| 实现 Commit SHA | `7f0716254bd8ea6034f7d8d59aa023251be213c9` |
| 验证范围 | 离线静态检查、用例加载、契约和 CLI 帮助。独立验收待 WorkBuddy 完成 |

## 实现内容与分类

14 个 JSONL 共 224 条用例。保留原有题号、文件名、场景分片、问题顺序、上下文、采集插件和期望。加载器把编写格式转换成原有运行格式。采集按问题轮次执行，同一轮的检查共用观测。

| 模块 | 迁移前输入与读取 | 采集、评估与职责 |
|---|---|---|
| Answer Benchmark | 60 行扁平 `id/question/context/targets` 等字段。CLI 通过 `--format benchmark` 转成步骤 | 独立通用基准。可采集或导入。56 个单轮、4 个追问。末轮 research 同时供 benchmark 参考筛查和 six 六维判断，沿用原有内联规则 |
| Investment Capability | 48 行 `metadata.scene/group` 和 `steps[].expectations.answer.capability`，专用脚本读取同一文件 | 独立能力基准。A/B/C 各 16 题。agent 和 baseline 是同题对照的两种采集配置，各自采集一次。agent、research、tool_usage 投影共用各组观测。七维规则见 `investment_capability_v1.json`，后续复核使用冻结结果 |
| Investment Research V2 | 10 个场景 100 行，原生步骤，附 scenario、difficulty、environment、stop、threshold，按场景读取和核对归档 | 独立专项基准。90 个单轮、10 个双轮。agent 和 research 投影，追问留在同一会话，只对末轮 quality 使用 `investment-v2.json` 与 judge。可从已有观测及判决回放 |
| Tool Usage | 两份 process_only 步骤文件，各 8 行，顶层问题与步骤重复。回归样本保留不同 ID 和会话 | 过程评估器附带两组独立过程样本。可复用已有工具轨迹，或单独采集。tool_usage 投影为 tool_decisions，按 `tool-usage-v1.json` 绑定过程指标，也可与投研判断共用一轮 |
| Reference | 通用题的参考字段及已有 research 观测，V2 数值筛查也使用 screen | 参考校验器。检查数值、单位、拒答和追问上下文，保留报告期和来源等参考信息。无独立题库或额外 Agent 调用 |
| Investment Audit | 固定归档的 run、观测、原判、缓存和 60 条人工 TSV 标注，按 ID 关联 | 专项结果审计。校验历史队列与判决后分析工具、引用和归因。默认离线，原有显式 `--diagnose` 才请求额外裁判。无需重新执行 Agent |

## Schema 与加载

[编写指南](../../agent_eval/answer/cases/README.md) 包含完整示例。[schema.py](../../agent_eval/answer/cases/schema.py) 校验下列字段。

| 字段 | 内容 |
|---|---|
| case_id、category、version | 题号、题库类型、原版本。加载时检查非空和重复 ID，测试再跨文件核对唯一性 |
| input | 末轮 question、可选 context 前序输入列表、requires_context、session、collectors。期望及元信息不进入问题 |
| expected | 按 answer 和 process 分组，支持 reference、capability、quality 与工具指标扩展 |
| evaluators | 非空且无重复的评估器名，须与期望匹配。注册名 benchmark 对应 Reference，six 对应六维裁判，两套投研标准均通过 judge 绑定 |
| metadata | 按场景保留原分类、分组、场景、难度、环境、停止条件或回归套件信息 |

[loaders.py](../../agent_eval/answer/cases/loaders.py) 提供 `load_cases(path)` 读取编写格式，`load_native_cases(path)` 输出历史 `id/steps` 运行格式。CLI 读取内置题库时使用同一加载器，外部统一用例也会经过同一校验和转换。通用题规则移至 `rubrics/answer_benchmark.py`。V2 运行所需的 85 分阈值从原有规则读取。保留独立的 Collector、Evaluator 和 Rubric，未改核心评分算法。

## 目录与文件映射

下列为实现提交中 Answer 目录全部受版本控制的文件。

```text
agent_eval/answer/
├── __init__.py
├── capability.py
├── capability_report.py
├── capability_review.py
├── cases/
│   ├── README.md
│   ├── __init__.py
│   ├── answer_benchmark_v1.jsonl
│   ├── investment_capability_v1.jsonl
│   ├── investment_research_v2/
│   │   ├── compare.jsonl
│   │   ├── conflict.jsonl
│   │   ├── facts.jsonl
│   │   ├── finance.jsonl
│   │   ├── follow.jsonl
│   │   ├── industry.jsonl
│   │   ├── logic.jsonl
│   │   ├── risk.jsonl
│   │   ├── time.jsonl
│   │   └── valuation.jsonl
│   ├── investment_v2_audit.tsv
│   ├── loaders.py
│   ├── schema.py
│   ├── tool_usage_regression_v1.jsonl
│   └── tool_usage_v1.jsonl
├── collectors.py
├── domain.py
├── investment.py
├── investment_audit.py
├── investment_report.py
├── judge.py
├── reference.py
├── rubrics/
│   ├── answer_benchmark.py
│   ├── investment-v2.json
│   ├── investment_capability_v1.json
│   └── tool-usage-v1.json
├── tests/
│   ├── __init__.py
│   ├── test_capability.py
│   ├── test_cases.py
│   ├── test_investment.py
│   ├── test_investment_audit.py
│   ├── test_judge.py
│   ├── test_reference.py
│   └── test_tool_usage.py
└── tool_usage.py
```

下表路径相对 `agent_eval/answer/cases/`。原路径直接迁移内容，避免破坏脚本通配符、场景目录名和历史文档。

| 旧文件 | 新文件 | 改动 |
|---|---|---|
| answer_benchmark_v1.jsonl | 同路径 | 原分类进 metadata.topic，前问进 input.context，参考字段进 expected.answer.reference |
| investment_capability_v1.jsonl | 同路径 | 步骤拆分为 input 和 expected，保留分组与场景 |
| investment_research_v2/*.jsonl | 同名 10 个文件，见目录树 | 先前输入按序进 context，末轮 quality 与原始参考对象保留 |
| tool_usage_v1.jsonl | 同路径 | 保留一份问题与过程期望 |
| tool_usage_regression_v1.jsonl | 同路径 | 保留重复实验的会话、独立 ID 和过程期望 |
| investment_v2_audit.tsv | 同路径、内容不变 | 人工标注，排除在题库加载范围外 |

## 文件变更清单

- 新增 `agent_eval/answer/cases/{__init__.py,schema.py,loaders.py,README.md}`、`agent_eval/answer/rubrics/answer_benchmark.py` 与 `agent_eval/answer/tests/test_cases.py`。
- 修改上表 14 个 JSONL 和 `agent_eval/__main__.py`、`agent_eval/answer/reference.py`、`agent_eval/answer/tests/test_reference.py`、`agent_eval/answer/tests/test_tool_usage.py`。
- 更新 `agent_eval/README.md`、`agent_eval/FRAMEWORK.md`、`requirements/backlog.md`。新增需求规格与本报告。精确差异可用 `git diff --name-status 5743f6f..feature/REQ-EVAL-023` 查看。

## 兼容性、架构与数据库

- `agent_eval/cases/...` 继续通过原资源解析入口回退到 `agent_eval/answer/cases/...`。保留 CLI 参数、旧扁平输入转换、原生步骤和历史模块导入。旧脚本直接解析原始 JSONL 时需要改用加载器。
- 历史归档的 `cases.jsonl`、`observations.jsonl`、`run.json`、评分缓存与报告没有改写。保留旧报告使用的字段内容与顺序。
- 未修改 Core、Memory、业务服务、数据库或已确认的服务边界。无需数据库迁移。

## 轻量检查

| 检查 | 结果 |
|---|---|
| 对 9 个改动 Python 文件逐个执行内置 compile，检查 Git Diff 空白错误 | 通过 |
| 迁移前从基线加载 14 个文件，以原 benchmark 适配器转换通用题。迁移后逐行比对原生字典及按 save 相同规则序列化的文本 | 224/224 相等。全局唯一 ID 224 个，新旧题库路径一致 |
| 用 Core plan 静态绑定原有规则 | 通用 120 项、能力 48 项、专项 100 项、工具基础 32 项、工具回归 41 项。未执行评分 |
| 下方定向 Schema、用例与标注加载测试 | 8 项通过 |
| `python -m agent_eval [子命令] --help` 和 `python -m agent_eval.answer.<模块> --help` | 主入口、collect、run、score、compare、report 和 capability、capability_review、capability_report、investment、investment_audit 共 11 个入口通过 |

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest agent_eval/answer/tests/test_cases.py agent_eval/answer/tests/test_investment.py::test_benchmark_contract agent_eval/answer/tests/test_capability.py::test_capability_design agent_eval/answer/tests/test_reference.py::test_coverage agent_eval/answer/tests/test_investment_audit.py::test_review_coverage_and_labels -q --tb=short -o asyncio_default_fixture_loop_scope=function -p no:cacheprovider
```

## 已知问题、风险与下一步

- 原有 `agent_eval.answer.investment_report` 按位置读取两个目录。不支持单独的 `--help`，传入会触发参数解包错误。原双目录调用方式保留。
- 本次仅验证数据加载、规则绑定和静态契约。未启动服务，未调用模型或 Tavily，未跑真实 Benchmark、Memory Eval、完整 pytest 或历史评分回放。实际评分与线上行为未实测。
- WorkBuddy 可重点复核跨文件唯一性、B57–B60 和 follow 场景的上下文、双组能力题的同题一致性、工具回归会话及历史缓存所依赖的字段。

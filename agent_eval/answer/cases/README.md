# Answer Eval 用例

每个 JSONL 文件每行一个用例，全部题库共用 [AnswerCase](schema.py)。新增用例时在对应文件中分配全局唯一的 `case_id`，不要把执行产物写入题库。

| 文件 | 数量 | category | 期望与评估器 |
|---|---:|---|---|
| [通用回答](answer_benchmark_v1.jsonl) | 60 | answer_benchmark | `answer.reference` 供 benchmark 参考筛查，six 复用同一回答做六维评估 |
| [投研能力](investment_capability_v1.jsonl) | 48 | investment_capability | `answer.capability` 供投研能力 judge 使用，含分组、必答项、适用维度 |
| [投研专项 V2](investment_research_v2/) | 100 | investment_research | `answer.quality` 供专项 judge 使用，含来源、时间、推导与数值要求 |
| [工具基础](tool_usage_v1.jsonl) / [工具回归](tool_usage_regression_v1.jsonl) | 8 + 8 | tool_usage | `process` 按指标 ID 声明工具预期，由 tool_usage 检查过程记录 |

[investment_v2_audit.tsv](investment_v2_audit.tsv) 是 REQ-EVAL-014 固定归档的人工标注，通过 ID 关联 60 条未通过记录，不作为测试输入。对照实验的两组共用同一份能力题库。

## 一条用例

以下示意为单轮工具过程检查。真实文件中每条记录占一行。

```json
{
  "case_id": "example-01",
  "category": "tool_usage",
  "version": "1.0",
  "input": {"question": "解释毛利率的定义", "collectors": ["tool_usage"]},
  "expected": {"process": {"unnecessary_call": {"need_external": false}}},
  "evaluators": ["tool_usage"],
  "metadata": {"suite": "base"}
}
```

- `version` 沿用题库原版本。通用回答使用 `benchmark-v1`，能力题使用 `1`，专项使用 `2.0`，工具题使用 `1.0`。
- `input.question` 为末轮提问。追问把此前各轮输入按时间顺序放入 `input.context` 数组，并设 `requires_context` 为 true。按需指定 `session` 和 `collectors`。只把各轮输入交给采集器。
- `expected` 分为 `answer` 和 `process`，按需填写。评估器名称须与期望匹配。通用题可单独执行 benchmark 或同时执行 six。投研题可追加过程期望和 tool_usage，并确保采集器包含工具观测，评分时提供覆盖两组指标的组合 Rubric。多项检查共用末轮观测。
- `metadata` 保留题库特有信息。通用题填写原分类 `topic`，能力题保留 `scene` 与 `group`，V2 保留 `scenario`、`difficulty`、`environment` 和 `stop`。评分标准在 [rubrics](../rubrics/) 中维护。

## 只读加载

在仓库根目录使用项目 Python。以下代码只加载数据，不采集或评分。

```python
from agent_eval.answer.cases.loaders import ROOT, load_cases, load_native_cases

path = ROOT / "investment_research_v2" / "follow.jsonl"
cases = load_cases(path)         # 编写格式，含 case_id、input 和 expected
runs = load_native_cases(path)   # 既有运行格式，含 id 和 steps
```

CLI 的 `--cases` 可直接接收统一格式，也保留历史 `--format benchmark` 和原生 `steps` 输入。题库路径与场景文件名保持不变。直接解析 JSONL 的脚本应使用上述加载器。历史运行目录中的 `cases.jsonl`、观测、裁判缓存和报告沿用原有格式。

在仓库根目录运行 `python -m pytest agent_eval/answer/tests/test_cases.py -q` 可检查格式、ID、数量、上下文和规则绑定。

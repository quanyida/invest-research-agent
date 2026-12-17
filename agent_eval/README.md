# Agent Eval · REQ-EVAL-009

从仓库根目录用项目 Python 运行。核心在 `agent_eval/__init__.py`，只依赖标准库。参考 [OpenEvals](https://github.com/langchain-ai/openevals) 的组合评分器和轨迹比较思路。统一使用 `python -m agent_eval`，旧版评测脚本已移除。

## 包边界

整个 agent_eval 目录可以独立复制。离线执行时从它的父目录运行 Python 3.12。核心、规则、记忆匹配、文件和报告只用标准库。六维裁判重放需要 pydantic 2。在线采集另需 httpx、psycopg 3，依赖本地服务与父目录 .env 的 AGENT_DATABASE_URL。在线 --judge 沿用项目 services/agent-service 的模型客户端与配置，独立环境可传 --reviews 回放。Git 缺失或目录未受版本管理时，运行版本信息留空。

- __init__.py、__main__.py 提供评分和命令行。domains.py 做格式转换。
- api.py、live.py 负责真实采集。reference.py、judge.py、memory.py 提供领域规则。
- cases/ 固定两份 v1 基准快照，后续在包内独立维护。根目录有两个多轮用例和一份替代评分方案。
- 运行 `python -m pytest agent_eval` 检查评分、采集、裁判与参考规则，需 pytest、httpx、psycopg 3 与 pydantic 2。

## 快速运行

每次选择新的输出目录。示例用项目虚拟环境，在线运行需要本地 API、Agent、Worker 与相应依赖。只连接本地开发库。测试会注册临时账号并产生真实调用成本。seeded 还会向本地 Memory V3 主动写入两条测试数据。

```powershell
$p = '.venv/Scripts/python.exe'
$d = ".eval_data/demo-$([guid]::NewGuid())"
& $p -m agent_eval run --cases agent_eval/seeded.jsonl --live --out $d
& $p -m agent_eval score --run $d --profile agent_eval/alternative.json --out $d/alt
& $p -m agent_eval compare $d/score/report.json $d/alt/report.json
& $p -m agent_eval report $d/alt/report.json
```

换成 memory.jsonl 可检查自然对话中的偏好更新。seeded 通过本地 /v3/memories 显式准备数据，/v3/search 为独立探针。真正注入的内容取自聊天 SSE memory_context，两者分别评价。actor 分隔账号，session 分隔会话。跨账号测试同时更换了租户，不覆盖同租户权限矩阵。

```powershell
$a = ".eval_data/bench-$([guid]::NewGuid())"
& $p -m agent_eval collect --format benchmark --cases agent_eval/cases/answer_benchmark_v1.jsonl --frozen .eval_data/REQ-EVAL-008/round2/regression/frozen.jsonl --out $a
& $p -m agent_eval score --run $a --judge --out $a/first
& $p -m agent_eval score --run $a --reviews $a/first/reviews.jsonl --profile agent_eval/alternative.json --out $a/second
```

冻结文件路径仅为本地示例。可将 --frozen 和路径换为 --live 采集新回答。--judge 显式调用现有 answer_eval 模型配置，换模型后用新输出目录。--reviews 按输入摘要复用判决。缺判决时六维检查不可评估。数值、单位及拒答筛查与六维裁判各占一半，均必过，筛查仅表示文字命中，不能证明语义正确。六维内部沿用原权重，可通过 quality.dimensions 整体替换六个权重。

导入旧记忆数据用 `run --format legacy --cases agent_eval/cases/memory_eval_cases_v1.jsonl --frozen <旧明细.jsonl> --out <新目录>`。旧探针可能截断，只按可见证据判定。pending 列出待补回答探针，旧数据中的模拟助手文本不算真实回答。

## 自定义用例和评分

每行一个有 id、version、domain、steps 的场景。每一步仅 input 进入驱动。answer 和 process 是检查 ID 到规则的映射，可独立省略。场景至少有一项回答期望。组合参考文本、数值和禁答项的例子如下。

```json
{"id":"demo","version":"1","steps":[{"input":{"question":"该指标是多少？"},"answer":{"metric":{"evaluator":"contains","expected":"收入"},"amount":{"evaluator":"number","expected":{"value":42,"unit":"亿元","tolerance":0.1},"required":true},"avoid":{"evaluator":"absent","expected":"美元"}},"process":{"lookup":{"path":"events","evaluator":"trajectory","type":"tool","mode":"superset","expected":["search"]}}}]}
```

- 内置 exact、contains、absent、regex、number、trajectory 和 judge。数值按相同单位的绝对容差匹配，复杂口径另写插件。轨迹支持 strict、unordered、subset、superset，方向是实际相对期望。path 从观测按点分路径读取。
- 原生冻结行格式为 `{"id":"demo","rows":[{"input":{"question":"该指标是多少？"},"observation":{"status":"done","answer":"收入42亿元","events":[]}}]}`。省略 events 表示无记录，空数组表示确实未调用。领域扩展可在 observation 下增加字段。Python 的 collect(args, driver) 可传异步生成器，接收一组输入，逐步 yield 含 observation 的字典。
- Python 调用 assess(cases, observations, profile, plugins)，观测按 (case_id, step_index) 索引。插件映射名到函数 fn(value, spec)，返回 result(百分制得分或 None, 理由, 证据)，可另附 passed=False。model_judge(cache, invoke) 接受自定义裁判函数与可保存的字典，按模型、版本、输出和期望计算键。将字典保存为 JSON 后可通过 --verdicts 离线重放。CLI 不动态执行用例里的代码。
- 规则默认值依次由用例中的检查定义、Profile.checks、Case.checks、Step.checks 逐字段覆盖。方案需要 version。weight 为正，threshold 默认 85，required 默认 false。检查、步骤、场景逐层对有分项归一。必过失败优先，其次是必过缺失或全部无法评分，再按场景阈值判定。仅执行步骤不计分。覆盖率按可评检查占比，无法判定场景计入通过率分母。
- run.json 记录版本、来源和快照 SHA-256。cases.jsonl 与 observations.jsonl 不覆盖，重评前校验摘要。results.jsonl 和 report.json 保留有效配置、评分证据和原因，report.md 便于阅读。compare 只接受同次采集。脱敏包含凭据字段、账号标识、邮箱等，无法保证自然语言中所有隐私都被识别。仅使用测试数据，原始产物留在本地。

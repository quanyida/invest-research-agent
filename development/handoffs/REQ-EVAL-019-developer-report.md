# 开发交付报告 · 通用 Agent 评估框架与领域扩展

- [REQ-EVAL-019](../../requirements/active/REQ-EVAL-019.md) · [原始需求](../../agent_eval/agent_eval优化.md) · DEV_DONE，待独立验收
- 分支 `feature/REQ-EVAL-019`，基线 `37fa99bfc106474aa1cce107b13fbe462204abaa`
- 开发 Commit SHA 为 `821087fb10dbe343c8f5a56b2747434f3fb7190f`。用 `git diff 37fa99b 821087f` 复核实现。后续提交仅登记 DEV_DONE 和本报告。
- [框架接入指南](../../agent_eval/FRAMEWORK.md) 包含架构图、模块映射、核心数据结构、运行时协议、迁移和可执行的非投研示例。

## 实现内容

开发前分析见[规格](../../requirements/active/REQ-EVAL-019.md)。原评分汇总和业务规则已有一定分离，主要耦合点在命令行分支、行投影、旧数据转换和各类评分函数的入参。保留现有文件入口，只抽取运行时无关的部分。

| 需求验收项 | 实现与验证 |
|---|---|
| A1–A3 核心、Case、Observation | JSON 兼容模型，支持单轮和多轮。校验身份、输入、重复、缺失、冲突和序列化。旧用例、旧标准及原测试文件未改 |
| A4–A6 注册、Rubric、评分状态 | Registry 统一新旧评分器、规则、程序和缓存裁判。保留门槛、权重、硬失败和分母。非百分制保留原分，29/50 在 58 分边界通过。评分器异常隔离 |
| A7–A10 黑白盒、离线与 AgentScope | 四种采集路径共用输入隔离和身份校验。验证本机 HTTP 200/500、乱序轨迹、AgentScope 驱动与钩子、白盒缺失和已观察的空调用。运行中断不写完成清单 |
| A11–A14 旧体系 | 真实 Memory、Memory V3、Answer 和 Investment 归档回放。两份 Tool Usage 原题集用可复现的执行样例对照。详见下表 |
| A15–A17 命令链、重评和对比 | 商品描述包通过 `run / collect / score / compare / report` 和标准库隔离验证。更换权重、阈值、增加必过项后不重跑。缺字段列明场景、步骤和重采路径。跨采集对比被拒绝 |

## 修改文件

下表文件名相对 `agent_eval/`，项目目录另标。无批量迁移、删除题库或更换现有 Rubric。

| 文件 | 变更 | 用途 |
|---|---|---|
| `core/__init__.py`、`core/models.py`、`core/collection.py`、`core/evaluator.py`、`core/assessment.py`、`core/report.py` | 新增及提取 | 数据、采集协议、评分注册、层级汇总、报告及版本比较 |
| `__init__.py`、`__main__.py`、`rubric.py` | 修改 | 兼容旧入口，统一采集写盘、重评和期望复用 |
| `adapters.py`、`extensions.py` | 新增 | 运行时与离线数据适配、领域包接口 |
| `domains.py`、`reference.py`、`memory.py`、`memory_review.py` | 修改及迁移 | 投研包注册，Answer 与 Memory 转换归属各自模块，V3 复用同一注册接口 |
| `collectors.py`、`tool_usage.py` | 修改 | 只保留允许的调用字段，区分未观测、空集合和不适用 |
| `investment.py`、`investment_report.py`、`investment_audit.py` | 修改 | 保留非法判决拒绝行为，按历史字段兼容审计 |
| `examples/shop/__init__.py`、`__main__.py`、`cases.jsonl`、`basic.json`、`strict.json` | 新增 | 商品描述适配器、领域评分器、两个用例及两套规则 |
| `test_framework.py`、`test_adapters.py`、`test_regression.py`、`test_shop.py` | 新增 | 分别新增 20、23、4、2 个测试 |
| `agent_eval优化.md`、`FRAMEWORK.md`、`README.md` | 登记原始需求、新增、修改 | 需求原文、架构和接入说明 |
| 项目 `requirements/active/REQ-EVAL-019.md`、`requirements/backlog.md`、`development/handoffs/REQ-EVAL-019-developer-report.md` | 新增、修改 | 规格、状态和开发交接 |

## 数据库变更

无。没有迁移或回滚脚本。不改生产 Agent、Runtime、系统提示、技能、工具或微服务。回退代码可继续读取原始归档。

## 架构决策

未改变已确认的服务边界。Core 依赖标准库和通用 Rubric。运行时只收到输入副本。投研领域规则由默认包注册，专属的 Memory V3 采集和数据库逻辑留在包外层。LangGraph 仅提供可实现的通用适配协议，未安装运行时。

## 测试情况

在 Windows 本机使用项目虚拟环境。以下命令使用各自独立的临时目录，避免默认 pytest 临时目录的本机权限问题。

```powershell
$p = ".venv/Scripts/python.exe"
$t = ".eval_data/REQ-EVAL-019/" + [guid]::NewGuid().ToString("N")
& $p -m pytest agent_eval -q -p no:cacheprovider --tb=short --basetemp="$t-eval"
& $p -m pytest agent_eval tests -q -p no:cacheprovider --tb=short --basetemp="$t-all"
& $p -m agent_eval.investment_audit .eval_data/REQ-EVAL-014 "$t-audit"
```

- 基线 `agent_eval` 149 项通过。开发版 198 项通过，其中 49 项新增。项目与评估包合跑 753 项通过。Starlette/AnyIO 有一条弃用警告，pytest-asyncio 启动时提示尚未设置默认事件循环作用域。
- 用 `git archive 821087f agent_eval` 导出独立目录。首次运行的 34 个临时目录夹具受本机默认目录访问权限影响，改用 `--basetemp=isolated-tmp` 后 198 项全部通过，未跳过测试。
- 用 `python -S -m agent_eval.examples.shop` 实际执行[五条示例命令](../../agent_eval/FRAMEWORK.md)。基础 95.83 分、2/2 通过，严格 79.17 分、1/2 通过。重评前后 `observations.jsonl` 的 SHA-256 均为 `bd017bf12bd669a6f2137dc8b6c060b9d746faf25fda8ceac3f80bf3a265463c`。
- 投研固定队列审计通过。独立副本中分别篡改报告依据和结果通过标记，均得到 `verdict replay mismatch`，恢复后再次通过。原归档未写入。
- 额外核对 Answer 历史 64 步的实际采集投影，包含 196 次工具调用和 169 次模型调用。共同字段值相同。4 个准备步骤没有记录耗时，新投影省略原来为空的 `tool_decisions.wall_ms`。新增调用明细不保留原始参数和账号标识。

### 新旧逐项回放

下表展示被测 Agent 的结果。重评与重试组合按各自口径列出，同一用例可以出现多次。通过、失败和无法判定三列在新旧版本完全一致。两版分数各保留两位，实际比对使用未舍入值。

| 组别 | 用例 | 基线分 | 新版分 | 通过 | 失败 | 无法判定 | 有分检查 / 全部 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Memory 原始口径 | 45 | 46.85 | 46.85 | 0 | 0 | 45 | 104/149 |
| Memory 过程口径 | 45 | 46.85 | 46.85 | 17 | 28 | 0 | 104/104 |
| Memory 自然对话 | 1 | 50.00 | 50.00 | 0 | 1 | 0 | 5/5 |
| Memory 显式准备 | 1 | 93.75 | 93.75 | 1 | 0 | 0 | 9/9 |
| Memory 专项内联 | 1 | 83.33 | 83.33 | 0 | 1 | 0 | 12/12 |
| Memory 专项独立规则 | 1 | 83.33 | 83.33 | 0 | 1 | 0 | 12/12 |
| Memory 路由 | 1 | 100.00 | 100.00 | 1 | 0 | 0 | 2/2 |
| Answer 缓存裁判 | 2 | 96.88 | 96.88 | 1 | 1 | 0 | 4/4 |
| Answer 权重调整 | 2 | 98.75 | 98.75 | 1 | 1 | 0 | 4/4 |
| Answer V1 筛查 | 60 | 98.33 | 98.33 | 0 | 1 | 59 | 60/120 |
| Memory V3 主测 V1 | 45 | 83.15 | 83.15 | 30 | 15 | 0 | 104/104 |
| Memory V3 主测 V2 | 45 | 98.89 | 98.89 | 43 | 2 | 0 | 215/215 |
| Memory V3 合并 V1 | 45 | 83.15 | 83.15 | 30 | 15 | 0 | 104/104 |
| Memory V3 合并 V2 | 45 | 100.00 | 100.00 | 45 | 0 | 0 | 215/215 |
| Investment compare | 10 | 44.00 | 44.00 | 2 | 6 | 2 | 8/10 |
| Investment conflict | 10 | 75.88 | 75.88 | 7 | 3 | 0 | 10/10 |
| Investment facts | 10 | 60.88 | 60.88 | 5 | 5 | 0 | 10/10 |
| Investment finance | 12 | 63.44 | 63.44 | 5 | 7 | 0 | 12/12 |
| Investment follow | 10 | 33.06 | 33.06 | 3 | 6 | 1 | 9/10 |
| Investment industry | 12 | 85.07 | 85.07 | 7 | 4 | 1 | 11/12 |
| Investment logic | 12 | 47.15 | 47.15 | 4 | 6 | 2 | 10/12 |
| Investment risk | 8 | 13.68 | 13.68 | 1 | 6 | 1 | 7/8 |
| Investment time | 8 | 49.50 | 49.50 | 2 | 6 | 0 | 8/8 |
| Investment valuation | 8 | 58.43 | 58.43 | 4 | 3 | 1 | 7/8 |
| Tool Usage Regression 合成 | 8 | 88.54 | 88.54 | 7 | 1 | 0 | 41/41 |
| Tool Usage Eval 合成 | 8 | 97.40 | 97.40 | 8 | 0 | 0 | 32/32 |

共 26 组、455 次案例评估、1,232 个检查，其中 1,119 个有分。分组核对场景和步骤顺序、状态、阈值、分数、权重，以及检查 ID、分组、通过标记、理由、有效配置与总分、通过率、覆盖率。两份汇总文件逐字节一致，SHA-256 为 `5ae7497ee14bbcb2af1268e2dbb67de593e37e810a57203cf792918b311b705f`。

### 回放来源与口径

归档路径相对本机 `.eval_data/`。为避免泄露真实输入和模型输出，原始文件不随 Git 提交。对照基线从 `git archive 37fa99b agent_eval` 单独导出。双方调用相同的 `collect`、`score` 或 `memory_review.replay`，不重新生成裁判判决。

- Memory 的历史兼容口径使用 `REQ-EVAL-009/verified-legacy`，45 个待补回答探针仍按缺失计入。过程口径使用 `REQ-EVAL-012/final-memory` 和 `memory-process.json`。自然对话与显式准备用 `REQ-EVAL-009/live`、`seeded`，专项内联和路由用 `REQ-EVAL-011/final`、`routes`，专项独立规则用 `REQ-EVAL-012/trace` 和 `memory-trace.json`。
- V3 主测用 `REQ-EVAL-013/run4`，合并回放按 `run4 → run5 → run6` 覆盖同 ID。V1 与校准后的 V2 各算一次，不把重试合并结果当作主测首轮。
- Answer 的两例用 `REQ-EVAL-009/verified` 与 `judged/reviews.jsonl`，另用 `alternative.json` 调权。60 题用 `REQ-EVAL-008/round2/regression/frozen.jsonl` 导入 benchmark。没有配套的整套六维判决，60 个参考筛查项有分，60 个裁判项缺失。一例参考筛查未过，其余 59 例无法判定。
- Investment V2 的十组使用 `REQ-EVAL-014/v24/<场景>/run`、`verdicts.json` 和 `investment-v2.json`。整体 100 题，55.29 分，覆盖率 92%，通过 40，失败 52，无法判定 8。固定队列完整性校验再与原始 `full` 和正式判决对照。
- Tool Usage 两份原题库未找到对应的历史运行文件。可用 [test_regression.py](../../agent_eval/test_regression.py) 复现合成调用记录。Regression 特意把 TU02_R2 设成已采集的零次调用，两版都准确判为失败。该结果不能代替历史在线工具质量分数。

## 已知问题与风险

- 本轮验证了真实历史数据、HTTP 回环和驱动接口，没有启动生产服务、重启本机进程、请求外部模型或使用付费搜索。当前在线质量、外部检索稳定性和实时延迟不在这次回放的结论内。
- 旧 Investment 汇总使用 `degraded`，主分支当前的报告使用 `answer_quality`。原审计在读取固定历史汇总时失败。本次只为历史审计恢复旧统计口径，不恢复线上旧状态。
- 扩展评分器应通过 `requires` 声明依赖。未采集的字段无法从旧文件推断。HTTP 接口若需要自定义鉴权、异步轮询或流式读取，应提供对应适配器。

## 下一步建议

WorkBuddy 在上方开发 SHA 独立复核旧归档、必过项和覆盖率，尝试在相同冻结文件上增加有数据和缺数据的两类规则。用自定义 Adapter 检查期望隔离及采集失败后无完成清单。线上稳定性需使用独立测试账号和经批准的调用预算另行测量。未合并 main。

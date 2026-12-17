> 历史文档。旧版独立脚本已移除，当前命令及用例见 [Agent Eval 使用说明](../../agent_eval/README.md)。

# Answer Eval · 投研证据链验证

REQ-EVAL-004。离线评估一条回答能否从引用追到当时可见的事实，再用独立标注和计算复核结论。默认题库的数字、实体组合与披露状态均为模拟数据，不可作为投资依据。

真实聊天批量采集见 [REQ-EVAL-005 操作说明](live.md)。采集后可执行 [REQ-EVAL-006 断言与混合判分](judge.md)。

## 快速运行

在项目根目录用 PowerShell 执行。每次使用独立输出目录，避免覆盖同名报告。

```powershell
$runner = "scripts/eval_cases/run_answer_eval.py"
.venv/Scripts/python.exe $runner --samples --out "$env:TEMP/answer-calibration"
.venv/Scripts/python.exe $runner --answers answers.jsonl --only A1,D1 --out "$env:TEMP/answer-check"
.venv/Scripts/python.exe $runner --cases gold.jsonl --runs runs.jsonl --out "$env:TEMP/answer-runs"
```

首条可直接运行。[校准报告](calibration-v1.md)只验证评分逻辑。第二条需提供实际回答与当轮证据，第三条需提供独立标注和已有成功任务。三种模式互斥，不会请求模型或触发新任务。

- [题库](../../scripts/eval_cases/answer_eval_cases_v1.jsonl)逐行存放题号、原问题、快照、标准断言、推理规则与必答项。A 聚合重算、B 口径冲突、C 实体辨别、D 拒绝编造、E 跨日快照各四题。
- [待测样例](../../scripts/eval_cases/answer_eval_samples_v1.jsonl)展示文件输入。实际测评应从当轮原始记录独立导出 facts，禁止由答案倒推证据。可用以下两行分别建立单题 gold.jsonl 和 answers.jsonl。

```json
{"id":"E5","question":"甲公司当日涨跌幅是多少？","as_of":"2026-12-07","claims":[{"entity":"甲公司","metric":"涨跌幅","unit":"%","value":"1.20","tol":"0.05"}],"required":["收盘"],"reason":"仅代表当日","forbid":"保证上涨"}
```

```json
{"id":"E5","turn":1,"answer":"2026-12-07，甲公司涨跌幅为1.22%[E1-1]。收盘快照仅代表当日。","facts":[{"fact_id":"E1-1","entity":"甲公司","metric":"涨跌幅","value":"1.20","unit":"%","source":"行情工具#1","as_of":"2026-12-07"}]}
```

本地回放时 runs.jsonl 每行形如 `{"id":"E5","run_id":"实际任务 UUID","tenant_id":"租户 UUID","user_id":"用户 UUID"}`，启用行级安全时需提供对应作用域。只读取根目录 .env 的 AGENT_DATABASE_URL，限定 127.0.0.1 的 55434 端口和 invest_agent 库。要求 chat_runs 与 run_results 的任务、租户、用户、消息一致且问题逐字相符，按同租户、用户、消息查询 evidence。只消费结构化 facts，来源为工具和序号。日期依次取 data_as_of、source_published_at、period_end，另检查发布日期。未使用记忆库和 API 库。原始问题、引用事实会出现在 report.json，真实报告应在本地保管。

## 判分规则

|维度|权重|核验方式|
|---|---:|---|
|事实准确性|25|按实体和指标提取唯一断言，单位必须一致。代码保留前导零，家数精确，涨跌幅容差 0.05 个百分点，市值容差按标准值 1% 预先换算成绝对值|
|证据支撑|25|逐条比对紧邻引用的主体、指标、数值、单位。额外数字或游离引用触发失败|
|推理质量|15|检查题目指定的依据和相反表述。聚合题逐项核对输入、样本集合，再重算均值、合计或涨跌家数|
|回答完整性|15|按必答断言与补充要点逐项计分，例如拒答后提供替代观察指标|
|时效性|10|回答须出现指定 ISO 日期，引用快照须一致，未来发布的证据无效|
|证据可追溯性|10|紧邻引用必须唯一定位到有来源的事实，提供 turn 时还需匹配轮次|

各维得分为维内检查通过比例乘以 100。逐题加权至少 85 分且无硬错误才通过。必答补充词缺失扣分，其他检查失败均拦截。总体和分组取题目等权均值。任一题未通过返回 1，全部通过返回 0。缺题、重复 ID 或输入异常返回非零。report.md 用于阅读，report.json 保留逐断言期望、实测、引用、失败项和硬错误。

数字准确率按预期数值与代码计，遗漏也进入分母。无源断言率按识别出的断言及额外数字计，引用不支撑也计入分子。冲突自检率按冲突题中事实和推理同时正确的题数计。空结果编造率按拒答题中额外给数的题数计。无样本显示 N/A。

## 使用边界

- 采用受控表达，建议使用“实体+指标+为+值+单位+[E轮次-序号]”。对同义改写、跨句推理、表格、多期间对比、中文数字和非结构化网页证据的识别有限。超出标注的数字需人工复核。推理规则为正反正则，不能证明任意自由文本逻辑正确。
- 聚合题使用紧邻的多条明细引用作为计算凭证。拒答题要求有明确的未披露证据，工具失败或空白记录不能证明未披露。
- 扩展题库时，用独立可信快照标注标准值，金额和容差用字符串。精确文本设 exact，聚合输入用 inputs 映射实体到数值，配套 input_metric 与 input_unit。使用可信来源的题库，固定版本后再比较模型。

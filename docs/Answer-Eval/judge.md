> 历史文档。旧版独立脚本已移除，当前命令及用例见 [Agent Eval 使用说明](../../agent_eval/README.md)。

# REQ-EVAL-006 · 断言与混合判分

从仓库根目录执行。使用 [005 采集文件](live.md)，先冻结模型判决，再复算规则。以下路径可按实际批次替换。输出目录须为新目录。

```powershell
$python = ".venv/Scripts/python.exe"
$inputFile = ".eval_data/REQ-EVAL-005/verified/frozen.jsonl"
$batch = ".eval_data/judge-" + (Get-Date -Format yyyyMMdd-HHmmss)
& $python -m scripts.eval_cases.judge_answer_eval --frozen $inputFile --judge --out $batch
& $python -m scripts.eval_cases.judge_answer_eval --frozen $inputFile --reviews "$batch/reviews.jsonl" --out "$batch-replay"
```

- 两种模式均支持 `--only Q03,Q04,Q10`。不访问数据库。在线模式将题目、回答、采集日和证据发送给项目配置的模型，可能产生费用，仅用于允许外发的材料。模型判决可能随时间变化，结构校验失败最多重试一次。
- 离线模式用 SHA-256 对照模型输入和提示词，拒绝与新输入混用。摘要不校验判决文件的真实性，应保管好原件。report.json 保留模型判决、命中的原句、引用、计算期望和错误。report.md 按题汇总。全部题通过才返回 0。
- 引文按原文匹配，允许保序省略片段。证券代码和简称可借用全篇唯一来源，推导结果可继承明细引用。表格解析适用有证券简称和带单位列名的 iFinD 数据，按单元格复算同比、基点绝对差、合计和直接值，按回答精度四舍五入。模型负责选取输入与口径，规则校验日期、单位、主体等可识别约束。
- 事实准确性 25 分按语义支持和可核实数值判定，证据支撑 25 分要求断言和引用通过核验，推理质量 15 分、回答完整性 15 分、时效性 10 分由模型给 0、半分或满分。重算错误或日期错误使对应维度为零。可追溯性 10 分按引用定位比例计算。总分至少 85、各维非零且无拦截项才通过。
- 降级、空答、缺证据或缺失有效评审的题计入分母，不计入可评分均分。未通过含评审错误，需结合原文判断。模型可能遗漏断言、选错表列、误读多层表头或单位换算。没有独立金标，也未验证外部来源真实性，不能用均分推算真实事实正确率。

> 历史文档。旧版独立脚本已移除，当前命令及用例见 [Agent Eval 使用说明](../../agent_eval/README.md)。

# REQ-EVAL-007 历史基准 v1

60 题以 2024 年中国统计公报、苹果和微软各自 FY2024 报表为参考。金额差按百万美元，增速差按百分点取绝对值。每行包含原始来源链接、报告期、绝对容差、必答与禁止项。只向模型发送问题及追问所需的首轮问题。

在仓库根目录使用项目虚拟环境。先启动本地完整服务。以下命令采集 4 道追问，去掉 --only 可采集全套，输出目录须为新路径。

```powershell
python -m scripts.eval_cases.collect_answer_eval --live api --cases scripts/eval_cases/answer_benchmark_v1.jsonl --only B57,B58,B59,B60 --out .eval_data/bench
python -m scripts.eval_cases.check_benchmark --frozen .eval_data/bench/frozen.jsonl --out .eval_data/bench/check.jsonl
```

首轮记录在 previous，采集汇总仅统计末轮用量。筛查始终以 60 题为分母，缺题或异常退出码为 1。review_semantics 仅说明文本出现目标数字和指定单位，review_abstention 仅表示出现拒答提示。人工对照 required、forbidden 和原文复核方向、归因、时间及引用，尤其注意同文多值、表头单位与替代说法。006 判分可辅助单轮复核。不要将筛查命中率作为正确率。

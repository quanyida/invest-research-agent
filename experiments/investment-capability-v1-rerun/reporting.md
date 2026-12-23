# investment_capability_v1：离线汇总

在仓库根目录执行（不进行模型调用）：

    python experiments/investment-capability-v1-rerun/summarize.py --live <live> --scores <scores> --out <new-output>

`live/{agent,baseline}` 是成对的完整采集目录，`scores/{agent,baseline}` 是原始冻结裁判结果。只给出 `--out` 则验证并重算历史公开台账。

脚本沿用既有导出、得分复算和配对函数；不改变判据、维度适用性、题分或证据封顶。需同时查看每组独立覆盖率及有分数的共同样本，不能把缺失评分计作 0 分或平局。输出包括：

- `pairs.jsonl`：原格式评分台账，不含最终答案正文或网页全文。
- `summary.json`：历史/本次/共同样本聚合和 48 题明细；完整答案以本地采集文件、case ID、answer 字段定位。
- `report.md`：配对、七维分数、Token/延迟和逐题概览。
- `normalized-cases.jsonl`：完整题库的规范化快照，仅用于原始导出路径的数据形状校验。

输入、输出、推理 Token 从观测读取，无数据时为空。P50/P95 按 nearest-rank；墙钟耗时含各路径的不同开销，不等于模型推理耗时。公开源 URL 经过原导出脱敏，请勿提交原始 observations 或服务日志。

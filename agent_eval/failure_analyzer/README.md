# Failure Analyzer · REQ-AGENT-032

只读使用现有 Case、Observation、Report。不重跑 Agent、Checker、Judge 或旧 Answer Eval，不调用网络和数据库，不执行改进建议。

    python -S -m agent_eval.failure_analyzer --cases cases.jsonl --observations observations.jsonl --report report.json --origin live-frozen --out .eval_data/failure-analysis

输入按原始字节做 SHA-256，写输出前重新核对；身份错配立即失败。输出目录必须不存在。相同输入和配置生成字节一致的输出：

- analysis.json：来源指纹、逐题主次因、置信度、证据定位、聚类和建议、隔离的模型假设。
- case-report.md：原判、近因、假设和定位；定位由 source、JSONL 实际行号及 JSON Pointer 构成，不复制完整回答或请求参数。
- cluster-report.md：按具体机制聚合；两个独立用例以上才标 recurring。重复不能证明生产因果。

--answer-audit 读取旧 Investment V2 复核程序输出的 audit.jsonl，只作宽口径 probable 线索，不重做旧规则、不把宽标签聚成共因。原分失败但无强信号时保留 unknown。通过的故障注入、Worker fencing 控制不算普通故障。

--hypotheses FILE 可导入符合 hypotheses.schema.json 的模型草稿。只接受本用例该步骤已注册的 REF 编号；拒绝不存在和其他用例的引用、升级为 confirmed、覆盖分数。草稿不参与归因、聚类、建议或评分。默认完全离线；定位有效不代表假设正确。

acceptance.jsonl 复用标准 Case 与 EvaluatorRegistry 验收 A01–A10。真实轨迹不提交 Git。

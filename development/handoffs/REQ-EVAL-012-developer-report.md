# 开发交付报告 · 独立 Rubric 与纯过程评测

- REQ-ID 为 REQ-EVAL-012
- 分支为 feature/REQ-EVAL-012
- Commit SHA 为 7b30467f5f1aacdc8559605358e1aa9b79376457

## 实现内容与架构决策

按用户批准的方案，将步骤 expectations 按检查 ID 绑定版本化 Rubric。采集阶段无需标准，评分报告保存完整标准和生效配置。纯过程用例显式声明 process_only，兼容仅回答、组合场景与无评分准备步骤。保留旧内联格式及 legacy 待补回答语义。

## 修改文件

| 范围 | 变更 |
|---|---|
| agent_eval/rubric.py、__init__.py、__main__.py | 新增绑定和校验，修改 CLI、评分及报告 |
| agent_eval/domains.py、rubrics/、cases/memory_trace.jsonl | 新增历史纯过程导入、两份标准和自然记忆场景 |
| agent_eval/test_rubric.py、README.md、requirements | 新增测试、使用说明和需求登记 |

## 数据库变更

无。使用本地已有真实记录离线重放，无新增模型调用。

## 测试情况

- 执行 python -m pytest -q agent_eval 及 REQ-EVAL-011 同一组 12 个相关业务回归模块，276 项通过。
- 重评 REQ-EVAL-009 的 verified、verified-legacy 及 REQ-EVAL-011 的 final，共 48 案逐案结果与旧报告相同。
- 使用 memory-process 重放 45 个记忆场景，17 通过、28 失败。104 项过程检查的分数、通过标志与旧版逐项一致。旧版另有 45 个待补回答。
- 真实跨会话场景迁移为独立标准后仍为 83.33 分，12 项配置与判定一致。为区分两种评估器，隔离步骤的 assembly 改名为 assembly_private。只将 code 权重改为 5 后得分 80，compare 定位到该字段，观测文件 SHA-256 未变。本地结果在 .eval_data/REQ-EVAL-012。

## 已知问题、风险与下一步建议

纯过程结果不代表回答质量。旧版与纯过程版分母不同。跨会话新旧偏好并存、回答降级仍可复现于旧观测。后续可独立拆分评估器调度、计分和聚合。

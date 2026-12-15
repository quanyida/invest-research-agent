# 独立测试计划：REQ-MEM-001 记忆服务 V3 L2 误写与重复修复

- **REQ-ID**：REQ-MEM-001
- **被测分支 / SHA**：feature/REQ-MEM-001 / `765f055bebdf10dd9a486fb1e7ff2a2230a04ae9`
- **Diff 基线**：`23e3791d9c3ed44bf0b1ab85da288057e1980b84`
- **QA 角色**：WorkBuddy（独立测试），不修改业务代码、不改冻结标注/门槛
- **计划状态**：已执行，结果见 `qa/test-reports/REQ-MEM-001-test-report.md`

## 被测版本核对（入口要求）

- `git rev-parse HEAD` = 被测 SHA，QA 分支 `qa/REQ-MEM-001` 基于该 SHA 创建；
- 已跟踪文件 `git diff` 为空（干净）；既有未跟踪测试产物保留不动；
- 需求规格、开发报告、验证记录、QA 入口均读取自 `feature`/`handoff` 两分支原文。

## 变更面（来自 Diff，决定测试取向）

1. `extraction.py`：① 无主体纯复述整轮跳过（F3）；② 继续持有=中性、持有+拒买保留双语义（F2）；③ 比较事实不再写成任一方观点（F1）；④ 有主体观点/比较证据用稳定身份键（F4）。
2. `repository.py`：旧内容键事件按 `source_request` 兼容查询，重放不新增版本（F4/F5）。
3. `tests/test_memory_l2_quality.py`：新增 16 个参数化用例（mock 抽取/重放）。
4. `tests/test_memory_v3_contracts.py`：仅修 mock 夹具补 `id` 字段，不改断言。

## 测试矩阵（对应 QA 入口 8 项重点）

| 编号 | 重点 | 方法 | 层次 |
|---|---|---|---|
| P1 | 比较方向/主体不交换、独立事实不误删 | 开发 mock 回归复跑 + 独立审查断言 | mock |
| P2 | 不买≠看空、持有≠加仓、双语义保留、加仓/更正仍生效 | 开发 mock 回归复跑 | mock |
| P3 | 无主体连续复述不建空记忆；新主体/新理由/助手结论保留 | 开发 mock 回归复跑 | mock |
| P4 | 同 request 改写/别名/重叠片段不重复；旧内容键重放不复活；新请求可追加 | 开发 mock 回归复跑 + repository 去重断言审查 | mock |
| P5 | 真实 DB 租户/用户隔离、来源、事务、版本语义 | **真实 PG 冻结主测 + 专项 T06** | 真实 DB |
| P6 | 冻结 45 案例/72 轮/49 题，L2 精确率≥90%、召回≥80%，更正全生效 | **真实模型/DB 全新跑冻结主测** | 真实 E2E |
| P7 | 默认 1800s 静默/300s 扫描、专项 T01–T09、S01 全新 15 轮 | **真实专项脚本 + S01 端到端** | 真实 E2E |
| P8 | 全量 `pytest tests -q` | 本地完整环境独立跑 | 单元/集成 |

## 执行前置

- 8765 memory-service 进程启动于 12:57，早于被测代码检出（17:35）；**必须重启以加载被测 SHA**，否则测的是旧代码（此为上一轮 P1 踩过的坑）。
- 冻结脚本复制到 QA 独立运行目录，`BATCH` 改为 `qa-req-mem-001-<date>`，`tenant=uuid5(BATCH)`，与历史冻结证据隔离。
- 外部 LLM（`qwen3.6-flash`）与 Embedding（`Qwen3-Embedding-8B`）端点已测可达；DB 127.0.0.1:55433、API DB 55432 已测可达。

## 结论口径

- 仅 PASS / FAIL / BLOCKED；FAIL 附唯一 BUG-ID（格式 `BUG-MEM-XXX`）、被测 SHA、复现步骤、日志；
- 不引用开发自测或历史分数代替本 SHA 的独立结果；`label-proposal.json` 未经审定不作为门槛依据；
- 未通过独立验收前不合并 main。

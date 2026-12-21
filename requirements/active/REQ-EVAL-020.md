# REQ-EVAL-020 · 统一投研评估体系

v1 · DEV_DONE · P1

## 背景和范围

依据用户提供的《投研Agent的Eval体系优化》，在 REQ-EVAL-019 的通用框架上明确业务边界。只涉及 agent_eval，遵循 [服务架构](../../docs/architecture.md) 和 [契约](../../docs/service-contracts.md)。不变更生产运行时、提示词、工具、数据库、历史题库、评分标准或 Core 接口。

## 功能与验收

- F1 投研 CLI 提供 Memory Eval 和 Answer Eval，按 memory_eval/、answer_eval/ 输出。保留 collect、score、run、compare、report 及旧路径兼容，其他 DomainPack 独立运行。
- F2 Answer 共用采集、Observation、注册表、Rubric、Assessment 和报告。通用回答、证据、工具过程和投研判决可组合并对同一观测调权重评。验证黑盒 N/A、白盒缺数据和真实零调用的区别。任务完成不绑定工具名。
- F3 保留 Memory 主测、T01–T09 专项、四层记忆和 V3 写入、召回、归属、隔离及生命周期检查，保留独立采集。
- F4 用修改前冻结数据逐项比较历史评分与覆盖率，解释差异。运行 agent_eval 全量测试和独立电商示例。交接报告列明模块归属、执行流程、文件、风险及结果。

## 风险与历史

防止跨体系误选、重复计分和丢失历史判决。在线模型有费用及非确定性，回放使用原有缓存。v1 首次登记。

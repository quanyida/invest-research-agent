# REQ-EVAL-019 · 通用 Agent 评估框架与领域扩展

- 状态 DEV_DONE · P0 · v1
- [原始规格](../../agent_eval/agent_eval优化.md) 第四至十二节为功能范围，第十三节为非目标。

## 背景与现状分析

基线 `37fa99bfc106474aa1cce107b13fbe462204abaa`。重构前 `python -m pytest agent_eval` 通过 149 项。

1. `__init__.py` 的 assess 依次合并配置、查找观测、调用规则并按检查、步骤、场景加权。汇总没有投研字段，但隐含百分制、双参数评分函数和 score=None，无法区分缺失、无关与异常。
2. `__main__.py` 同时处理投研和旧记忆格式、采集驱动、判决生成、评分及报告，在线分支固定走 live.chat。采集和冻结回放各自补追问上下文、匹配输入及投影。
3. `collectors.py` 的 Collector 是行投影及可选钩子。工具未观测时用空列表和零补齐，可能被判误用。`live.py`、`api.py`、`capture.py`、`trace.py` 依赖现有服务、数据库和 AgentScope，属于项目适配层。
4. `domains.py` 同时转换两类数据和注册规则。Memory V3 独立采集，memory_review 已调用 assess。Investment V2 生成缓存后走通用 score，V1 六维裁判、V2 硬门槛和固定队列审计各有专属语义，应保留。旧审计逐项比较归档结果，新增报告字段需提供兼容视图。

## 需求目标与范围

- F1 统一 JSON 兼容的 Case、Observation 和 EvaluationResult，保留内联检查、独立 Rubric、旧字段和插件。
- F2 运行时只收执行输入。统一在线、HTTP、轨迹与离线采集，显式区分黑盒、自动判断和必需的白盒观测。
- F3 注册规则、程序及裁判评分器，按 Rubric 组合。评分、缺失、不适用、执行错误分别记录。缺少新指标所需观测时指出重采范围。
- F4 保留 run、collect、score、compare、report，支持冻结采集反复评分。隔离投研和专用记忆逻辑，新增独立电商用例验证可复用性。

## 约束与依赖

沿用 REQ-EVAL-009 至 015 的离线可移植包、输入隔离、脱敏、指纹与覆盖率规则。以 [架构](../../docs/architecture.md) 和 [服务契约](../../docs/service-contracts.md) 为准，不改线上 Runtime、Prompt、Skills、Tool、服务或数据库。保持业务阈值、必过项、未知分母、旧模型判决缓存及已归档结果。无新增 Runtime 依赖。

## 验收与测试

A1–A17 对应原始规格第十四节同号场景。按模块测试后运行 `python -m pytest agent_eval tests`。用相同归档、判决与可复现的工具样例在基线和新代码逐项核对分数、覆盖率和通过判定。验证电商示例可独立运行、换 Rubric 不重采、原快照不变。交付第十五节要求的架构、映射、接口说明和回归记录。

## 风险

缺失和已采集的空集合必须相互区分。未声明时沿用旧模式，显式白盒缺失单列为采集错误。投研固定归档需保持完整校验。仅将测试统计与合成示例提交到 Git，真实观测及判决保留在本地。

## 变更历史

v1 · 2026-12-21 · 根据用户提供的框架优化文档登记。

2026-12-21 · 开发与自测完成。见[框架接入指南](../../agent_eval/FRAMEWORK.md)与[开发交付报告](../../development/handoffs/REQ-EVAL-019-developer-report.md)。

# 开发任务：将 agent_eval 演进为通用 Agent Evaluation Framework

## 一、项目背景

当前项目是 C 端投研 Agent，仓库中的 `agent_eval/` 已经具备比较完整的评估能力，包括：

- Test Case：测试用例定义。
- Collector：真实执行数据采集。
- Observation：统一执行结果。
- Evaluator：单案例评分。
- Rubric：评分标准、权重和阈值。
- Assessment：多项评分汇总。
- Report：评估报告及版本对比。

目前已经包含 Memory Eval、Tool Usage Eval、Answer Eval、Investment Eval 等评估能力。

随着评估能力不断增加，`agent_eval/` 已经逐渐演化成一套通用评估引擎，而不再只是投研 Agent 的测试代码。

本次任务的目标是进一步明确通用框架与领域专属评估逻辑的边界，使未来其他 Agent 项目可以复用这套评估基础设施。

## 二、核心设计目标

将 agent_eval 明确定位为：

通用 Agent Evaluation Framework。

投研 Agent 是当前框架的第一个 Domain Pack。

未来接入电商 Agent、法律 Agent、客服 Agent 或其他垂直领域 Agent 时，应该能够复用现有的 Core，而不需要重新开发一套 Eval 框架。

遵循以下设计原则：

1. Core 不依赖具体业务领域。
2. Core 不依赖具体 Agent Runtime。
3. Domain Evaluator 通过统一接口接入 Core。
4. Collector 与被测试 Agent 的实际执行方式解耦。
5. 黑盒评估和白盒轨迹评估均应支持。
6. 评估规则通过 Rubric 配置，不在通用引擎中硬编码业务判断。
7. 保留当前投研项目已有的测试能力和评估结果。
8. 优先复用现有实现，不为追求架构整洁而大规模重写。

## 三、开发前要求

首先拉取最新 main，完整阅读 agent_eval/ 下的代码。

重点检查：

- __init__.py
- __main__.py
- live.py
- api.py
- collectors.py
- capture.py
- trace.py
- rubric.py
- domains.py
- judge.py
- reference.py
- tool_usage.py
- memory.py
- memory_v3.py
- investment.py
- investment_report.py
- 现有 cases/、rubrics/ 和 test 文件。

需要梳理当前真实调用关系、数据结构、公共接口和领域耦合点。

特别检查：

1. 通用 Assessment 是否直接依赖投研业务字段。
2. Collector 是否与当前项目的 API、PostgreSQL、Memory Service 强耦合。
3. Evaluator 是否存在不统一的输入输出格式。
4. domains.py 是否承担了过多领域转换职责。
5. Memory V3、Investment Eval 是否存在独立于通用引擎的重复执行和评分逻辑。
6. 当前 CLI 是否依赖固定的投研项目运行环境。
7. 是否存在同一个功能被多个模块重复实现的情况。

先形成现状分析，再进行最小必要的代码重构。

不要仅根据本提示词中的文件清单推断实际架构，以当前 main 的真实源码为准。

## 四、目标架构

建议逐步形成三层结构。

第一层：Core（通用评估引擎）

负责：

- Test Case 数据模型。
- Observation 数据模型。
- Collector 接口。
- Evaluator 接口。
- Rubric 解析和验证。
- Assessment 评分与汇总。
- Report 生成。
- 运行结果和版本对比。
- 通用 CLI。

Core 不应该知道什么是股票、财报、投资观点或记忆四层结构。

第二层：Extensions（扩展能力）

负责：

- 不同 Agent Runtime 的执行适配。
- 不同数据源的采集适配。
- 专业 Evaluator 注册。
- 数据格式转换。
- 自定义评分器。
- 黑盒与白盒采集能力。

例如：

AgentScope Adapter、LangGraph Adapter、HTTP Agent Adapter。

不要求本次全部实现，只需要设计清晰、可扩展的接口。

第三层：Domain Packs（领域评估包）

负责各个领域的：

- 测试用例。
- 专业 Rubric。
- 领域 Evaluator。
- 领域专属 Collector。
- 领域专属报告配置。

当前 Investment Domain Pack 继续承载投研领域评估。

Memory Eval 中与当前 Memory Service、四层记忆架构和数据库结构紧密相关的部分，允许保留为当前项目的专属 Extension，不要为了追求通用性强行抽象。

## 五、任务一：统一核心数据模型

检查并统一以下核心对象。

1. TestCase

至少需要表达：

- case_id
- name
- version
- description
- input/request
- environment
- expected_outcome
- stopping_criteria
- rubric_ref
- tags
- metadata

支持单轮和多轮测试。

支持黑盒和白盒评估。

保留现有 JSONL 用例的兼容能力，避免无必要地修改所有现有测试数据。

2. Observation

统一描述 Agent 实际执行结果。

建议覆盖：

- request
- final_answer
- execution_status
- execution_trace
- tool_calls
- evidences
- citations
- memory_observations
- llm_calls
- token_usage
- latency
- error
- metadata

其中不同类型的 Agent 不一定提供所有字段。

必须允许部分字段缺失，不能要求黑盒 Agent 提供内部执行轨迹。

3. EvaluationResult

统一 Evaluator 输出。

至少包括：

- evaluator_id
- score
- max_score
- passed
- reason
- evidence
- details
- status

支持以下情况：

- 正常评分。
- 不适用。
- 数据不足，无法评估。
- 评估器执行失败。

必须区分 0 分、N/A 和评估失败，不能混为一谈。

具体字段应结合现有实现调整，不要盲目增加重复字段。

## 六、任务二：统一 Collector 接口

Collector 负责获取实际执行数据，不负责业务评分。

抽象统一 Collector 接口，至少支持：

1. Live Collector：驱动 Agent 执行测试用例。
2. API Collector：通过 HTTP API 获取执行结果。
3. Trace Collector：读取 Agent 内部执行轨迹。
4. Offline Collector：读取已有 JSONL、JSON 等离线数据。

需要注意：

- 不同 Agent Runtime 可以实现自己的 Adapter。
- 黑盒模式只需要获取输入和最终输出。
- 白盒模式可以进一步获取工具调用、上下文、Evidence 和中间状态。
- Collector 不应该直接调用领域 Evaluator。
- Collector 输出统一 Observation。

当前的 live.py、api.py、collectors.py、capture.py、trace.py 应尽量复用。

不要因为抽象接口而复制出两套执行代码。

## 七、任务三：统一 Evaluator 与 Rubric

将 Evaluator 抽象为可注册、可组合的独立评分组件。

Evaluator 只负责一个明确的评估维度。

例如：

通用 Evaluator：

- Answer Relevance。
- Answer Completeness。
- Tool Selection。
- Tool Execution。
- Evidence Coverage。
- Citation Validity。
- Task Completion。
- Latency。
- Token Cost。

领域 Evaluator：

- Investment Fact Accuracy。
- Financial Data Consistency。
- Financial Period Accuracy。
- Investment Reasoning。
- Memory Ownership。
- Memory Recall Accuracy。

要求：

1. Evaluator 接收标准化的 Case、Observation 和 Rubric 配置。
2. Evaluator 返回统一 EvaluationResult。
3. 允许规则评分、程序评分和 LLM Judge。
4. 同一个 Evaluator 可以被不同 Domain Pack 复用。
5. Rubric 负责配置指标、权重、阈值和必过项。
6. 不在 Core 中硬编码投研专属的指标和判断规则。
7. 不在 Evaluator 内部重复实现评分汇总。

重点检查当前 tool_usage.py、investment.py、reference.py、judge.py 的接口，优先统一现有实现。

## 八、任务四：Domain Pack 机制

将当前投研专属评估逻辑明确归入 Investment Domain Pack。

建议将目录结构逐步整理为：

agent_eval/
    core/
        models.py
        case.py
        observation.py
        result.py
        evaluator.py
        collector.py
        rubric.py
        assessment.py
        report.py

    adapters/
        agentscope/
        http/
        offline/

    domains/
        investment/
            cases/
            rubrics/
            evaluators/
            collectors/
            reports/

        memory/
            cases/
            rubrics/
            evaluators/
            collectors/

    extensions/
        evaluators/
        collectors/

    cli/
        __main__.py

    tests/

上述结构是目标参考，不要求机械搬迁所有文件。

如果当前结构已有合理边界，可以保留原路径，通过接口和模块职责逐步实现分层。

尤其要注意：

Memory Eval 不完全等同于 Investment Eval 中的一个普通领域模块。

Memory V3 涉及当前项目的专属数据库、异步任务和四层记忆实现，允许保留专用采集适配器，但评分引擎应尽可能复用 Core。

## 九、任务五：支持不同 Agent Runtime

框架未来不应要求被测 Agent 必须使用 AgentScope。

至少在接口设计上支持：

- AgentScope。
- LangGraph。
- HTTP API Agent。
- 离线 Observation。

本次优先保留当前 AgentScope 实现。

其他 Runtime 可以暂时只提供 Adapter 接口或最小示例，不要为了证明通用性而引入完整的新框架依赖。

需要确保 Agent Runtime 的执行细节不会泄漏到 Core。

## 十、任务六：区分黑盒评估和白盒评估

明确两种评估模式。

黑盒评估：

输入用户问题，获取最终回答。

主要评估：

- Answer Relevance。
- Answer Completeness。
- Factual Accuracy。
- Task Completion。

白盒评估：

除最终回答外，还能获取 Agent 执行轨迹。

进一步评估：

- Tool Selection。
- Tool Usage。
- Evidence Quality。
- Memory Retrieval。
- Failure Recovery。
- Context Efficiency。
- Execution Cost。

评估器应根据可用 Observation 自动判断是否具备评分条件。

缺少白盒数据时，不应该直接判定失败，而应该返回 N/A 或不适用。

但如果测试用例明确要求白盒数据，而 Collector 未能采集，则应将其作为采集失败或测试失败处理。

## 十一、任务七：CLI 和执行流程

保留当前 CLI 的使用方式和主要命令。

至少支持：

- run：采集并评分。
- collect：只采集。
- score：对已有 Observation 重新评分。
- compare：对比不同版本结果。

统一流程：

Test Cases
    ↓
Collector / Runtime Adapter
    ↓
Observation
    ↓
Evaluator Registry
    ↓
Rubric
    ↓
Assessment
    ↓
Report

必须保持一个重要能力：

采集一次，可以使用不同 Rubric 反复评分。

修改评分权重、阈值或新增不依赖新数据的 Evaluator 时，不应该重新运行 Agent。

如果新 Evaluator 依赖此前未采集的轨迹字段，应明确提示需要重新采集，而不是静默给出错误评分。

## 十二、任务八：兼容现有评估体系

这是本次任务的最高优先级约束。

必须保证现有评估能力不退化：

1. Memory Eval 主测和专项测试。
2. Memory V3 写入与召回评估。
3. Answer Eval。
4. Investment Eval。
5. Tool Usage Eval。
6. Tool Usage Regression。
7. 现有报告及版本对比。

所有现有 Case、Rubric 和评估结果的语义应保持一致。

如需调整数据格式，必须提供兼容转换或迁移方案。

不能为了统一数据结构而改变已有评分标准。

不能删除尚未确认不再使用的测试集。

不能让重构后的结果与重构前出现无法解释的分数变化。

## 十三、本次明确不做的事情

1. 不重构投研 Agent Runtime。
2. 不修改生产 Agent 的 System Prompt、Skills 和 Tool。
3. 不新增独立 Eval 微服务。
4. 不新增复杂插件市场。
5. 不引入新的数据库，除非现有实现确实无法满足需求。
6. 不为了架构整洁大规模搬迁文件。
7. 不强制所有领域使用同一套业务评分规则。
8. 不把 Memory V3 的数据库采集逻辑硬塞进通用 Core。
9. 不引入 LangGraph 等新运行时作为实际依赖。
10. 不重写现有 Evaluator。

## 十四、测试和验收

至少完成以下测试：

1. Core 单元测试。
2. Case 序列化和反序列化测试。
3. Observation 兼容测试。
4. Evaluator 注册和调用测试。
5. Rubric 解析、权重和阈值测试。
6. N/A、0分、评估失败的区分测试。
7. 黑盒评估测试。
8. 白盒评估测试。
9. Offline Collector 测试。
10. AgentScope Adapter 回归测试。
11. Memory Eval 回归测试。
12. Tool Usage Eval 回归测试。
13. Answer Eval 回归测试。
14. Investment Eval 回归测试。
15. CLI 完整链路测试。
16. 采集一次、多次评分测试。
17. compare 版本对比测试。

增加一个最小的非投研领域示例，证明通用 Core 可以被其他领域复用。

例如一个简单的电商商品描述 Agent：

输入商品资料，生成商品描述，使用通用 Case、Observation、Collector、Evaluator、Rubric 和 Assessment 完成评估。

这个示例不需要真实接入电商业务，也不需要增加生产 Agent。

重点是证明新增领域不需要修改 Core。

## 十五、最终交付要求

完成实际代码开发，并输出：

1. 当前 agent_eval 架构及主要耦合问题。
2. 重构后的架构图。
3. Core、Extensions、Domain Packs 的职责边界。
4. 新旧模块映射关系。
5. 新增、修改、迁移的文件清单。
6. 核心接口及数据结构说明。
7. 一个非投研领域复用示例。
8. 所有原有 Eval 的回归结果。
9. 新增测试的执行结果。
10. 尚未实现的扩展能力和后续建议。

特别说明：

本次任务不是开发一套全新的 Eval 框架，而是将现有 agent_eval 中已经成熟的通用能力识别出来、抽象出来，并与投研领域专属逻辑解耦。

采用渐进式重构，优先复用已有代码。

最终验收标准不是目录看起来有多整齐，而是未来接入第二个 Agent 时，只需要新增对应的 Domain Pack 和必要的 Adapter，就能复用现有评估引擎，而不需要修改 Core。
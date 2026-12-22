# 开发交付报告 · agent_eval 包结构与领域边界

- **REQ-ID**　[REQ-EVAL-022](../../requirements/active/REQ-EVAL-022.md)
- **开发分支**　`feature/REQ-EVAL-022`
- **实现 Commit SHA**　`d2aec0f8bc35d738ac85ace233d1c66924e63953`
- **基线**　`9c0333776aebcc0d1b72d8f20f31ca90c408e420`

## 实现内容

统一入口继续使用 `python -m agent_eval`。可用 `collect --eval answer`、`run --eval memory` 或 `score --eval answer` 选择领域。三个子命令都支持两种选择。省略参数保留原行为，report 和 compare 继续读取已有输出。具体参数见 [运行示例](../../agent_eval/README.md)。

## 修改文件

实现提交新增 27 个文件，移动 62 个，修改 9 个，无独立删除。报告单独提交。下表以 agent_eval 为根，逐文件清单和目录树见附录。

| 原位置 | 新位置 | 职责 |
|---|---|---|
| core/ | core/ | models 数据结构与规范化、collection 采集协议、evaluator 规则与注册、assessment 校验计分、report 报告对比 |
| rubric.py、extensions.py | core/ | 规则绑定和 DomainPack 接口 |
| domains.py | domains.py、answer/domain.py、memory/domain.py | 顶层选择与兼容注册，回答规则和报告分组，旧记忆案例转换 |
| collectors.py | collectors.py、answer/collectors.py、memory/collectors.py | 共用插件选择与冲突检查，回答、证据和工具投影，记忆投影与跟踪钩子 |
| adapters.py、api.py、live.py | adapters/ | 运行时适配、HTTP、数据库与真实会话 |
| judge.py、reference.py、tool_usage.py | answer/ | 裁判、参考基准、工具决策 |
| investment*.py、capability*.py | answer/ | 投研 V2 与能力实验、复核、审计、报告 |
| memory.py、memory_review.py、memory_v3.py | memory/evaluation.py、review.py、v3.py | 匹配、写入、召回、校准、生命周期和采集 |
| capture.py、trace.py | memory/ | 请求监控、写入证据、记忆链路插桩 |
| cases/、rubrics/、根目录三个 JSONL | answer/ 或 memory/ 下同名目录 | 按领域归档，原根目录 JSONL 归入 memory/cases |
| test_*.py | answer/tests、memory/tests、tests | 领域测试就近放置，共用与跨领域测试在 tests |
| __init__.py、__main__.py、alternative.json、examples/shop/ | 原位 | 公开接口、CLI、跨领域参数和通用示例 |

## 数据库变更

无迁移或回滚需求。未操作业务库、历史运行目录、裁判缓存或冻结记录。

## 架构决策

Core 只依赖标准库和自身。Answer 与 Memory 分别依赖 Core，互不导入。专项脚本复用统一入口的文件与运行函数。Memory 的 capture 复用 adapters.api。顶层 domains 和 collectors 装配两域，保留旧混合模式。通用 CLI 位于顶层，避免 Core 反向导入领域实现。

原模块路径通过 _compat 回退到同一实现，旧 memory 和 adapters 路径由同名包导出。随包资源按已有文件优先的规则解析。示例和原有命令详见 [框架说明](../../agent_eval/FRAMEWORK.md)。

## 测试情况

- 项目 Python 3.12.12 下 73 个模块（含测试和兼容入口）导入成功。检查包内导入图未发现循环、Core 到业务实现的依赖或两域直接互引。禁用第三方包后单独加载 core、answer.domain、memory.domain 和 shop，未引入另一业务域。
- 统一入口和五个子命令的帮助通过，collect、run、score 均保留两种 --eval 选项。另检查 7 对新旧专项命令和 shop 共 15 个帮助入口。trace 和 investment_report 不提供 argparse 帮助，仅确认新旧模块可解析与导入。
- 两域和混合注册表均能装配。27 份资源的 Git 内容一致，旧路径全部指向对应文件。迁移测试的 assert 语法树一致。README、FRAMEWORK 本地链接及 git diff --check 通过。

## 已知问题

轻量验收没有覆盖完整运行结果。未运行 Benchmark、Memory 主测或专项、完整 pytest、服务或外部模型。

## 风险

自行用 open 或 Path 直接打开旧资源位置的外部脚本需要按表更新。旧路径回退适用于统一入口的 read 和 Rubric 加载。目录树按实现提交列出，排除工作区未提交改动和缓存。

## 下一步建议

审阅时优先核对领域装配、旧路径兼容及服务路径层级。无待处理的轻量验收失败项。

## 附录一 · 目录树

```text
agent_eval/
    _compat/
        api.py
        capability.py
        capability_report.py
        capability_review.py
        capture.py
        extensions.py
        investment.py
        investment_audit.py
        investment_report.py
        judge.py
        live.py
        memory_review.py
        memory_v3.py
        reference.py
        rubric.py
        tool_usage.py
        trace.py
    adapters/
        __init__.py
        api.py
        live.py
    answer/
        cases/
            investment_research_v2/
                compare.jsonl
                conflict.jsonl
                facts.jsonl
                finance.jsonl
                follow.jsonl
                industry.jsonl
                logic.jsonl
                risk.jsonl
                time.jsonl
                valuation.jsonl
            answer_benchmark_v1.jsonl
            investment_capability_v1.jsonl
            investment_v2_audit.tsv
            tool_usage_regression_v1.jsonl
            tool_usage_v1.jsonl
        rubrics/
            investment-v2.json
            investment_capability_v1.json
            tool-usage-v1.json
        tests/
            __init__.py
            test_capability.py
            test_investment.py
            test_investment_audit.py
            test_judge.py
            test_reference.py
            test_tool_usage.py
        __init__.py
        capability.py
        capability_report.py
        capability_review.py
        collectors.py
        domain.py
        investment.py
        investment_audit.py
        investment_report.py
        judge.py
        reference.py
        tool_usage.py
    core/
        __init__.py
        assessment.py
        collection.py
        evaluator.py
        extensions.py
        models.py
        report.py
        rubric.py
    examples/
        shop/
            __init__.py
            __main__.py
            basic.json
            cases.jsonl
            strict.json
    memory/
        cases/
            memory.jsonl
            memory_calibration.json
            memory_eval_cases_v1.jsonl
            memory_trace.jsonl
            seeded.jsonl
            trace.jsonl
        rubrics/
            memory-process-v2.json
            memory-process.json
            memory-trace.json
        tests/
            __init__.py
            test_memory_review.py
        __init__.py
        capture.py
        collectors.py
        domain.py
        evaluation.py
        review.py
        trace.py
        v3.py
    tests/
        __init__.py
        test_adapters.py
        test_agent_eval.py
        test_api.py
        test_business.py
        test_collectors.py
        test_framework.py
        test_regression.py
        test_rubric.py
        test_shop.py
    FRAMEWORK.md
    README.md
    __init__.py
    __main__.py
    agent_eval优化.md
    alternative.json
    collectors.py
    domains.py
```

## 附录二 · 实现提交清单

| 变更 | 原路径 | 当前路径 |
|---|---|---|
| 修改 | `agent_eval/FRAMEWORK.md` | `agent_eval/FRAMEWORK.md` |
| 修改 | `agent_eval/README.md` | `agent_eval/README.md` |
| 修改 | `agent_eval/__init__.py` | `agent_eval/__init__.py` |
| 修改 | `agent_eval/__main__.py` | `agent_eval/__main__.py` |
| 新增 | — | `agent_eval/_compat/api.py` |
| 新增 | — | `agent_eval/_compat/capability.py` |
| 新增 | — | `agent_eval/_compat/capability_report.py` |
| 新增 | — | `agent_eval/_compat/capability_review.py` |
| 新增 | — | `agent_eval/_compat/capture.py` |
| 新增 | — | `agent_eval/_compat/extensions.py` |
| 新增 | — | `agent_eval/_compat/investment.py` |
| 新增 | — | `agent_eval/_compat/investment_audit.py` |
| 新增 | — | `agent_eval/_compat/investment_report.py` |
| 新增 | — | `agent_eval/_compat/judge.py` |
| 新增 | — | `agent_eval/_compat/live.py` |
| 新增 | — | `agent_eval/_compat/memory_review.py` |
| 新增 | — | `agent_eval/_compat/memory_v3.py` |
| 新增 | — | `agent_eval/_compat/reference.py` |
| 新增 | — | `agent_eval/_compat/rubric.py` |
| 新增 | — | `agent_eval/_compat/tool_usage.py` |
| 新增 | — | `agent_eval/_compat/trace.py` |
| 移动 | `agent_eval/adapters.py` | `agent_eval/adapters/__init__.py` |
| 移动 | `agent_eval/api.py` | `agent_eval/adapters/api.py` |
| 移动 | `agent_eval/live.py` | `agent_eval/adapters/live.py` |
| 新增 | — | `agent_eval/answer/__init__.py` |
| 移动 | `agent_eval/capability.py` | `agent_eval/answer/capability.py` |
| 移动 | `agent_eval/capability_report.py` | `agent_eval/answer/capability_report.py` |
| 移动 | `agent_eval/capability_review.py` | `agent_eval/answer/capability_review.py` |
| 移动 | `agent_eval/cases/answer_benchmark_v1.jsonl` | `agent_eval/answer/cases/answer_benchmark_v1.jsonl` |
| 移动 | `agent_eval/cases/investment_capability_v1.jsonl` | `agent_eval/answer/cases/investment_capability_v1.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/compare.jsonl` | `agent_eval/answer/cases/investment_research_v2/compare.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/conflict.jsonl` | `agent_eval/answer/cases/investment_research_v2/conflict.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/facts.jsonl` | `agent_eval/answer/cases/investment_research_v2/facts.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/finance.jsonl` | `agent_eval/answer/cases/investment_research_v2/finance.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/follow.jsonl` | `agent_eval/answer/cases/investment_research_v2/follow.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/industry.jsonl` | `agent_eval/answer/cases/investment_research_v2/industry.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/logic.jsonl` | `agent_eval/answer/cases/investment_research_v2/logic.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/risk.jsonl` | `agent_eval/answer/cases/investment_research_v2/risk.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/time.jsonl` | `agent_eval/answer/cases/investment_research_v2/time.jsonl` |
| 移动 | `agent_eval/cases/investment_research_v2/valuation.jsonl` | `agent_eval/answer/cases/investment_research_v2/valuation.jsonl` |
| 移动 | `agent_eval/cases/investment_v2_audit.tsv` | `agent_eval/answer/cases/investment_v2_audit.tsv` |
| 移动 | `agent_eval/cases/tool_usage_regression_v1.jsonl` | `agent_eval/answer/cases/tool_usage_regression_v1.jsonl` |
| 移动 | `agent_eval/cases/tool_usage_v1.jsonl` | `agent_eval/answer/cases/tool_usage_v1.jsonl` |
| 新增 | — | `agent_eval/answer/collectors.py` |
| 新增 | — | `agent_eval/answer/domain.py` |
| 移动 | `agent_eval/investment.py` | `agent_eval/answer/investment.py` |
| 移动 | `agent_eval/investment_audit.py` | `agent_eval/answer/investment_audit.py` |
| 移动 | `agent_eval/investment_report.py` | `agent_eval/answer/investment_report.py` |
| 移动 | `agent_eval/judge.py` | `agent_eval/answer/judge.py` |
| 移动 | `agent_eval/reference.py` | `agent_eval/answer/reference.py` |
| 移动 | `agent_eval/rubrics/investment-v2.json` | `agent_eval/answer/rubrics/investment-v2.json` |
| 移动 | `agent_eval/rubrics/investment_capability_v1.json` | `agent_eval/answer/rubrics/investment_capability_v1.json` |
| 移动 | `agent_eval/rubrics/tool-usage-v1.json` | `agent_eval/answer/rubrics/tool-usage-v1.json` |
| 新增 | — | `agent_eval/answer/tests/__init__.py` |
| 移动 | `agent_eval/test_capability.py` | `agent_eval/answer/tests/test_capability.py` |
| 移动 | `agent_eval/test_investment.py` | `agent_eval/answer/tests/test_investment.py` |
| 移动 | `agent_eval/test_investment_audit.py` | `agent_eval/answer/tests/test_investment_audit.py` |
| 移动 | `agent_eval/test_judge.py` | `agent_eval/answer/tests/test_judge.py` |
| 移动 | `agent_eval/test_reference.py` | `agent_eval/answer/tests/test_reference.py` |
| 移动 | `agent_eval/test_tool_usage.py` | `agent_eval/answer/tests/test_tool_usage.py` |
| 移动 | `agent_eval/tool_usage.py` | `agent_eval/answer/tool_usage.py` |
| 修改 | `agent_eval/collectors.py` | `agent_eval/collectors.py` |
| 修改 | `agent_eval/core/assessment.py` | `agent_eval/core/assessment.py` |
| 移动 | `agent_eval/extensions.py` | `agent_eval/core/extensions.py` |
| 移动 | `agent_eval/rubric.py` | `agent_eval/core/rubric.py` |
| 修改 | `agent_eval/domains.py` | `agent_eval/domains.py` |
| 修改 | `agent_eval/examples/shop/__init__.py` | `agent_eval/examples/shop/__init__.py` |
| 新增 | — | `agent_eval/memory/__init__.py` |
| 移动 | `agent_eval/capture.py` | `agent_eval/memory/capture.py` |
| 移动 | `agent_eval/memory.jsonl` | `agent_eval/memory/cases/memory.jsonl` |
| 移动 | `agent_eval/cases/memory_calibration.json` | `agent_eval/memory/cases/memory_calibration.json` |
| 移动 | `agent_eval/cases/memory_eval_cases_v1.jsonl` | `agent_eval/memory/cases/memory_eval_cases_v1.jsonl` |
| 移动 | `agent_eval/cases/memory_trace.jsonl` | `agent_eval/memory/cases/memory_trace.jsonl` |
| 移动 | `agent_eval/seeded.jsonl` | `agent_eval/memory/cases/seeded.jsonl` |
| 移动 | `agent_eval/trace.jsonl` | `agent_eval/memory/cases/trace.jsonl` |
| 新增 | — | `agent_eval/memory/collectors.py` |
| 新增 | — | `agent_eval/memory/domain.py` |
| 移动 | `agent_eval/memory.py` | `agent_eval/memory/evaluation.py` |
| 移动 | `agent_eval/memory_review.py` | `agent_eval/memory/review.py` |
| 移动 | `agent_eval/rubrics/memory-process-v2.json` | `agent_eval/memory/rubrics/memory-process-v2.json` |
| 移动 | `agent_eval/rubrics/memory-process.json` | `agent_eval/memory/rubrics/memory-process.json` |
| 移动 | `agent_eval/rubrics/memory-trace.json` | `agent_eval/memory/rubrics/memory-trace.json` |
| 新增 | — | `agent_eval/memory/tests/__init__.py` |
| 移动 | `agent_eval/test_memory_review.py` | `agent_eval/memory/tests/test_memory_review.py` |
| 移动 | `agent_eval/trace.py` | `agent_eval/memory/trace.py` |
| 移动 | `agent_eval/memory_v3.py` | `agent_eval/memory/v3.py` |
| 新增 | — | `agent_eval/tests/__init__.py` |
| 移动 | `agent_eval/test_adapters.py` | `agent_eval/tests/test_adapters.py` |
| 移动 | `agent_eval/test_agent_eval.py` | `agent_eval/tests/test_agent_eval.py` |
| 移动 | `agent_eval/test_api.py` | `agent_eval/tests/test_api.py` |
| 移动 | `agent_eval/test_business.py` | `agent_eval/tests/test_business.py` |
| 移动 | `agent_eval/test_collectors.py` | `agent_eval/tests/test_collectors.py` |
| 移动 | `agent_eval/test_framework.py` | `agent_eval/tests/test_framework.py` |
| 移动 | `agent_eval/test_regression.py` | `agent_eval/tests/test_regression.py` |
| 移动 | `agent_eval/test_rubric.py` | `agent_eval/tests/test_rubric.py` |
| 移动 | `agent_eval/test_shop.py` | `agent_eval/tests/test_shop.py` |
| 新增 | — | `requirements/active/REQ-EVAL-022.md` |
| 修改 | `requirements/backlog.md` | `requirements/backlog.md` |

# 投研 Agent：外部 Benchmark 选型

核对日期：2026-12-25。本文区分**能下载题目、参考答案并在本地复跑**的基准，与只有公开方法或榜单的评测。仓库热度不作为选型依据；以任务是否覆盖项目的失败模式为准。

## 国内机构发布或参与

| 基准 | 已公开的范围 | 适合在本项目检验什么 |
| --- | --- | --- |
| **[FinSearchComp](https://github.com/randomtutu/FinSearchComp)**（字节 Seed 与哥伦比亚大学商学院作者参与） | [论文](https://arxiv.org/abs/2509.13160)介绍 635 题，覆盖全球及大中华市场；[数据](https://huggingface.co/ByteSeedXpert/FinSearchComp)与评测代码公开，仓库含完整数据及 AKShare 兼容子集。 | 普通聊天端到端：主动取数、历史时点、多来源交叉核验。先选大中华区历史题；实时题另开评测，避免答案漂移。AKShare 兼容子集不等于本项目当前 AKShare 工具覆盖同样接口。 |
| **[CNFinBench 2.0](https://cnfinbench.opencompass.org.cn/docs)**（同济大学、上海人工智能实验室） | 官方公布 12 项长程金融 Agent 任务，有[公开仓库](https://github.com/open-compass/CNFinBench)及[发布说明](https://finlab.tongji.edu.cn/news/2026-11-24-cnfinbench-2/)；未确认全部 12 项的完整题目、参考答案与评分器都可下载。 | 借鉴「证据化投研与尽调」对披露、同业比较、口径冲突和执行轨迹的评测设计；不把平台分数当成本地可复现结果。 |
| **[BizFinBench v2](https://github.com/HiThink-Research/BizFinBench.v2)**（同花顺研究团队与上海财经大学作者） | [公开数据](https://huggingface.co/datasets/HiThink-Research/BizFinBench.v2)和评测代码，覆盖财务计算、归因、研报理解等。 | 挑计算和口径题补回答级回归。固定输入的问答成绩不代表 Agent 的检索与工具能力。 |
| **[CFQA](https://github.com/ygan/CFQA)**（中文上市公司年报问答） | [论文](https://link.springer.com/article/10.1140/epjds/s13688-025-00601-6)报告全量 13,643 道问答；按公司划分的测试集为 3,251 题。公开文件含股票代码、问题、答案及证据页码。 | 年报取证专项：找准财报版本与页码、区分合并和母公司、对齐报告期与单位。不能代替全链路投研评估。 |

[上海财经大学 FinEval](https://github.com/SUFE-AIFLM-Lab/FinEval/blob/main/README_zh-CN.md) 的项目说明区分最初版公开数据与须授权的金融智能体题；勿把两者等同。此次也未核实到 Wind Alice、中金、华泰或国泰海通产品公开了可独立复跑的整套股票投研 Benchmark。产品有 Agent、MCP 或 Skill，不代表评测数据已开放。

## 国际参照

- [Vals Finance Agent v2.1](https://www.vals.ai/benchmarks/fabv2-1)：以美股披露和多步金融研究为主。有公开 Harness 和 27 道公开样题；私有正式测试集不可用公开样题替代。
- [FinanceBench](https://github.com/patronus-ai/financebench)：150 道公开标注示例，适合美股财报问答和引用检验，不代替开放网页取证。
- [OpenFinArena · FinDeepResearch](https://openfinarena.com/fin-deep-research)：适合单独评估深度研究的长研报交付，覆盖包括中国内地和香港在内的 8 个市场、64 家公司。

## 项目内建议

1. **端到端主测：FinSearchComp。** 从大中华区历史查询与复杂历史研究分别抽样，合计先做 20–30 题。冻结题号、原题、参考答案、上游版本与取数时点；实时题单列。给普通 Agent 和投研 Agent 相同模型、Thinking、工具及预算。记录实际来源、报告期和口径、引用是否支持主张、耗时与用量；将外部数据源失败与 Agent 的作答失败分开归因。
2. **年报专项：CFQA。** 固定证据回放用来比较两版如何使用同一组证据；另跑开放取证来比较检索能力。上一次 8 题配对回放中，新旧 System 主答案均为 6/8。这是定向样本结果，不是官方分数，也不能说明两版谁更会搜。后续把数值正确与原表证据命中分开计分。
3. **保留项目既有回归。** [现有 48 题](../../agent_eval/answer/cases/investment_capability_v1.jsonl)及其 Gold/Rubric 不改；新基准放在独立实验中，不把不同任务的分数揉成一个总分。实际运行方式以 [Agent Eval](../../agent_eval/README.md) 为准。

本页是选型和实验建议，不代表这些外部基准已接入项目，也没有为本文重新运行评测。

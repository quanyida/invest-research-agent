# PR #53：用 AKShare 官方发现逐个加载独立工具

实现基线为 PR #53 的 `00b7c7d`，行为验证提交为 `07e1af2`。本地 Windows 开发，未修改线上或原有本地服务的配置，未合并或部署。上一轮按组 A/B、线上检查及引用诊断保留原样。

## 官方 API 与契约

- 金融数据中台实际使用 AKShare **1.21.1**，固定源码版本 `ab8af016925ab9aa0b02f366ac706e775cfa61b2`。开发在本机真实安装包中读取并调用 `akshare/registry.py`，不是复刻 API。也对照了[官方检索文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/search.md)。
- `ak.search(query, limit=20, category=None, documented_only=False)` 返回 DataFrame：接口名、类目、描述、有无文档、匹配分。相同安装包内离线检索随包分发的接口索引；无网络、无模型、无 token。匹配为官方关键词打分并包含内置同义词，不是语义检索。精确名称召回不等于自然语言召回。
- `ak.interface_info(name)` 返回字典，示例字段为 `name`、`category`、`desc`、`documented`、`params`、`outputs`、`url`、`example`、`alternatives`、`limit_desc`、`module`、`rate_limit`。参数及输出只提供 `name`、`type`、`desc`。例如日线开始/结束日的示例值不是实际默认值；部分输出仅说明数量（如利润表 203 项）。默认值、必填和参数类型与固定版本实际 Python 签名对照，只在元数据与目录已有契约一致时才生成可调用 Schema。不将示例值推断为默认值，不把开放式示例推断为枚举。
- 392/392 个中台接口可用官方精确搜索找到；392/392 能取回同名元数据；缺失及名称不一致均为 0。无参数接口的 `-` 占位符不是实参。规范化后 **386/392** 可调用；6 个官方文档参数类型和中台/实际签名不相符，禁止生成独立工具：`stock_dzjy_mrmx`、`stock_dzjy_mrtj` 以及四个雪球个股资料/行情接口，见逐项审计。392 份目录模板、返回字段契约与 14 类标签仍保留；是否为本轮独立工具由合格子集决定，不改变通用中台白名单或字段验证。官方全局检索也会命中中台外接口，运行时必须先与本地合格集合取交集。
- 六项差异的具体口径：两项大宗交易接口将 `end_date` 写为 `sr`，实际为 `str`；四项雪球接口将 `token` 写为 `str`，实际为 `Optional[str]`。不自动纠正后放行。官方元数据里 377 个接口列出具名且有类型的输出列，15 个未列全或使用占位；其中中台目录 26 个接口另有按参数区分的返回变体，不将单份官方输出列当成变体强契约。114 个接口实际无参数。
- 老名称 `stock_zh_a_hist` 在实际官方 API 已提示更名为 `stock_zh_a_hist_em`；不为旧名称伪造兼容 Schema。

## 执行链与隔离

```text
用户问题 → 官方离线 search → 合格目录 + interface_info + 签名
        → 小批候选 → Toolkit.add_tool(basic) → 下一次模型请求
        → 独立 FunctionTool → 原中台 get_data MCP 传输
        → Provider/校验/SQLite/结果标准化 → 同一 EvidenceCollector

缺数据：discover_financial_tools(需求关键词) → 同一 Run 追加工具
兼容：reset_tools → 显式打开 investment_data_fallback
```

AgentScope 2.0.12 的真实 `Toolkit.add_tool` 可直接追加一个或多个工具；`Agent._prepare_model_input` 每轮重新取 `get_tool_schemas`。不替换 Agent，不改 Agent Loop，不使用整组激活模拟单个工具。官方检索对原问题、有限的需求分句和显式接口名分开调用，按评分过滤，并考虑目录标注的数据类别覆盖；不直接照抄搜索前 N 名。冷启动建立进程内不可变合格模板；Toolkit、候选、锁、授权列表按 Run 创建。扩展只在当前 Run 生效，已添加工具不会被回退组开关移除。新 Worker 根据问题和固定元数据重建初始候选，不跨进程共享可变状态。

默认初始最多 6 个、扩展每次最多 4 个、单 Run 累计最多 14 个，均可通过示例配置设置，累计上限硬限制 32 个。启用后模型首轮只看到这些独立工具、扩展工具和正常业务工具。结构化三段式 MCP 只在显式兼容组中可见；五个文件工具仍默认可见。开关关闭或未安装固定版本时保留原 8 个 MCP 工具。Agent Service 只检查安装包元数据与签名，绝不执行 AKShare 接口；真实取数、缓存、证据和核验规则均不变。

本地安装 `pip install -e "services/agent-service[official-akshare-discovery]"`；容器需显式构建参数 `ENABLE_OFFICIAL_AKSHARE_DISCOVERY=true`，运行时再开启 `INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED` 和现有中台配置。未实测镜像构建，不将本地 Windows 验证冒充容器验收。默认仍关闭。

## 变更文件

- `tools/akshare/official.py`、`tools/akshare/toolkit.py`：官方索引、严格契约合格集合、原生追加与审计。
- `tools/loader.py`、`agents/agentscope_runtime.py`：Run 初始注册、同现有 Trace/调用计数集成。
- `financial-data-workflow/SKILL.md`、`.env.example`、Agent Service `pyproject.toml`、`Dockerfile`：模式提示、独立可选依赖与配置。
- `tests/test_official_akshare_discovery.py`、`tests/test_dynamic_akshare_runtime.py`：完整目录、无网络、契约拒绝、真实 AgentScope 工具新增、Run 隔离、回退、六种数据与 Evidence。
- `agent_eval/dynamic_tools/`：复用原 Benchmark，新增官方覆盖与真实中台探测，记录实际使用量、每轮 Schema 与发现数据。
- 本报告和新产物目录 `docs/official-akshare-discovery-ab/`。旧产物均保留。

## 真实模型 A/B

原 30 道固定问题（14 类各两题，另两道跨类题），两臂共 60 次真实 DeepSeek V4.1 Flash Agent 执行。共用 Windows、相同模型配置、AgentScope Runner、同一个独立中台、固定合成上游、等价冷缓存和同一 Evidence/Claim Checker。两臂均用 2 并发、每题 90 秒预算；先导 3 对后继续同一批次。测的是同样上游下的路由和回答，不是全市场覆盖或供应商可用性。Answer Eval 是精确值与同句/同行引用评分，不是语义 Judge。

| 验证项 | 原静态 MCP | 官方发现 + 逐个工具 |
|---|---:|---:|
| 完成回答 / 超时 | 27 / 3 | 28 / 2 |
| 目标独立工具首轮 / 任意轮可见（32 个目标） | 0 / 0 | 28 / 30 |
| 正确接口 / 正确参数 / 取数成功 / 非空 Evidence | 各 27/32 | 各 28/32 |
| 目标接口由独立工具直调 | 0/32 | 27/32 |
| 精确答案 | 27/32 | 28/32 |
| 正确值与同句/同行来源引用 | 23/32 | 24/32 |
| 每次模型请求平均 Schema 数 | 13.00 | 21.39 |
| 每次尝试累计序列化 Schema 字节 | 37,248 | 53,897 |
| 每次尝试平均工具调用 / 模型请求 | 5.93 / 5.30 | 3.97 / 4.20 |
| 全部尝试 P50 / P95 | 16.30 / 90.03 秒 | 10.10 / 90.00 秒 |

27 对两臂同时报告真实 Usage 的样本：平均输入 **20,431 → 18,879**、输出 **667 → 634**、总 Token **21,098 → 19,513**（约 −7.5%），平均耗时 **16.03 → 14.66 秒**，工具调用 **3.70 → 2.52**、模型请求 **3.93 → 3.07**。超时未回传 Usage，不填 0；每次尝试的耗时和实际 Schema 列表都保留。供应商不提供独立的 Schema Token，记为 unavailable；字节数不是 Token。可观察的 28 次初始发现平均 **204.06 ms**、有效候选平均 **29.04**、追加 **5.96** 份 Schema；另 4 次扩展平均 **42.05 ms**、有效候选 **22.50**、扩展后累计 **10.25** 个。发现耗时不含进程首次导入和验证契约；超时 Run 未交付发现事件，仍可从实际模型请求查看工具。

- 旧按组方案的同类评估为 19/32 直调、24/32 严格引用，不把历史对照与本次原静态 MCP 基线混算。
- 两道跨类题 D29/D30 两臂都触及 90 秒上限。逐个暴露的首轮只给出各题两个目标接口之一；后续仍反复尝试不同接口或口径。新方案已交付运行的审计工具成功数为 41/62，不等于 28/32 个目标事实取数成功，困难个案仍有试错。
- D02 首轮与扩展都没找到五档盘口接口，最后通过兼容路径正确取数并引用；D01 已拿到正确独立接口，仍尝试多个固定数据范围以外的日期窗口和复权口径。夹具只提供指定口径和接口，不把替代接口的失败一概视为真实上游错误。
- **建议仍默认关闭**：固定题的配对 Token 和中位耗时下降，但长尾未改善，跨类任务仍未完成，严格引用只增加 1 个目标。不据此宣称全面优于静态 MCP。

## 真数据验收与回归

- 新启独立本地中台访问真实 AKShare 上游，六类接口 **6/6 返回非空 Evidence**：历史行情、利润表、现金流量表、估值、资金流、股东。逐项状态、证据 ID 和接口见 [真实中台验收](official-akshare-discovery-ab/live-platform.json)。
- [真实日线问题](official-akshare-discovery-ab/live-quote.json) 未指定工具，首轮由官方发现暴露 `stock_zh_a_hist_em`。模型只调用一次该独立工具，通过中台得到贵州茅台 2024-12-02 不复权收盘 **1,525.00 元**，最终引用 `[E1-1]`。
- [真实估值问题](official-akshare-discovery-ab/live-valuation.json) 取得腾讯历史市盈率 **44.77 倍**并引用 `[E1-8]`，但模型没有直调独立估值工具，本轮走了兼容路径。不能用这题证明自然语言模型总能选中独立工具。
- Windows + 隔离 PostgreSQL 16（启用数据库专项）**1,142 passed**，一条原有 Starlette 弃用警告；金融数据中台独立回归 **846 passed**。固定版本已安装的 AKShare 仅加入隔离 Agent 验证进程，不更改业务虚拟环境。覆盖官方离线检索、白名单、参数冲突、空结果、候选上限、首轮多类工具、运行中追加、原工具保留、两个 Run 隔离、独立进程重建、兼容工具和原 Evidence。未运行整套在线 Memory/Answer Eval，也未部署。
- [392 个接口逐项核验](official-akshare-discovery-ab/official-metadata.json) · [分组及配对 A/B 汇总](official-akshare-discovery-ab/summary.json) · [Baseline 轨迹](official-akshare-discovery-ab/baseline.jsonl) · [Treatment 轨迹](official-akshare-discovery-ab/treatment.jsonl)

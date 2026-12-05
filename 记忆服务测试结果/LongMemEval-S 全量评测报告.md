# LongMemEval-S 记忆服务全量评测报告

- 被测对象：`services/memory-service`（FastAPI + pgvector + SiliconFlow `BAAI/bge-m3`，1024 维）
- 基准：LongMemEval-S（ICLR 2025 长期记忆基准），500 题，六类能力
- 评测日期：2026-12-05
- 规模：**470 题全量**（500 题扣除 30 道弃权题，另 500 题中 470 题有效）
- 性质：**黑盒**。未修改 `memsvc/` 任何一行代码，只通过 `POST /memories/batch` 与 `POST /search` 两个接口驱动
- 明细：`.eval_data/lme_eval_chunk60_k10.jsonl`（470 行）
- 汇总：`记忆服务测试结果/retrieval_summary.json`

---

## 一、结论

| 指标 | @1 | @5 | @10 |
|---|---|---|---|
| 检索 `recall`（命中比例，宽松口径） | 0.5639 | **0.9370** | **0.9709** |
| 检索 `recall_all`（全中才算，官方口径） | 0.3064 | **0.8766** | **0.9489** |
| 检索 `ndcg_any`（按排名折算，官方口径） | 0.8830 | 0.9348 | 0.9388 |
| session 级 `any@k`（至少中一个） | 0.8830 | 0.9745 | — |

端到端 QA（仅 25 题，未跑满，见第六节）：**0.720**（top-10 上下文）。

**三句话：**

1. **检索这一环已经够用**——按官方 `recall_all@10` 是 0.9489，意味着给 10 个名额，94.9% 的题能把全部证据会话凑齐。
2. **真正的短板是“并列多证据”和“时间推理”**：`multi-session` 与 `temporal-reasoning` 两类合计 248 题（占 52.8%），官方 `recall_all@5` 分别只有 0.8182 和 0.7795，其余四类都在 0.93 以上。
3. **端到端还有一层“读”的损耗**——在检索命中的前提下，QA 仍有约 22% 答错，且 `multi-session` 那 3 道题检索全中却全错。检索是天花板，但不是唯一失分点。

---

## 二、被测服务的边界（决定了结果怎么读）

读代码确认（`memsvc/main.py`、`memsvc/store.py`、`memsvc/embedding.py`），该服务只提供五个动作：

| 动作 | 说明 |
|---|---|
| `POST /memories` | 单条写入 |
| `POST /memories/batch` | 批量写入 |
| `POST /search` | 纯向量检索 |
| `POST /memories/supersede` | 覆盖旧记忆 |
| `DELETE /memories/{id}` | 删除 |

检索路径是**单路向量近邻**：`embedding → pgvector 余弦距离 → ORDER BY distance LIMIT k`。

没有的东西（这直接解释了第四节的短板）：

- 没有 BM25 / 关键词召回，纯语义
- 没有时间衰减、没有日期归一化
- 没有 rerank
- 没有 LLM 抽取或压缩，写入是原文切块

因此本报告测的是**“一个最朴素的向量记忆服务能到什么水位”**，不是对某个完整记忆产品的评价。任何把结果归因到“参数没调好”的说法都不成立——参数层面已经没有可调项。

---

## 三、数据集与工程处理

### 3.1 数据规模

`longmemeval_s.json`，265.15 MB，500 题，来自 HuggingFace `xiaowu0162/longmemeval`。

| 维度 | 数值 |
|---|---|
| 每题 session 数 | 39–66，中位 50 |
| 每题对话轮数 | 396–616，中位 492 |
| 每题字符数 | 46.2 万–51.4 万，中位 49 万 |
| 每题 gold session | 1–6，中位 2 |
| 全量 session | 25,112 |
| 全量字符 | 约 2.45 亿 |

### 3.2 关键处理一：必须切块

原始单个 session 字符 p50 = 10,012、p90 = 16,792、max = 78,117，**60.8% 超过 bge-m3 单条 8192 token 上限**，整段写入会被上游直接返回 400。

更严重的是语义问题：整段 1 万字符池化成一个向量后，与短问题的距离被稀释，实测 `recall@10 = 0.00`。

改为**按轮切块、默认 6000 字符**，同一 session 的多个块共享 `session_id`，检索结果按 `session_id` 聚合去重后再算指标。这一改动让单题指标从 0.00 变成 1.00。

注意：切块是**评测脚本侧**的行为（写入前切好再调 `/memories/batch`），不在服务内部，符合黑盒约束。

### 3.3 关键处理二：`dedupe_threshold` 必须显式传 `None`

`MemoryIn` 的 `dedupe_threshold` 默认 0.95，命中相似度阈值会**静默丢弃**不插入。评测脚本必须显式传 `None`，否则大批内容会被悄悄丢掉，指标失真且无报错。

### 3.4 写入结果

| 项 | 数值 |
|---|---|
| 写入 chunk 总数 | 51,505 |
| `user_id` 编号 | 一题一个，格式 `lme-<run_tag>-<question_id>` |
| 写入耗时 | 6,165.8 秒（约 103 分钟） |
| 写入失败 | **0** |
| 平均每题 session | 50.2 |
| 平均每题 chunk | 109.6 |

`content` 字段拼接约定：`[YYYY/MM/DD (Day) HH:MM]` 日期头 + `role: content`，`session_id` 独立传参。

---

## 四、检索结果（470 题）

### 4.1 总体

| 指标 | @1 | @5 | @10 |
|---|---|---|---|
| `recall`（我的口径：命中比例） | 0.5639 | 0.9370 | 0.9709 |
| `recall_all`（官方口径：全中才 1） | 0.3064 | 0.8766 | 0.9489 |
| `ndcg_any`（官方口径：按排名折算） | 0.8830 | 0.9348 | 0.9388 |
| `any`（至少中一个） | 0.8830 | 0.9745 | — |

平均检索延迟 **393.9 ms/题**（比 60 题小样本时的 310.9 ms 高，因库内数据从 6.5k 涨到 51.5k chunk）。

### 4.2 分类明细

| 类型 | n | recall@1 | recall@5 | recall@10 | recall_all@5 | recall_all@10 | ndcg_any@5 |
|---|---|---|---|---|---|---|---|
| single-session-assistant | 56 | 1.0000 | 1.0000 | 1.0000 | **1.0000** | 1.0000 | 1.0000 |
| single-session-user | 64 | 0.7812 | 0.9688 | 0.9688 | 0.9688 | 0.9688 | 0.8802 |
| knowledge-update | 72 | 0.4583 | 0.9722 | 1.0000 | 0.9444 | 1.0000 | 0.9656 |
| single-session-preference | 30 | 0.8000 | 0.9333 | 0.9667 | 0.9333 | 0.9667 | 0.8774 |
| multi-session | 121 | 0.3873 | 0.9231 | 0.9697 | **0.8182** | 0.9339 | 0.9583 |
| temporal-reasoning | 127 | 0.4344 | 0.8873 | 0.9449 | **0.7795** | 0.8976 | 0.9073 |
| **overall** | **470** | **0.5639** | **0.9370** | **0.9709** | **0.8766** | **0.9489** | **0.9348** |

### 4.3 两个短板的具体形态

**`temporal-reasoning`（127 题，占 27%，最大类）→ `recall_all@5 = 0.7795`**

问题问的是“先/后”“多久之前”，证据是两条分别带日期的会话。纯向量检索把“日期相近、描述相近”的会话混在一起，没有时间信息参与排序。该类 `recall@5` 到 `recall@10` 只从 0.8873 涨到 0.9449，说明**一部分题根本不在候选里**，加宽 top-k 也救不回来。

**`multi-session`（121 题）→ `recall_all@5 = 0.8182`**

需要同时召回 2 个以上分散会话。向量相似度是“整体最像”，很容易只召回最像的那一个，剩下的一两个滑出前 5。该类 `any@5` 高达 0.9835 而 `recall_all@5` 只有 0.8182 的落差，就是这个现象的量化。

### 4.4 为什么官方口径更低：题目本身是多答案的

```
1 个 gold:   170 题
2 个 gold:   229 题
3 个 gold:    39 题
4–6 个 gold:  32 题
```

**300 题（63.8%）的标准答案不止一个。**

- `recall`（我的）记的是“命中比例”，2 个中 1 个 = 0.5
- `recall_all`（官方）记的是“全中才 1”，2 个中 1 个 = 0

`@5` 有 46/300 道多 gold 题只命中一部分，`@10` 有 18/300。这 6 个点的差距全部来自这里，**不是实现差异，是评分定义差异**。

`@1` 的 `recall_all = 0.3064` 偏低是**结构性的、不是缺陷**：多 gold 题在第 1 名处数学上只能放 1 个。`knowledge-update` 和 `multi-session` 的 `recall_all@1` 精确等于 0.0000，因为这两类的 gold 全部 ≥ 2 个。任何系统在这两类的 `recall_all@1` 都只能是 0，除非换题。

**对外引用请用 `recall_all@5` 或 `recall_all@10`，并注明 `@1` 不适用于多 gold 题。**

---

## 五、与被剔除的弃权题

500 题中有 30 题以 `_abs` 结尾，是**弃权题**（问题故意无解，正确答案是“我不知道”）。本次全部剔除，理由：这类题没有 gold session，检索指标无从计算，只能进 QA。

因此本报告的 470 题覆盖了除弃权外的全部题型。官方 `print_retrieval_metrics.py` 同样跳过这 30 题，口径一致。

---

## 六、端到端 QA（仅 25 题，未完成）

### 6.1 完成度

**这 25 题并非完整结论，只能看量级。**

reader 与 judge 的 prompt 逐字复刻官方 `run_generation.py` / `evaluate_qa.py`。运行环境：本地 LLM 网关 `http://localhost:20128/v1` + `scnet/SCNet-Max`。

卡死原因：上游限流时，长请求会被流式心跳一直喂住，`requests` 的 read timeout 不触发，`fut.result(timeout=300)` 也压不住，进程永久挂起。60 题只完成 25 题，且是**按 question_id 排序的前 25 题，类型分布不均（`multi-session` 仅 3 题）**。

### 6.2 结果

| 口径 | n | 准确率 | recall_any | 平均上下文字符 |
|---|---|---|---|---|
| top-10 | 25 | **0.720** | 0.92 | 108,852 |
| top-5 | 25 | 0.680 | 0.92 | 52,126 |

### 6.3 按检索是否命中拆分（最能说明问题的一组数）

| 分组 | 题数 | 准确率 |
|---|---|---|
| 检索命中（`recall_any = 1`） | 23 | **0.78** |
| 检索未命中（`recall_any = 0`） | 2 | **0.00** |

这组数印证了“检索是 QA 的上限”：

\[
P(\text{答对}) = P(\text{检索命中}) \times P(\text{读对} \mid \text{命中}) \approx 0.927 \times 0.78 \approx 0.723
\]

与实测 0.720 几乎重合。也就是说，**100% 的失分可以拆成两块：找错约 7%，读错约 22%**。

`multi-session` 的 3 道题检索全中、QA 0/3 全错——需要跨会话做时间/数值比较的推理，当前“把 10 段原文堆进 prompt”的做法撑不住。

### 6.4 踩过的坑（复现时会再遇到）

1. reader/judge 是 reasoning 模型，必须 `enable_thinking = false`，否则 token 全花在 `reasoning_content`，`content` 为空
2. judge `max_tokens = 10`（官方值）对该模型无效，要放宽到 512
3. `READER_MAX_CHARS` 初始 60,000 太小，10 个 session 全被截断，而截断按日期排序砍尾部，gold 常因日期最晚排在最后被砍掉；调到 120,000 后恢复
4. judge 空输出会被 `"yes" in ""` 误判为 no，必须加非空校验

### 6.5 与官方基线的关系

官方 README 公布的**端到端**准确率（不是检索）：

| 系统 | 准确率 |
|---|---|
| Offline Reading GPT-4o | 0.9184 |
| GPT-4o-mini | 0.7113 |
| LongMemEval_S + Chain-of-Note (GPT-4o) | 0.6400 |
| ChatGPT memory | 0.5773 |
| Coze | 0.3299 |
| GPT-3.5 | 0.2474 |

本次 0.720 落在 GPT-4o-mini（0.7113）附近。但**样本只有 25 题、判分模型不同、上下文组装方式是 direct 而非官方的 Chain-of-Note，不能直接对标**。仅作量级参照。

---

## 七、口径偏差声明（引用时必须一并说明）

这份报告与官方标准评测存在五处差异，全部在评测脚本侧，未动服务代码：

| # | 偏差 | 影响方向 |
|---|---|---|
| 1 | 主口径 `recall@k` 是“命中比例”，官方 `recall_all@k` 是“全中才 1” | 我的数**偏乐观**，故已同时给出官方口径 |
| 2 | `ndcg_any` 为后补计算，用“最优命中排名”折算 `1/log2(rank+1)` | 与官方实现一致，但未逐条核对源码 |
| 3 | 未做 turn 级指标（数据集有 `has_answer: true` 可支持） | 缺一项官方指标 |
| 4 | judge 用本地 `SCNet-Max` 而非 gpt-4o | 判分严格度不可比 |
| 5 | `HISTORY_FORMAT` 用 nl（官方推荐 json）、`READING_METHOD` 用 direct（官方推荐 con） | 影响 QA，不影响检索 |

---

## 八、复现

### 8.1 数据

```text
# 全量版（本次使用，265 MB）
https://hf-mirror.com/datasets/xiaowu0162/longmemeval/resolve/main/longmemeval_s

# oracle 版（14.7 MB，只含 gold 会话、无干扰项，仅用于链路连通性验证，不用于取检索指标）
https://hf-mirror.com/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_oracle.json
```

oracle 版不能用来评检索：它每题只给 1–6 个会话且**全是 gold、零干扰**，任何系统把池子全返回就是满分。

### 8.2 检索评测

```powershell
cd F:\个人知识库\projects\投研Agent\services\memory-service
..\..\.venv\Scripts\python.exe -u scripts\eval_longmemeval.py `
  --data ..\..\.eval_data\longmemeval_s.json `
  --out ..\..\.eval_data\lme_eval_chunk60_k10.jsonl `
  --top-k 10 --chunk-chars 6000
```

断点续跑：脚本按 `question_id` 跳过 jsonl 内已完成的题，中断后重跑同一条命令即可。

### 8.3 官方口径指标

```powershell
cd F:\个人知识库\projects\投研Agent
.venv\Scripts\python.exe services\memory-service\scripts\calc_official_metrics.py
```

### 8.4 服务依赖

- 端口 8765，`GET /health` 应返回 `{"ok":true,"model":"BAAI/bge-m3","dim":1024}`
- 数据库经 SSH 隧道：`55433 → 阿里云 127.0.0.1:5432`，口令见 `services/memory-service/.env`
- 启动：`cd services\memory-service && ..\..\.venv\Scripts\python.exe run.py`
- **重启服务时不要用 `-RedirectStandardOutput` 指向已有日志文件，会截断原日志**

---

## 九、数据清理

评测数据仍在阿里云 `invest_agent.memories` 表，共 51,505 行（`user_id` 前缀 `lme-`）。删前先确认范围：

```sql
select count(*), min(user_id), max(user_id) from memories where user_id like 'lme-%';
delete from memories where user_id like 'lme-%';
```

表内另有 5 条业务测试数据（`user_id = ed490913-...`），不在删除范围。

---

## 十、未完成项

1. **QA 未跑满**（25/60），需先解决本地网关挂死；替换判分模型为官方 gpt-4o 后重跑
2. **turn 级指标未做**（`has_answer` 字段已具备）
3. **cleaned 版数据未使用**：本次是旧版 `longmemeval_s`，官方 2025-09 已发布 `longmemeval_s_cleaned.json`（264.5 MB）。换版需重灌全部数据，现有成果作废
4. **评测数据未清理**（见第九节）

---

## 附录：单题样例

**`gpt4_2312f94c`（temporal-reasoning）**

- 问题：Which device did I got first, the Samsung Galaxy S22 or the Dell XPS 13?
- 标准答案：Samsung Galaxy S22
- s 版规模：48 个会话 / 467 轮 / 477,539 字符
- gold：`answer_5328c3c2_2`（XPS 13：1 月 28 日预订、原定 2 月 11 日、实际 2 月 25 日到货）、`answer_5328c3c2_1`（S22：2 月 20 日到手）
- 陷阱：干扰会话 `b9f59a03_2` 提到“买充电宝”，日期相近，易被误召回
- 推理链：S22 于 2/20 已到手；XPS 13 于 2/25 才到货 → S22 在前

该题在 oracle 版中只有 2 个会话（且全是 gold、零干扰），因此 oracle 上“检索”不成立，只能测“读”。

# LongMemEval-S 记忆服务评测报告

> **⚠️ 本文件已被取代，请勿引用。**
> 内容为 60 题分层抽样（r@1=0.643 等），已过时。
> 全量 470 题结果见：`记忆服务测试结果/LongMemEval-S 全量评测报告.md`

- 被测对象：`services/memory-service`（FastAPI + pgvector + SiliconFlow `BAAI/bge-m3`）
- 基准：LongMemEval-S（ICLR 2025），500 题，六类长期记忆能力
- 评测日期：2026-12-05
- 脚本：`services/memory-service/scripts/eval_longmemeval.py`、`eval_longmemeval_qa.py`

## 一、结论

| 指标 | 数值 | 样本 |
|---|---|---|
| 检索 recall@1 | **0.643** | 60 题分层抽样 |
| 检索 recall@5 | **0.914** | 同上 |
| 检索 recall@10 | **0.940** | 同上 |
| session 级 any@5（gold session 至少一个进 top5） | **0.950** | 同上 |
| 端到端 QA 准确率（top-10 上下文） | **0.720** | 25 题（未跑满 60） |
| 端到端 QA 准确率（top-5 上下文） | **0.680** | 25 题（未跑满 60） |

一句话：**检索已经够用，端到端短在“读”和“多会话聚合推理”上。** 检索命中时 QA 准确率 0.74–0.78，检索未命中时准确率为 0；而 multi-session 题即使命中也 0/3 全错。

## 二、测试设置

数据：`longmemeval_s.json`（265 MB，500 题，25,112 个 session，948 个 gold session，全部存在于 haystack 内）。

关键改造 —— **session 切块**：原始 session 字符 p50=10,012、p90=16,792、max=78,117，60.8% 超过 bge-m3 单条 8192 token 上限，整段写入会直接 400。评测按 6000 字符切块，同 session 的多个块共享 `session_id`，检索后按 `session_id` 聚合去重再算指标。

规模约束：全量 25,112 session ≈ 1.11 亿 token 的 embedding，免费账号 TPM 限速跑不完（实测全量跑到第 53 题被 502 中断）。故采用**按类型分层抽样 60 题（每类 10 题）**，弃权题（30 题 `_abs` 结尾、无 gold）全部排除。

写入结果：6,548 个 chunk，耗时 679.7 秒，0 条写失败；单次检索平均 310.9 ms，平均 haystack 50.7 个 session / 109.1 个 chunk。

## 三、检索结果（60 题）

| 类型 | n | r@1 | r@5 | r@10 | any@1 | any@5 |
|---|---|---|---|---|---|---|
| single-session-assistant | 10 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| single-session-preference | 10 | 0.900 | 1.000 | 1.000 | 0.900 | 1.000 |
| knowledge-update | 10 | 0.400 | 0.900 | 1.000 | 0.800 | 1.000 |
| single-session-user | 10 | 0.800 | 0.900 | 0.900 | 0.800 | 0.900 |
| multi-session | 10 | 0.317 | 0.867 | 0.925 | 0.900 | 0.900 |
| temporal-reasoning | 10 | 0.442 | 0.817 | 0.817 | 0.800 | 0.900 |
| **overall** | **60** | **0.643** | **0.914** | **0.940** | **0.867** | **0.950** |

`r@k` 要求全部 gold session 都进 top-k；`any@k` 只要求至少一个进 top-k（更接近实际使用）。

两个明显短板：

1. **multi-session 的 r@1 只有 0.317** —— 需要同时召回多个分散会话时，纯向量 top-1 基本抓不住，但拉宽到 top-10 能到 0.925。这类题对 top-k 高度敏感。
2. **temporal-reasoning 卡在 0.817**（r@5 = r@10，加宽无用）—— 服务没有时间衰减、没有时间归一化，问题里的“上个月/去年”跟记忆里的绝对日期对不上。

## 四、端到端 QA（25 题，未跑满）

reader 与 judge 的 prompt 逐字复刻官方 `run_generation.py` / `evaluate_qa.py`；reader 用 `SCNet-Max`（关闭 `enable_thinking`）。**因本地 LLM 网关在上游限流下反复挂死，60 题只完成 25 题**，前 25 题按 question_id 排序，类型分布不均（multi-session 仅 3 题），数字仅作量级参考。

| 口径 | n | 准确率 | recall_any | 平均上下文字符 | reader | judge |
|---|---|---|---|---|---|---|
| top-10 | 25 | 0.720 | 0.92 | 108,852 | 15.0s | 5.3s |
| top-5 | 25 | 0.680 | 0.92 | 52,126 | 12.0s | 5.8s |

注意 top-5 反而略低于 top-10：上下文减半后部分 gold 细节被截掉，说明 6,000 字符的块粒度对“细节型”问题偏粗。

按类型（top-10 / top-5）：

| 类型 | n | top-10 | top-5 |
|---|---|---|---|
| single-session-assistant | 4 | 1.00 | 1.00 |
| temporal-reasoning | 2 | 1.00 | 1.00 |
| single-session-user | 7 | 0.86 | 0.57 |
| single-session-preference | 6 | 0.67 | 0.67 |
| knowledge-update | 3 | 0.67 | 1.00 |
| **multi-session** | **3** | **0.00** | **0.00** |

## 五、与官方 baseline 对照

同一数据集上官方报告的数字（reader 为 GPT-4o 系列，与本次不同，仅作量级参照）：

| 系统 | 准确率 |
|---|---|
| Offline Reading（直接读全历史） | 0.9184 |
| GPT-4o-mini | 0.7113 |
| LongMemEval_S + Chain-of-Note（GPT-4o） | 0.6400 |
| ChatGPT memory（GPT-4o） | 0.5773 |
| Coze（GPT-4o） | 0.3299 |

本次 0.68–0.72 落在“GPT-4o-mini 直读”与“ChatGPT memory”之间，高于 Coze 与 ChatGPT 的官方记忆模式。检索侧论文的 session 级 baseline（Value=Round，K=V+fact）为 Recall@5 0.644 / @10 0.784，本次 r@5=0.914 更高，但口径不同（chunk 级切块 + session 聚合，评测是 60 题子集），不能直接宣称超过论文方法。

## 六、失败归因（关键）

把 25 题按“检索是否命中”拆开：

- `recall_any=1` 的 23 题：准确率 **0.78**（top-10）/ **0.74**（top-5）
- `recall_any=0` 的 2 题：准确率 **0.00**

即 **损失主要不在检索**。进一步看 multi-session 3 题全错但 recall_any 全中，问题出在：

1. **多会话聚合**：答案需要跨 2–4 个会话拼装，服务只做“召回若干块拼进 prompt”，没有跨会话的实体/事件聚合。这是 pure-vector + 无 rerank 架构的结构性缺口。
2. **阅读阶段的上下文组织**：块按 `date / index / part` 排序后直接平铺，缺少“这条信息回答的是问题的哪个子句”的引导，长上下文里模型容易抓错。
3. **时间推理缺时间轴**：temporal-reasoning 在检索层就到顶 0.817，问题里的相对时间没有被解析成日期去约束检索。

服务本身缺的能力（对照代码确认）：没有 BM25 / 混合检索、没有 rerank、没有时间衰减、没有 LLM 抽取成事实单元。

## 七、局限

1. **样本**：检索 60/500，QA 25/500，且是分层抽样非全量；置信区间宽（25 题时 ±0.19 @95%）。
2. **QA reader 不同源**：用本地网关的 `SCNet-Max`，非官方 GPT-4o，跨系统横比不严格。
3. **QA 未跑完**：本地网关在长上下文请求上会挂死（read timeout 被流式心跳喂住，`requests` 单请求超时失效），60 题只到 25 题。
4. **切块非官方设置**：官方用 session 级索引 + round 级 value，本次用 6000 字符定长块，属于等价但不相同的实现。

## 八、复现

```powershell
cd F:\个人知识库\projects\投研Agent\services\memory-service

# 检索
..\..\.venv\Scripts\python.exe scripts\eval_longmemeval.py `
  --data ..\..\.eval_data\longmemeval_s.json `
  --per-type 10 --chunk-chars 6000 --top-k 10 --run-tag chunk60

# 端到端 QA（断点续跑，读检索 jsonl）
..\..\.venv\Scripts\python.exe scripts\eval_longmemeval_qa.py `
  --data ..\..\.eval_data\longmemeval_s.json `
  --retrieval ..\..\.eval_data\lme_eval_chunk60_k10.jsonl `
  --top-k 10 --workers 2
```

产物：`.eval_data\lme_eval_chunk60_k10.jsonl` / `.summary.json`（检索）、`.eval_data\lme_qa_chunk60_k5.jsonl`（QA）。

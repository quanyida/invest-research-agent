# 待办：自证能力建设

> 目标：每个数字都能被重算，重算不出来就不许说。
> 原则：自证必须由确定性工具完成（数值比较/集合比较），不得用 LLM 当裁判。
> 建立日期：2026-12-08

## P0 本周

- [ ] **1. 沙箱计算层 + 计算凭证（receipt）**
  - 加一个 `calc.python` 工具，pandas 在本机沙箱执行；输出 receipt：`{claim_id, code, inputs_hash, output, computed_at}`
  - receipt 写进 evidence 表的 `payload`，并随 API 返回（`_evidence_payload()` 要带出来）
  - 验收：抗量子十只票的等权均值能由代码算出，且前端可展开看到代码与输入快照

- [ ] **2. 采集层硬约束：禁止引用聚合字段**
  - 上游返回里的 `平均/合计/总计/涨幅/count` 类聚合键，只允许落成参考，不允许成为可引用证据（无 `source_items`、不占编号）
  - 只允许原子行参与计算：单只收盘价、单季财务科目、概念成分列表
  - 验收：-6.69% 这类数字没有合法来源，物理上无法进入回答

- [ ] **3. claim checker（断言与证据一致性校验）**
  - Markdown 生成后：抽（实体、指标、数值、时间）四元组 → 与台账原子行 join → 三态（recomputed / sourced / unverified）
  - 冲突即 hard fail，打回重写一次；仍冲突则降级为定性表述
  - 验收：同一实体同一指标同一时间出现两个不同值时，系统自己报冲突

## P1

- [ ] **4. 复核包交付**
  - 回答下挂附录：明细表（值 + 来源 + 数据时间戳）+ 可复制计算代码 + 冲突记录
  - 验收：30 秒内人工可验完一条结论

- [ ] **5. 评测集首版（20–30 题，带硬约束 + 自动判分）**
  - 素材：抗量子板块、空芯光纤 27 vs 26、烽火通信航天业务、AIDC 用纤、常山北明/拓维信息联动
  - 判定方式：精确匹配（代码/家数/板块名）、数值容差（市值 ±1%、涨跌幅 ±5bp）、必须为空（该答不出的不许给数）、结构断言（必含 as_of / receipt）
  - 指标：数字准确率、无源断言率、冲突自检率、空结果编造率（必须 0）

- [ ] **6. 先跑 A、D 两题，跑通再扩**
  - A 聚合重算：十只票 12/7 等权均值必须为正（九只已核 +0.63%，含常山北明 −1.9% 那格则 +0.37%），涨跌家数必须精确为 6 涨 4 跌
  - D 必须拒绝：问三未信安单季抗量子收入 → 正确输出"未单独披露"，给替代口径（合同负债/存货/分产品拆分），给数即 fail

## 五种失效模式（评测题型的骨架）

- A 聚合重算类：能不能自己算出别人算错的东西
- B 口径歧义类：抗量子密码 vs 量子科技是两套成分，不许合并算均值
- C 实体混淆类：ST信安 688201 ≠ 三未信安 688489
- D 必须拒绝类：无公开披露的指标不许给数
- E 时间快照类：必带 `as_of`，同题不同日必须给不同数，不许命中缓存

## P2 / 待定

- [ ] **7. `invest_api.messages` 表 0 行**——查写入路径，确认是没写还是被清（历史正文会丢）
- [ ] **8. 431 Account Suspension 恢复后补端到端肉眼复测**（有答案情况下复核右侧台账 + 正文胶囊）
- [ ] **9. iFinD 结构化财务数据表头渲染**——目前只渲染原文片段，用户尚未表态是否要做结构化小表

## 记忆服务（Hindsight 调研 · 2026-12-10 起）

> 背景：横向拆过 claude-mem / Hindsight / mem0 三家抽取机制，在阿里云 `8.163.5.209` 的真实库上实测过召回。
> 结论（2026-12-10 修订）：分词这条线**整体砍掉**——向量用模型自己的 subword，与 PG 的 tsvector 无关；分词只服务 BM25，而投研场景 BM25 该被「实体锚定」替代。实体只留写入侧归一化，不进检索路径。

- [ ] **10. 检索引擎：三路（ticker 精确 / 公司名 trgm / 向量），不引入分词**
  - 决策依据：embedding 走 bge-m3 的 SentencePiece，PG 的 `to_tsvector` 是另一套东西，两者互不相干；分词唯一的作用是给 BM25 建倒排
  - 实测支撑：**不同标的向量相似度 0.65–0.70，同标的 0.73–0.85**，而阈值是 0.3 → 向量分不清标的，必须有一条精确匹配臂
  - 实现（全部是 PG 内置能力，零扩展）：
    - `ticker text` + B-tree：`WHERE ticker = '600519'`
    - `company_name` + `pg_trgm` GIN：`WHERE company_name % '安克创新'`
    - `embedding vector(1024)` + **单个** HNSW 索引（`WHERE invalid_at IS NULL`）；不照抄 Hindsight 那种每 bank × 每 fact_type 一个 partial 索引的 12 索引方案
  - 三路结果用 RRF 融合（k=60）
  - **明确不做**：装 pgroonga / zhparser、建 `search_vector`、中文预切、BM25 打分
  - 验收：问「安克创新」时 top-20 必须包含该标的，且是 ticker/trgm 命中的，不靠向量碰运气

- [ ] **11. 实体只做写入侧归一化，不进检索路径**
  - 表：`entity_aliases(user_id, canonical, aliases text[], ticker)`，canonical 唯一
  - 写入时把「腾讯控股 / 0700.HK / 腾讯」归一成同一 canonical 再 embed，抽取阶段就用规范 ID，不做事后字符串比对
  - 白名单待定：从 iFinD 全量标的池导一份，抽不到的直接丢弃——比 free-form 可靠
  - **反面教材**：Hindsight 建了 `entities` / `unit_entities` / `memory_links` 三张图，但 `recall.py` grep `entities` 零命中，只有 `counts.py`（统计）和 `curation.py`（删除）读它 —— 纯写入成本、零检索收益
  - 不做多跳、不做图遍历；真要两跳时在 PG 加关系表走递归 CTE
  - 验收：同一标的在库内只有一个 canonical；`SELECT count(*) FROM entity_aliases WHERE canonical LIKE 'name:%'` 返回 0

- [ ] **12. 清理测试残留**
  - Hindsight：删 bank `alias_probe` / `alias_probe_xing` / `alias_label`（约 36 条 memory_units + 44 实体）
  - 投研 Agent 生产库：清 `user_id like 'eval-%'` 约 20 条评测数据
  - 验收：`SELECT bank_id, count(*) FROM memory_units GROUP BY 1` 只剩需要的库

- [ ] **13. 起服务前先恢复 LLM / Embedding 通道**
  - 当前：Hindsight 服务进程没在跑（8000 / 9070 无监听），只有 PG 活着
  - 阻塞：`.env` 走 SiliconFlow（402 余额不足）、OpenRouter 401、`localhost:20128` 503
  - 服务启动即加载 key 做初始化，通道不通会直接失败
  - 验收：`curl localhost:8000/health` 返回 200

- [ ] **14. 拍定 Hindsight 实例的定位（未定则不动手）**
  - A 纯调研样本：**一个字都不用改**，结论已够，直接进自建设计
  - B 跑真实评测：①起服务 ②**灌几千条中文数据**——36 条下 HNSW 根本不进索引（实测 Seq Scan，`Rows Removed by Filter: 31`），测不出召回率差异
  - 注：原方案里的「装 pgroonga」已从两条路中移除，分词方案整体废弃

- [ ] **15. 定版记忆 schema + 内容落盘（表存索引，文件存内容）**
  不引入图库、不用文件系统替代数据库。分两层：**PG 是索引层，md 文件是内容层。**

  **索引层（PG）字段**

  - `id` / `user_id` / `kind`（fact / preference / judgment）
  - `text`（原子事实，向量化用这条）/ `source_text`（verbatim 原文，可追溯）
  - `embedding vector(1024)` / `ticker` / `company_name`
  - **`file_path`**（指向 md 内容文件，如 `memory/89/topics/安克创新.md`）
  - `valid_at`（世界时间·何时成立）/ `invalid_at`（何时不成立，NULL = 仍有效）
  - `created_at`（系统时间·写入时刻）/ `expired_at`（系统时间·何时被取代）
  - `episode_id`（溯源到原始对话）/ `confidence`

  **内容层（文件系统）**

  ```
  memory/{user_id}/
  ├── INDEX.md              # 目录索引，几百 token，检索入口
  ├── profile.md            # 用户画像
  ├── 2026-12-10.md         # 当天会话产出
  └── topics/安克创新.md    # 单标的判断演进，时间倒序
  ```

  - 读取链路：`ticker / trgm / 向量` 命中拿到 `file_path` → 读 md 拿完整上下文（一次 IO）
  - 写入顺序：**先写表、再写文件**。表失败可回滚，文件失败最多留孤儿段落，反过来会索引指向不存在的文件
  - 时间轴写在 md 正文里（`## 2026-12-10 · 看好`），模型读得懂；`valid_at` 存表，SQL 查得快
  - **已知运维负担**：`INDEX.md` 由 LLM 维护会腐化（重复条目、指向已删文件、越写越长）。先写一个 lint 脚本，与真实文件列表对账，不急着做自动重整

  - 冲突不覆盖：同实体同属性出现新值时，给旧行打 `invalid_at`，两条共存而不是 UPDATE 掉
  - 去重：写入前先检索 top_k=10，命中则 MD5 比对（mem0 做法）
  - 索引：HNSW 单索引 + ticker B-tree + company_name trgm GIN
  - **不抄**：claude-mem 的逐工具 PostToolUse 抽取、Hindsight 的四路检索与 12 个 partial 索引、Graphiti 的图存储与多跳遍历、用文件系统替代数据库
  - 验收：「3 月看好、6 月看空」两条共存且按时间过滤能分别召回；给定 ticker 能拿到 md 路径并读出完整演进

## 阻塞

- `431 Account Suspension`：上游账号停用，真实提问跑不出答案，任何端到端验证都无法闭环
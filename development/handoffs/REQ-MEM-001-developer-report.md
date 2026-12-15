# 开发交付报告：L2 误写与重复修复

- **REQ-ID**：REQ-MEM-001
- **开发分支**：feature/REQ-MEM-001
- **Commit SHA（唯一被测版本）**：765f055bebdf10dd9a486fb1e7ff2a2230a04ae9
- **比较基线**：23e3791d9c3ed44bf0b1ab85da288057e1980b84
- **状态**：DEV_DONE；待 WorkBuddy 独立 QA，未宣布 PASS。

## 实现内容

- A1 / F1：原文比较事实优先，抑制将比较关系重复写成任一公司的观点，保留单独交易事实。
- A1 / F2：明确继续持有投射为中性操作意向；若同句拒绝加仓，保留持有与拒绝两项语义，操作方向按拒绝处理。含新的加仓计划时交由模型解析，不用中性持有覆盖。
- A1 / F3：整轮严格匹配无主体、无新理由的连续拒买复述，只过滤用户派生记忆；不推测主体、不丢弃独立助手研究结论。显式标的、新理由、改口仍处理。
- A2 / F4：有主体的观点以来源角色、主体、维度生成稳定事件身份；跨模型改写复用。原始比较按证据生成身份。旧内容哈希事件通过租户、用户、逻辑键、来源请求兼容查询，不再制造新版本；新请求更正仍追加版本。
- A3 / A4：真实模型完整冻结验收、默认静默窗口、专项与 S01 由 WorkBuddy 独立执行，本次没有相应新分数。
- A5：规格、分支、固定 SHA、Git Diff、报告、验证记录及 QA 入口均已准备。

## 修改文件

| 文件 | 类型 | 说明 |
|---|---|---|
| requirements/active/REQ-MEM-001.md | 新增 | 范围、冻结门槛和独立 QA 要求 |
| requirements/backlog.md | 修改 | 唯一正式索引，状态 DEV_DONE |
| services/memory-service/memsvc/v3/extraction.py | 修改 | 比较、持有、复述、稳定身份 |
| services/memory-service/memsvc/v3/repository.py | 修改 | 旧格式抽取重放兼容去重 |
| tests/test_memory_l2_quality.py | 新增 | 16 个参数化回归案例，含旧版本重放和新请求更正 |
| tests/test_memory_v3_contracts.py | 修改 | 原 L4 mock 缺少必返 id，补齐夹具，不改断言 |

## 数据库变更

无；无迁移或回滚脚本。兼容去重只新增读取，原追加式版本和审计事务不变。回滚代码不会自动清理已写入数据，禁止未经审定批量删除历史记忆。

## 架构决策

无架构变更。沿用现有 Memory V3、原文回读、租户/用户范围与版本保护，见需求规格引用文档。

## 测试情况

被测 SHA：765f055bebdf10dd9a486fb1e7ff2a2230a04ae9。Python 3.12.14，按根 requirements.txt 新建 .venv。

```sh
.venv/bin/python -m pytest tests/test_memory_l2_quality.py tests/test_memory_v3_contracts.py tests/test_memory_l1_index.py tests/test_memory_service_api.py -q
```

**65 passed**，含新增 16 个参数化用例。修改前同类回归复现了比较误分类、持有方向、持有与拒买丢语义、模型改写重试键变化等失败；原 L4 四项失败由 mock 缺 id 导致，补齐实际接口字段后原断言通过。

```sh
.venv/bin/python -m pytest tests -q
```

**BLOCKED（开发侧全仓验证）**：27 个模块收集失败，缺少 `agentscope`、`mcp`、`yaml`、`_env`。根 requirements.txt 不覆盖全部运行环境；Dockerfile 引用的本地 `agentscope/` 源码不在本检出中。不用未知版本替换其接口，不打 stub 假装测试通过。详细摘要见同目录验证记录。`git diff --check` 通过。

## 已知问题

- 当前未配置 Memory 数据库、模型/Embedding 凭证、API 原文回读，未执行真实模型、真实数据库或 S01 完整验收。
- 历史第五轮冻结结果为 71.2% / 91.3%，候选标注有争议；既有分数不能代表本提交，标注和评分脚本均未修改。
- 全仓回归仍须完整项目依赖环境。

## 风险

- 规则覆盖范围有限，不能以 16 个回归用例证明全量精确率 >=90%。
- 旧事件兼容查询和跨租户、撤回后重放、新请求更正须在真实 PG/pgvector 下独立复验；mock 测试不代替数据库事务验证。
- 同一请求同一有主体观点维度遵循现有单槽规则；含多个互相冲突动作的复杂文本需独立 QA 扩展。

## 下一步建议

按 `REQ-MEM-001-workbuddy-entry.md` 获取唯一被测 SHA，独立设计测试并输出 PASS / FAIL / BLOCKED。保持原冻结标签及门槛，失败生成 BUG-ID 后回交 Codex。完成并通过独立验收前不合并 main。

## 报告存储与版本核对

本报告在 handoff/REQ-MEM-001 分支，业务代码在 feature/REQ-MEM-001，报告分支仅追加交接材料，避免报告记录自身提交 SHA 的循环。**不要把报告分支 HEAD 当成被测版本**。QA 工作区必须检出上述完整 SHA 且干净；任何不一致直接 BLOCKED。PR 提供本报告的固定提交链接。

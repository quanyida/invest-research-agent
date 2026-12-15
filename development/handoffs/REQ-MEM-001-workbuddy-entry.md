# WorkBuddy 独立测试入口：REQ-MEM-001

状态：待接单，尚未调度 WorkBuddy。此文为 Codex 交接要求，不是 QA 测试结论或独立测试计划。

## 唯一输入版本

- 仓库：quanyida/invest-research-agent
- 被测分支：feature/REQ-MEM-001
- 被测 SHA：765f055bebdf10dd9a486fb1e7ff2a2230a04ae9
- Diff 基线：23e3791d9c3ed44bf0b1ab85da288057e1980b84
- 规格：被测分支 requirements/active/REQ-MEM-001.md
- 开发报告：本目录 REQ-MEM-001-developer-report.md
- 报告与入口在 handoff/REQ-MEM-001 分支，仅用于材料交接。

```sh
git fetch origin feature/REQ-MEM-001 main
git switch --detach 765f055bebdf10dd9a486fb1e7ff2a2230a04ae9
git status --porcelain
git rev-parse HEAD
git diff 23e3791d9c3ed44bf0b1ab85da288057e1980b84...765f055bebdf10dd9a486fb1e7ff2a2230a04ae9
```

须确认工作区干净、SHA 精确一致，阅读规格和 Diff 后独立形成测试计划；不一致则 BLOCKED，不改用任意最新分支。

## 独立测试重点

1. 新易盛/中际旭创比较方向和主体不交换；不能写成两方的基本面观点；独立事实和不同维度不误删。
2. 不买不等于看空；继续持有不等于再次买入。持有加拒买保留两项语义；真实加仓、卖出、更正仍生效。
3. 光伏无主体连续复述不新建空主体记忆；新主体、新理由与助手独立结论仍保留。问句、引用他人、假设不误写。
4. 同 request_id 模型改写、别名、长文重叠片段和重试不重复写入；旧内容键事件、已被替代/撤回记录重放不复活；不同请求的新事实和更正可以追加。
5. 在真实数据库验证租户/用户隔离、原文来源、事务和版本语义；不要只断言 event key 字符串相同。
6. 同一 SHA 全新跑冻结 45 案例/72 轮/49 题；L2 precision >=90%、recall >=80%，所有更正生效、无错误覆盖。原冻结结果独立保留；label-proposal.json 未经审定不能替代原分数。
7. 默认 1800 秒静默/300 秒扫描及适用专项（隔离、重复入队、撤回、故障重试）；按 tests/scenarios/README.md 全新执行 S01 15 轮，不拿定向追问代替整案。
8. 完整项目环境执行 python -m pytest tests -q。当前开发容器全仓收集缺依赖，见开发报告，需先补齐项目实际 AgentScope 源码和依赖，禁止用 stub 或删除断言规避。

## 结果交回

- 按 qa/templates/test-report-template.md 生成 qa/test-reports/REQ-MEM-001-test-report.md。
- 记录本 SHA、模型/Embedding 版本、数据库/服务配置（不含密钥）、题集和标注哈希、逐题轨迹、原始分子分母及未解决项。
- 测试代码在独立 QA 分支提交，关联本 REQ-ID，不改业务代码。
- 结论仅 PASS / FAIL / BLOCKED；FAIL 附唯一 BUG-ID、被测 SHA、复现步骤和日志。
- 将测试报告关联到 feature/REQ-MEM-001 的 PR。用户批准前禁止合并 main。

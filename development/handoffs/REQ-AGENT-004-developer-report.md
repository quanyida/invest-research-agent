# 开发交付报告 · 统一引用与逐轮参考来源

- [REQ-AGENT-004](../../requirements/active/REQ-AGENT-004.md) · [原始需求](../../docs/Answer-Eval/回答展示优化-v1.md) · DEV_DONE，待独立验收
- 分支 `feature/REQ-AGENT-004`，基线 `e643734614cc72d698d711f26a7ca618ae44589b`
- 开发 Commit SHA 为 `1ab3ecc8a45c9b60afae141cc4f4e54f674ba4e8`。用 `git diff e643734 1ab3ecc` 复核。后续提交仅登记 DEV_DONE 与本报告。

## 根因与实现

- A1–A7。网页原文只有 call 属性，提示词又用字段名示范数字引用。现在 EvidenceCollector 给每条网页原文单列真实标记，普通和深研共用外部事实规则。Guard 复用 packages 内的解析规则，先识别字段前缀，再核对当轮 ID，清除未知编号并计数，保留代码示例。Agent Eval 保持独立安装，在包内统一提取定稿标记，与前后端使用同一组样例。
- A8–A16、A20、A23。删除右侧 aside、卡片、分组、定位高亮、全局轮次缓存及手写 Markdown 解析器。前端本地加载 markdown-it 15.1.0，关闭原始 HTML 和图片，仅保留允许的标签和安全链接。按消息建立 URL 与引用 ID 映射。正文文本节点渲染胶囊，浮层按 ID 取摘要。按正文引用顺序优先排列，其余网页跟随，默认三条。无公开网页不展示来源。
- A17–A19。原先历史按消息查证据，重试空结果可能保留旧行。现在写入已有 payload 的 request_id，历史按当前成功请求过滤。无此字段的旧数据仅在未重试时展示。保留无证据时不删历史记录的存储契约。SSE 在增量、快照、证据到达及 done 时重用同一渲染器，重试清空旧状态，Guard 修复沿用 delta_reset。
- A21–A22。拆分工具不允许、权限不足和缺凭证，保留 HTTP 状态、参数及超时诊断。工具失败与成功空列表分开提示。无公开结果且存在错误或虚假引用时，对常见的虚假未命中说法局部纠正。未引入二次生成，执行状态和回答质量仍分离。

## 数据库与架构

没有表结构、服务边界或接口变更。回退代码可忽略新增的 JSON 字段。旧版在重试后无法提供同等隔离。浏览器需支持原生 Popover API。

## 测试情况

- 定向运行 `python -m pytest tests/test_answer_display.py -q -p no:cacheprovider`，7 项通过。含 Edge 浏览器对脚本化 SSE 分片、两种到达顺序、重试、定稿替换、展开隔离、危险内容、代码块与新标签页的检查。新标签页使用拦截的示例网址。
- A24。项目虚拟环境运行 `python -m pytest tests agent_eval -p no:cacheprovider --basetemp=.eval_data/req004-final -q --tb=short`，695 通过，1 条 Starlette 弃用警告。含 Agent Eval、记忆评测相关测试、工具执行与引用回归，未跑付费全量模型基准。两个自有 JS 脚本通过 node --check，git diff --check 通过。
- 真实端到端，2026-12-18 本地 Edge 使用独立测试账号。空闲时重启 API、Agent API、Worker 后，通过 /ui/ 询问宁德时代与宝马电池护照合作。17:53 Worker POST api.tavily.com/search 返回 HTTP 200，SSE 有 tool_start、5 次 evidence、tool_end、verify、done。Guard passed 为 true，cited_fact_ids 为 E1-3、E1-4、E1-1，normalized_citations 为 0。定稿 292 字符，表格中 4 个胶囊，3 条正文已引用，2 条检索参考。第二轮概念题来源为 0。新建会话后回到原会话及刷新，首轮正文 DOM 和来源链接序列均与实时完成时一致。字段前缀修复、限流、缺凭证、超时及异常重试由自动化样例验证，未在真实服务制造故障。

[实时页面](REQ-AGENT-004/live.png) · [胶囊浮层](REQ-AGENT-004/popup.png) · [全部来源](REQ-AGENT-004/expanded.png)

## 已知问题、风险与下一步

曾观测到模型未调用搜索却声称已检索。已补充调用要求及常见措辞测试，提示和局部规则仍无法保证任意表述都正确。编号合法也不能证明每条事实均受来源支持。截图轮次模型选用媒体报道，未遵循优先官网的偏好。网页未提供发布日期时留空。请 WorkBuddy 重点独立复测跨请求隔离、同题重生成、长流断线恢复和模型检索行为。原页面没有成功回答的复制或重新生成按钮，本次未增设，保留失败重试入口。

## 修改文件

开发提交无整文件删除。报告和状态登记单独提交。

| 类型 | 路径 |
| --- | --- |
| 修改 | `agent_eval/collectors.py` |
| 修改 | `agent_eval/investment_audit.py` |
| 修改 | `agent_eval/judge.py` |
| 修改 | `agent_eval/reference.py` |
| 新增 | `development/handoffs/REQ-AGENT-004/expanded.png` |
| 新增 | `development/handoffs/REQ-AGENT-004/live.png` |
| 新增 | `development/handoffs/REQ-AGENT-004/popup.png` |
| 新增 | `docs/Answer-Eval/回答展示优化-v1.md` |
| 修改 | `packages/citations.py` |
| 新增 | `requirements/active/REQ-AGENT-004.md` |
| 修改 | `requirements/backlog.md` |
| 修改 | `services/agent-service/agent_service/agents/answer_format.py` |
| 修改 | `services/agent-service/agent_service/agents/answer_guard.py` |
| 修改 | `services/agent-service/agent_service/agents/context.py` |
| 修改 | `services/agent-service/agent_service/agents/evidence_collector.py` |
| 修改 | `services/agent-service/agent_service/agents/verify.py` |
| 修改 | `services/agent-service/agent_service/infrastructure/events/persist.py` |
| 修改 | `services/agent-service/agent_service/skills/http.py` |
| 修改 | `services/api-service/api_service/api/routes/conversations.py` |
| 新增 | `static/assets/answer.js` |
| 修改 | `static/assets/app.css` |
| 修改 | `static/assets/app.js` |
| 新增 | `static/assets/markdown-it.LICENSE` |
| 新增 | `static/assets/markdown-it.min.js` |
| 修改 | `static/index.html` |
| 修改 | `static/login.html` |
| 新增 | `tests/citation_examples.json` |
| 新增 | `tests/test_answer_display.py` |
| 修改 | `tests/test_history_evidence_channel.py` |
| 修改 | `tests/test_http_skills.py` |
| 修改 | `tests/test_raw_citations.py` |
| 修改 | `tests/test_raw_passthrough.py` |
| 修改 | `tests/test_run_results.py` |

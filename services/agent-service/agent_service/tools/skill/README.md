# 工作流 Skill（REQ-AGENT-038）

启用金融数据中台及 `INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED=true` 时，按 AKShare
官方股票文档九页加载对应中文 Skill（不再加载两个重复的兼容金融工作流 Skill）。
其他独立业务 Skill 保留；动态能力未启用时，原兼容金融数据与文档工作流 Skill 不变。

- 仅名称、描述进入模型 System；AgentScope 2.0.12 LocalSkillLoader 在本地解析缓存
  SKILL.md，原生 `Skill` Tool 在 Loop 内按需返回正文。
- `read_financial_skill_reference(skill,reference)` 只接受当前 Run 已激活的
  9 类 Skill 和 `interface-index.md` / `data-guide.md` 固定名称，不接受路径。
- 激活 Skill 不注册任何数据接口；缺口调用 `discover_financial_tools`，下一轮看见实际
  独立 FunctionTool Schema。原有接口仍由官方搜索和锁定 Catalog 验证。
- 接口索引来自部署锁定目录，可运行 `python scripts/build_akshare_skill_indexes.py --check`。
- 如需添加其他本地 Skill，按原规则在 registry.yaml 声明含 SKILL.md 的目录。

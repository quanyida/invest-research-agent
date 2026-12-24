from agentscope.middleware import MiddlewareBase


class ToolGuidanceMiddleware(MiddlewareBase):
    """Append source-selection rules only for tools available to this run."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def on_system_prompt(self, agent, current_prompt: str) -> str:
        if "read" not in self.ctx.allowed_permissions or not self.ctx.allowed_tools:
            return current_prompt
        groups = agent.state.tool_context.activated_groups
        schemas = await agent.toolkit.get_tool_schemas(groups)
        names = {schema["function"]["name"] for schema in schemas} & set(self.ctx.allowed_tools)
        rules = []
        if "search_conversation_history" in names:
            rules.append("用户追问本会话的旧信息且近期消息不足时，用 search_conversation_history 定位；"
                         "区分用户观点、模型分析和模拟数据，不用公开检索覆盖题给信息。")
        if "search_conversation_messages" in names:
            rules.append("需要原话或分段摘要不足时，用 search_conversation_messages 回溯原始消息。")
        if "memory_search" in names:
            rules.append("memory_search 只用于长期偏好、用户原有记录等历史背景，不作为当前市场事实。")
        if "get_financial_facts" in names:
            rules.append("问公开 A 股的明确报告期和财务指标时，优先用 get_financial_facts 精确取数；"
                         "区分单季与累计。题给数据不被覆盖；缺失、冲突或用户指定财报时核对原始披露。")
        if "web_search" in names:
            rules.append("web_search 用于找公开披露原文、核实新闻、政策和行业事实。"
                         "优先原始发布方而非转载，核对发布日期。搜索摘要不足以确认数字时，不把它当原表；未查到不等于事实不存在。")
        if not rules:
            return current_prompt
        return current_prompt + "\n\n【取数与证据】\n- " + "\n- ".join(rules)

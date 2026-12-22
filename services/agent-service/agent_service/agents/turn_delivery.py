"""Keep the model's view of delivered text consistent with the streamed reply."""

from agentscope.message import AssistantMsg, HintBlock, UserMsg
from agentscope.middleware import MiddlewareBase

from agent_service.agents.time_budget import CAUTION_SECONDS
from agent_service.skills.http import source_fields


class TurnDeliveryMiddleware(MiddlewareBase):
    def __init__(self, ctx):
        self.ctx = ctx

    def _hint(self, tools, tool_choice):
        ctx = self.ctx
        budget = ctx.budget
        available = []
        if ("read" in ctx.allowed_permissions and getattr(tool_choice, "mode", None) != "none"
                and budget.remaining() > max(CAUTION_SECONDS, budget.convergence_seconds or 0)
                and (budget.max_tools is None or budget.tools_used < budget.max_tools)):
            for tool in tools:
                name = tool["function"]["name"]
                if (name in ctx.operations and name in ctx.allowed_tools
                        and source_fields(ctx.operations[name])["source_kind"] == "web"):
                    available.append(name)
        public = [r for r in ctx.collector.records if r.channel == "web"]
        if any(r.evidence and not r.evidence.get("empty_result") for r in public):
            state = "收到的是摘录。逐项核对用户指定的文件、期间和科目。转载时间不等于文件日期，不能以转述冒充原文。"
        elif public:
            state = "已尝试查询但没有可引用的材料，按工具实际状态区分失败与未命中。"
        else:
            state = "本轮尚未查询公开资料，没有可引用的公开证据。"
        if available:
            names = "、".join(available)
            if not public:
                return (
                    state + f"若任一子问要求核验或依赖外部事实，下一步只调用 {names}，先不写正文。"
                    "用原文语言、报告截止日和具体指标检索，已知官网时优先用 site: 限定发布方域名。"
                    "禁止联网、只需题设、纯概念或私人回忆不查公开资料。"
                )
            state += f"若关键原数或口径缺失，用 {names} 换检索词针对缺项补查，优先发布方。材料充分即停。"
        return state + (
            "定稿简洁完整。题设独立列算式和结果，不代入真实数据、不挂网页引用。算完才下结论，反算增减幅。"
            "实证只写摘录明示的原数及同口径推导，保留原表单位，紧跟对应引用。缺项说明原因，不推测填数。"
            "涉及财季，从新财年首月顺排列出各季月份；相减先列出所覆盖的全部季度，检查尚有几个未知项。"
        )

    async def on_model_call(self, agent, input_kwargs, next_handler):
        messages = list(input_kwargs["messages"])
        for i, msg in enumerate(messages):
            if msg.id == agent.state.reply_id and msg.has_content_blocks("tool_call"):
                # AgentScope retains earlier text in this reply after the UI resets it.
                # Edit only the outbound view, preserving tool pairs and agent state.
                blocks = [b for b in msg.content if b.type != "text"]
                messages[i] = msg.model_copy(update={"content": blocks})
                # Re-anchor short requests after long tool results, with user authority.
                question = self.ctx.run.question
                if len(question) <= 600:
                    messages.append(UserMsg(name="user", content=question))
                break
        hint = self._hint(input_kwargs["tools"], input_kwargs.get("tool_choice"))
        messages.append(AssistantMsg(name="execution", content=[HintBlock(hint=hint)]))
        return await next_handler(messages=messages)

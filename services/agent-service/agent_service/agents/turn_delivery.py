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
        public = [r for r in ctx.collector.records if r.channel == "web"]
        if any(r.evidence and not r.evidence.get("empty_result") for r in public):
            state = "收到的是网页摘录。逐项对照原文，转载时间不等于文件日期。缺少关键原数或口径须说明，不能以转述冒充已读原文。"
        elif public:
            state = "已尝试查询但没有可引用的材料，按工具实际状态区分失败与未命中。"
        else:
            state = "本轮尚未查询公开资料，没有可引用的公开证据。"
            names = [t["function"]["name"] for t in tools]
            available = [
                name for name in names if name in ctx.operations and name in ctx.allowed_tools
                and source_fields(ctx.operations[name])["source_kind"] == "web"
            ]
            if (available and "read" in ctx.allowed_permissions
                    and getattr(tool_choice, "mode", None) != "none"
                    and budget.remaining() > max(CAUTION_SECONDS, budget.convergence_seconds or 0)
                    and (budget.max_tools is None or budget.tools_used < budget.max_tools)):
                return (
                    state + "若用户要求查证、标出处或需要外部事实，立即直接调用函数 "
                    + "、".join(available) + "，优先用发布方原文标题和原语言检索。取证前不要写答案。"
                    "仅依题设、禁止联网、纯概念或私人回忆无需公开检索。"
                )
        return state + (
            "定稿完整回答原问题。题设和实证分开，先按题设独立列算式和结果，再给核验依据。题设不挂网页引用。"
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

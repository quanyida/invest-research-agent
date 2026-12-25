"""Keep the model's view of delivered text consistent with the streamed reply."""

from agentscope.message import AssistantMsg, HintBlock, UserMsg
from agentscope.middleware import MiddlewareBase

from agent_service.agents.time_budget import CAUTION_SECONDS
from agent_service.skills.aktools import TOOL_NAMES
from agent_service.skills.filing_pdf import TOOL_NAME as FILING_PDF_TOOL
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
                if name in ctx.allowed_tools and (name in TOOL_NAMES or name == FILING_PDF_TOOL or (
                    name in ctx.operations and source_fields(ctx.operations[name])["source_kind"] == "web"
                )):
                    available.append(name)
        public = [r for r in ctx.collector.records if r.channel == "web"]
        queries = {r.args_hash for r in public if r.evidence and not r.evidence.get("empty_result")}
        if queries:
            state = "收到的是摘录。逐项对齐主体、表头年份、行名、单季或累计、单位、文件版本及生效日。转载时间不等于文件日期。"
        elif public:
            state = "已尝试查询但没有可引用的材料，按工具实际状态区分失败与未命中。"
        else:
            state = "本轮尚未查询公开资料，没有可引用的公开证据。"
        if available:
            names = "、".join(available)
            if not public:
                state += f"若任一子问要求核验或依赖外部事实，下一步只调用 {names}，先不写正文。"
                state += "只给出文件名不等于给出了数据。即使是判断披露范围、解释原因或追问，也先查原文再推理。"
                if any("search_depth" in ctx.operations.get(n, {}).get("parameters", {}).get("properties", {}) for n in available):
                    state += "指定文件、精确数字优先 search_depth=advanced，查询写发布方、原文标题或表名、年份与指标，避免泛搜。"
                if budget.max_tools is None or budget.max_tools - budget.tools_used >= 2:
                    state += "多项财务指标按科目并行检索，同份报表也分开查，避免把不同科目挤进一条查询。"
                return state + (
                    "优先发布方，用原文语言、期间和具体指标，不预填猜测的数值或域名。"
                    "禁止联网、只需题设、纯概念或私人回忆不查公开资料。"
                )
            if len(queries) == 1:
                state += "现有摘录均来自单次查询。只返回标题、相关科目或异期数字时不能定稿。"
            state += f"若缺关键原数或口径，用 {names} 单独补查缺项，换检索词或去掉站点限制。材料充分即停。"
        return state + (
            "定稿简洁完整。题设独立列算式和结果，不代入真实数据、不挂网页引用。算完才下结论，反算增减幅。"
            "取数只列所问项，原数和单位后立即标对应的本轮编号。只引用确有该数和口径的原句或表行。"
            "禁止用约数补出精确尾数，禁止把网页标题当原文。证据不足只报告可证部分和缺口。"
            "按用户指定单位写最终结果，追问沿用上轮用户的对象、期间和单位，重新核实原数。比较给方向和差额，归因分开列核算贡献与因果限制。"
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

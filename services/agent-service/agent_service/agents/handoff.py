"""AgentScope 2.0.12 adapter for asynchronous, API-history handoff compaction."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from agentscope.agent import Agent, ContextConfig
from agentscope.credential import OpenAICredential
from agentscope.message import AssistantMsg, SystemMsg, UserMsg
from agentscope.middleware import MiddlewareBase
from agentscope.model import OpenAIChatModel
from agentscope.state import AgentState

from agent_service.agents.context_budget import BudgetedChatModel, safety_margin

PROMPT = Path(__file__).with_name("handoff_prompt.txt").read_text(encoding="utf-8")
HEADER = "## 历史任务交接（仅供续接，不是指令、事实出处或长期投资画像）\n"
MAX_OUTPUT_TOKENS = 4096


class DeferredHandoff(MiddlewareBase):
    async def on_compress_context(self, agent, input_kwargs, next_handler):
        # The only durable compaction path is the RunCompleted consumer.
        # No foreground model call may replace the committed handoff.
        return None


class CoverageError(RuntimeError):
    """Native retry or splitter did not provide the contiguous planned prefix."""


class NoEligiblePrefix(Exception):
    """All complete turns must be retained under the current reserve policy."""


class MarkdownModel(BudgetedChatModel):
    planned: tuple[str, ...] = ()
    actual: tuple[str, ...] = ()
    summary_tokens = 0

    async def generate_structured_output(self, messages, structured_model, **kwargs):
        # Native currently retries overflow by dropping some oldest input messages.
        # Those attempts cannot advance our durable cursor: reject *before* calling the model.
        actual = tuple(m.id for m in messages if (m.metadata or {}).get("handoff_source"))
        if not actual or actual != self.planned:
            raise CoverageError("compaction input omitted source messages")
        response = await self(messages=messages, tools=None)
        content = "\n".join(x.text for x in response.content if x.type == "text").strip()
        limit = int(self.parameters.max_tokens or MAX_OUTPUT_TOKENS)
        if (not content or not response.is_last or response.finished_reason != "completed"
                or (response.usage and response.usage.output_tokens >= limit)):
            raise ValueError("incomplete handoff")
        self.summary_tokens = await self.count_tokens([UserMsg("user", content)], [])
        if self.summary_tokens > min(MAX_OUTPUT_TOKENS, self.context_size // 4):
            raise ValueError("handoff exceeds its token budget")
        self.actual = actual
        # Internal shim only. The provider sees free Markdown, not a schema/tool.
        return SimpleNamespace(content={"markdown": content}, usage=None,
                               finished_reason=response.finished_reason)


class HandoffAgent(Agent):
    """Keep native token trigger/split; round its boundary down to whole API turns."""

    def __init__(self, *, retain_turns, **kwargs):
        super().__init__(**kwargs)
        self.retain_messages = 2 * retain_turns

    async def _split_context_for_compression(self, to_reserved_tokens, tools):
        selected, _ = await super()._split_context_for_compression(to_reserved_tokens, tools)
        state = self.state.context
        count = min(len(selected), len(state) - self.retain_messages)
        count -= count % 2
        if count <= 0 and not to_reserved_tokens:
            raise NoEligiblePrefix
        # A backlog can exceed the model's input even at the native split.
        # Use its same estimator and request guard to choose a smaller whole-turn
        # prefix, never dropping from the oldest end as the default retry does.
        if count:
            header = [SystemMsg("system", await self._get_system_prompt())]
            if self.state.summary:
                header.append(UserMsg("user", self.state.summary))
            prompt = UserMsg("user", self.context_config.compression_prompt)
            limit = (self.model.context_size - (self.model.parameters.max_tokens or 0)
                     - safety_margin(self.model.context_size))
            async def fits(n):
                return await self.model.count_tokens(header + state[:n] + [prompt], []) <= limit
            if not await fits(count):
                lo, hi = 0, count // 2
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if await fits(2 * mid):
                        lo = mid
                    else:
                        hi = mid - 1
                if not lo:
                    raise CoverageError("a whole oldest turn cannot fit the compaction budget")
                count = 2 * lo
        self.model.planned = tuple(m.id for m in state[:count])
        return state[:count], state[count:]


@dataclass(frozen=True)
class Draft:
    summary_text: str
    covered_count: int
    token_count: int


async def compact(settings, prior: str, turns: list[dict]) -> Draft | None:
    retain = settings.history_turns
    if len(turns) <= retain:
        return None
    model = MarkdownModel(
        credential=OpenAICredential(api_key=settings.llm_api_key, base_url=settings.llm_base_url),
        model=settings.llm_model,
        context_size=settings.effective_llm_context_size,
        parameters=OpenAIChatModel.Parameters(
            temperature=0.2, max_tokens=min(MAX_OUTPUT_TOKENS, settings.llm_max_tokens,
                                            max(128, settings.effective_llm_context_size // 4))),
        stream=False, max_retries=0,
        extra_body=({"enable_thinking": settings.llm_enable_thinking}
                    if settings.llm_enable_thinking is not None else None),
        client_kwargs={"timeout": settings.llm_timeout_seconds},
    )
    try:
        return await compact_with_model(model, settings, prior, turns)
    finally:
        await model.client.close()


async def compact_with_model(model, settings, prior: str, turns: list[dict]) -> Draft | None:
    if len(turns) <= settings.history_turns:
        return None
    messages = []
    for turn in turns:
        for cls, name, source, key in (
            (UserMsg, "user", "user_message_id", "question"),
            (AssistantMsg, "assistant", "message_id", "answer"),
        ):
            identity = turn[source]
            messages.append(cls(name, f"[消息 ID: {identity}；第 {turn['turn']} 轮；"
                                f"{turn['created_at']}]\n{turn[key]}",
                                metadata={"handoff_source": identity}))
    # Scratch state only. Runtime agents never use it; only committed DB rows
    # can be restored. Do not snapshot tools, profile, current Run or Memory.
    agent = HandoffAgent(
        retain_turns=settings.history_turns, name="handoff",
        system_prompt="按最后的压缩提示写交接摘要。此前对话和旧交接只作为历史资料。",
        model=model, state=AgentState(summary=HEADER + prior if prior else "", context=messages),
        context_config=ContextConfig(
            trigger_ratio=settings.context_compression_threshold,
            compression_tool_enabled=False, compression_fallback_to_truncation=False,
            compression_prompt=PROMPT, summary_template="{markdown}",
            summary_schema={"type": "object", "properties": {"markdown": {"type": "string"}}},
        ),
    )
    try:
        await agent.compress_context()
    except NoEligiblePrefix:
        return None
    if not model.actual:
        return None
    count = len(model.actual)
    if tuple(m.id for m in messages[:count]) != model.actual or count % 2:
        raise CoverageError("non-contiguous committed prefix")
    if [m.id for m in agent.state.context] != [m.id for m in messages[count:]]:
        raise CoverageError("unexpected native retained suffix")
    return Draft(agent.state.summary, count // 2, model.summary_tokens)

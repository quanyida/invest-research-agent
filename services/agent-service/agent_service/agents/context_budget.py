"""Use one AgentScope estimator for compaction and the final request guard."""
from __future__ import annotations

from math import ceil
from typing import Any

from agentscope.model import OpenAIChatModel


class ContextBudgetExceeded(RuntimeError):
    """The estimated input plus reserved output exceeds our window."""


def safety_margin(window: int) -> int:
    return max(128, window // 50)


class BudgetedChatModel(OpenAIChatModel):
    """Check requests, including AgentScope structured-summary requests."""

    async def count_tokens(self, messages, tools):
        estimate = await super().count_tokens(messages, tools)
        # AgentScope counts text, thinking, schemas, tool results, and media.
        # Allow additionally for message framing, tool names, and call IDs.
        blocks = sum(len(message.get_content_blocks()) for message in messages)
        return estimate + 32 + 6 * len(messages) + 8 * blocks + 8 * len(tools or ())

    async def _call_api(self, model_name, messages, tools=None, tool_choice=None, **kwargs: Any):
        reserve = self.parameters.max_tokens or 0
        extra = kwargs.get("extra_body", self.extra_body) or {}
        for source in (kwargs, extra):
            for key in ("max_tokens", "max_completion_tokens"):
                value = source.get(key)
                if isinstance(value, int):
                    reserve = max(reserve, value)
        estimate = await self.count_tokens(messages, tools)
        # Compatible gateways need not expose their exact tokenizer.
        margin = safety_margin(self.context_size)
        if estimate + reserve + margin > self.context_size:
            raise ContextBudgetExceeded(
                f"Estimated context exceeds budget: input={estimate}, output_reserve={reserve}, "
                f"safety_margin={margin}, window={self.context_size}."
            )
        return await super()._call_api(model_name, messages, tools, tool_choice, **kwargs)


def tool_result_budget(configured: int, window: int, threshold: float, output: int) -> int:
    """Bound each result; the final request guard also covers parallel results."""
    headroom = window - ceil(window * threshold) - output - safety_margin(window)
    return min(max(128, configured), max(128, headroom))

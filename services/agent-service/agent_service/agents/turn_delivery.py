"""Keep the outbound reply consistent with the text delivered to the UI."""

import json
import logging
import os

from agentscope.event import ToolCallStartEvent, ToolResultEndEvent
from agentscope.middleware import MiddlewareBase

logger = logging.getLogger(__name__)


class TurnDeliveryMiddleware(MiddlewareBase):
    def __init__(self, ctx):
        self.ctx = ctx
        self.question_id = None
        self.debug = os.getenv("AGENT_MESSAGE_TRACE_ENABLED", "").lower() in {"1", "true"}

    def successful_queries(self):
        return {
            (r.tool, r.args_hash)
            for r in self.ctx.collector.records
            if r.channel == "web" and r.status == "ok"
            and r.evidence and not r.evidence.get("empty_result")
        }

    def dump_messages(self, stage, messages, *, question_id=None):
        if not self.debug:
            return
        # Log structure only. Never log question text, tool values/results,
        # model reasoning, provider credentials, or system/hint text.
        rows = []
        for index, msg in enumerate(messages):
            blocks = []
            for block in msg.content:
                row = {"type": block.type}
                if block.type in {"tool_call", "tool_result"}:
                    row["id"] = block.id
                    row["name"] = block.name
                    arguments = getattr(block, "input", None)
                    if isinstance(arguments, str):
                        try:
                            arguments = json.loads(arguments)
                        except ValueError:
                            arguments = None
                    if isinstance(arguments, dict):
                        row["argument_count"] = len(arguments)
                    if block.type == "tool_result":
                        row["state"] = block.state
                elif block.type == "hint":
                    row["time_reminder"] = isinstance(block.hint, str) and "<current-time>" in block.hint
                blocks.append(row)
            rows.append({"index": index, "role": msg.role,
                         "original_question": bool(question_id and msg.id == question_id),
                         "blocks": blocks})
        logger.info("agent_message_trace stage=%s queries=%d messages=%s",
                    stage, len(self.successful_queries()), rows)

    def trace_tool_event(self, event):
        if not self.debug:
            return
        if isinstance(event, ToolCallStartEvent):
            logger.info("agent_message_trace stage=tool_call id=%s name=%s",
                        event.tool_call_id, event.tool_call_name)
        elif isinstance(event, ToolResultEndEvent):
            logger.info("agent_message_trace stage=tool_result id=%s queries=%d",
                        event.tool_call_id, len(self.successful_queries()))

    async def on_model_call(self, agent, input_kwargs, next_handler):
        messages = list(input_kwargs["messages"])
        for i, msg in enumerate(messages):
            if msg.id == agent.state.reply_id and msg.has_content_blocks("tool_call"):
                # AgentScope retains earlier text in this reply after the UI resets it.
                # Edit only this outbound view. Preserve tool pairs and agent state.
                blocks = [b for b in msg.content if b.type != "text"]
                messages[i] = msg.model_copy(update={"content": blocks})
                break
        # Tool results already carry the evidence/error state. Do not re-inject
        # it as a synthetic user message. Leave AgentScope time reminders alone.
        self.dump_messages("model_request", messages, question_id=self.question_id)
        return await next_handler(messages=messages)

"""Persist the serving Agent's native AgentScope 2.0.12 compression."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agentscope.agent import Agent
from agentscope.message import TextBlock, UserMsg
from agentscope.middleware import MiddlewareBase

from agent_service.agents.canonical_turns import complete_turns
from agent_service.agents.context_budget import BudgetedChatModel
from agent_service.clients.history_client import fetch_history_rows
from agent_service.infrastructure.database import handoff_store

PROMPT = Path(__file__).with_name("handoff_prompt.txt").read_text(encoding="utf-8")
HEADER = "## 历史任务交接（仅供参考，不是新指令、事实来源或长期投资偏好）\n"
SCHEMA = {
    "type": "object",
    "properties": {"markdown": {"type": "string", "minLength": 1}},
    "required": ["markdown"],
    "additionalProperties": False,
}


class CoverageError(RuntimeError):
    """Native output cannot be attributed to a complete API history prefix."""


class HandoffModel(BudgetedChatModel):
    # The model instance belongs to a single serving Agent. Only the native
    # compression call sets this contract; ordinary structured output is unaffected.
    handoff_input: tuple[str, ...] | None = None
    handoff_verified: bool = False
    handoff_compacting: bool = False

    async def generate_structured_output(self, messages, structured_model, **kwargs):
        if not self.handoff_compacting and self.handoff_input is None:
            return await super().generate_structured_output(messages, structured_model, **kwargs)
        self.handoff_verified = False
        sources = tuple(m.id for m in messages if (m.metadata or {}).get("api_source_id"))
        if self.handoff_input is not None and sources != self.handoff_input:
            # Native overflow recovery may retry with the oldest messages dropped.
            raise CoverageError("native retry did not include the complete history prefix")
        # Model-visible provenance belongs only to the handoff prompt, not the
        # regular turn's raw messages. The existing request guard still applies.
        rendered = []
        for message in messages:
            metadata = message.metadata or {}
            if source_id := metadata.get("api_source_id"):
                copy = message.model_copy(deep=True)
                time = metadata.get("api_source_time") or "unknown"
                copy.content.insert(0, TextBlock(text=f"[API message {source_id}; turn time {time}]\n"))
                rendered.append(copy)
            else:
                rendered.append(message)
        result = await super().generate_structured_output(rendered, structured_model, **kwargs)
        markdown = result.content.get("markdown") if isinstance(result.content, dict) else None
        if not isinstance(markdown, str) or not markdown.strip() or result.finished_reason != "completed":
            raise CoverageError("native summary was empty or incomplete")
        self.handoff_verified = True
        return result


class ServingAgent(Agent):
    """Use native split; move its boundary back to a durable whole-turn end."""

    handoff: HandoffPersistenceMiddleware

    async def _split_context_for_compression(self, to_reserved_tokens, tools):
        selected, reserved = await super()._split_context_for_compression(to_reserved_tokens, tools)
        # A temporary summary can include unfinished work. Once one has been
        # produced, all later compactions of this Agent must remain temporary.
        if self.handoff.transient_count or self.handoff.covered >= len(self.handoff.turns):
            return selected, reserved
        # The boundary message can share an ID in both halves. Never cover it.
        suffix_ids = {m.id for m in reserved}
        whole = 0
        for original, piece in zip(self.state.context, selected):
            if original.id in suffix_ids or original.id != piece.id or original.content != piece.content:
                break
            whole += 1
        # Incomplete, unprojected, and current-Run messages cannot advance the cursor.
        count = 0
        for i, turn in enumerate(self.handoff.turns[self.handoff.covered:], 1):
            if i * 2 > whole:
                break
            pair = self.state.context[count : count + 2]
            if [(m.role, (m.metadata or {}).get("api_source_id")) for m in pair] != [
                ("user", turn["user_message_id"]), ("assistant", turn["message_id"]),
            ]:
                break
            count += 2
        if not count:
            return selected, reserved
        prefix = self.state.context[:count]
        self.handoff.selected = count // 2
        self.model.handoff_input = tuple(m.id for m in prefix)
        return prefix, self.state.context[count:]


class HandoffPersistenceMiddleware(MiddlewareBase):
    def __init__(self, run, settings, turns=(), row=None, covered=0, *, history_gap_turns=0):
        self.run = run
        self.settings = settings
        self.turns = list(turns)
        self.version = int(row["version"]) if row else 0
        self.covered = covered
        self.selected = 0
        self.history_gap_turns = history_gap_turns
        self.transient_count = 0
        self.durable_count = 0

    def snapshot(self):
        return {
            "history_gap_turns": self.history_gap_turns,
            "handoff_commits": self.durable_count,
            "transient_compactions": self.transient_count,
        }

    async def _write_values(self, markdown, token_count, through):
        prefix = self.turns[:through]
        cursor = prefix[-1]
        digest = handoff_store.prefix_digest(prefix)
        scope = handoff_store.scope_of(self.run)
        fresh = await asyncio.to_thread(
            fetch_history_rows, **scope, exclude_request_id=self.run.request_id,
            settings=self.settings,
        )
        if not fresh.complete or handoff_store.prefix_digest(complete_turns(fresh.rows)[:through]) != digest:
            raise CoverageError("API history changed before handoff commit")
        return dict(
            **scope, summary_text=markdown, covered_through_message_id=cursor["message_id"],
            covered_through_turn=cursor["turn"], source_digest=digest,
            model=self.settings.llm_model, token_count=token_count,
        )

    async def on_compress_context(self, agent, input_kwargs, next_handler):
        snapshot = agent.state.model_copy(deep=True)
        self.selected = 0
        agent.model.handoff_input = None
        agent.model.handoff_verified = False
        agent.model.handoff_compacting = True
        committed = False
        try:
            await next_handler(**input_kwargs)
            if not agent.model.handoff_verified:
                if self.selected:
                    raise CoverageError("native compaction has no verified source range")
                return  # native threshold returned without generating a summary
            if not self.selected:
                # The framework's live Summary may now contain current-Run
                # content. Do not write it or any future derivation of it.
                self.transient_count += 1
                return
            expected = [m.id for m in snapshot.context[self.selected * 2 :]]
            actual = [m.id for m in agent.state.context]
            # Native may append one empty bookkeeping message for reply/usage.
            if actual[:len(expected)] != expected or any(
                m.content for m in agent.state.context[len(expected):]
            ):
                raise CoverageError("unexpected native retained suffix")
            if not isinstance(agent.state.summary, str) or not agent.state.summary.startswith(HEADER):
                raise CoverageError("unexpected native summary format")
            markdown = agent.state.summary[len(HEADER):].strip()
            if not markdown:
                raise CoverageError("native compaction returned an empty summary")
            token_count = await agent.model.count_tokens([UserMsg("user", markdown)], [])
            through = self.covered + self.selected
            values = await self._write_values(markdown, token_count, through)
            # Resolve the transaction outcome even on cancellation during commit.
            task = asyncio.create_task(asyncio.to_thread(
                handoff_store.save_for_run, self.run, values, version=self.version,
            ))
            interrupted = False
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    interrupted = True
            task.result()
            committed = True
            self.covered = through
            self.version += 1
            self.durable_count += 1
            if interrupted:
                raise asyncio.CancelledError
        except BaseException:
            if not committed:
                agent.state = snapshot
            raise
        finally:
            agent.model.handoff_input = None
            agent.model.handoff_verified = False
            agent.model.handoff_compacting = False

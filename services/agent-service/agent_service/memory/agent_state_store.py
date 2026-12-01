from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from agentscope.state import AgentState

from agent_service.agents.verify import strip_citations
from agent_service.memory.history_context import summary_covered_turn
from agent_service.core.config import Settings
from agent_service.infrastructure.database.session import agent_tenant_scope as tenant_scope

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

class AgentStateTooLarge(RuntimeError):
    def __init__(self, size_bytes: int) -> None:
        super().__init__(f"agent state too large: {size_bytes} bytes")
        self.size_bytes = size_bytes

TRUNCATED_MARKER = "Some earlier messages were truncated"

def compact_agent_state(state: AgentState) -> int:
    """Keep only conversational text in the persisted AgentState.

    Tool observations are valid for the turn that fetched them and are already
    stored in the evidence table. Keeping raw tool payloads in the saved state
    makes the next turn hit the context compression threshold, which can drop
    the previous answer and break follow-up questions such as "上面的...".
    """
    released = 0
    kept_messages: list[Any] = []
    for msg in state.context:
        kept_blocks = []
        for block in msg.content:
            if block.type in {"tool_call", "tool_result", "thinking", "hint"}:
                released += 1
                continue
            if block.type == "text" and msg.role == "assistant":
                cleaned = strip_citations(getattr(block, "text", ""))
                if cleaned != getattr(block, "text", ""):
                    block.text = cleaned
                if not cleaned.strip():
                    released += 1
                    continue
            kept_blocks.append(block)
        if not kept_blocks:
            continue
        msg.content = kept_blocks
        kept_messages.append(msg)
    state.context = kept_messages
    summary = state.summary
    if isinstance(summary, str):
        state.summary = strip_citations(summary)
    elif isinstance(summary, list):
        for block in summary:
            if getattr(block, "type", "") == "text":
                block.text = strip_citations(getattr(block, "text", ""))
    return released

def state_was_truncated(state: AgentState) -> bool:
    """Whether the saved state carries AgentScope's fallback truncation marker."""
    summary = state.summary
    if isinstance(summary, str):
        text = summary
    else:
        text = " ".join(
            block.text
            for block in summary
            if getattr(block, "type", "") == "text"
        )
    return TRUNCATED_MARKER in text

_UPSERT_STATE_SQL = (
    "insert into conversation_memories "
    "  (conversation_id, tenant_id, user_id, agent_state, "
    "   agent_state_version, agent_state_updated_at, "
    "   last_processed_message_id, updated_at) "
    "values (:id, :tenant_id, :user_id, cast(:state as jsonb), "
    "        :next_version, now(), :processed_message_id, now()) "
    "on conflict (conversation_id) do update "
    "  set agent_state = excluded.agent_state, "
    "      agent_state_version = conversation_memories.agent_state_version + 1, "
    "      agent_state_updated_at = now(), "
    "      last_processed_message_id = coalesce("
    "          excluded.last_processed_message_id,"
    "          conversation_memories.last_processed_message_id"
    "      ), "
    "      updated_at = now() "
    "  where conversation_memories.agent_state_version = :version"
)


def save_state_in_session(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: dict[str, Any],
    expected_version: int,
    *,
    processed_message_id: uuid.UUID | None = None,
) -> bool:
    """Write AgentState with an optimistic version check.

    Callers that already hold a transaction (``persist_turn``) reuse this so the
    state write commits together with the turn. Returns False on a version
    conflict so the caller can report ``agent_state_conflict``.

    ``processed_message_id`` 记录本轮已并入记忆的助手消息，作为重建/对账
    的游标；重复执行同一轮不会把旧游标改回去（coalesce 保留新值）。
    """
    result = db.execute(
        text(_UPSERT_STATE_SQL),
        {
            "id": str(conversation_id),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
            "state": json.dumps(payload, ensure_ascii=False),
            "next_version": int(expected_version) + 1,
            "version": int(expected_version),
            "processed_message_id": (
                str(processed_message_id)
                if processed_message_id is not None
                else None
            ),
        },
    )
    return int(result.rowcount or 0) == 1


def mark_dirty_in_session(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    reason: str,
) -> bool:
    """Mark a conversation memory DIRTY using the caller's transaction.

    Bumping ``agent_state_version`` fences in-flight AgentState saves; bumping
    ``memory_epoch`` in the same transaction fences structured-memory writes.
    The epoch advances whenever a row exists, including already-DIRTY or
    unreadable rows, so a Worker holding the previous epoch cannot write items
    back. When no row exists yet, a DIRTY tombstone is created so an in-flight
    first turn cannot create the row afterwards with the old epoch (0) and slip
    past the fence. DB errors propagate so the caller can roll back the
    invalidation atomically.
    """
    row = db.execute(
        text(
            "select agent_state, agent_state_version "
            "from conversation_memories "
            "where conversation_id = :id for update"
        ),
        {"id": str(conversation_id)},
    ).mappings().first()
    if not row:
        state = AgentState(session_id=str(conversation_id))
        mark_memory_dirty(state, reason)
        tombstone = {
            "schema_version": SCHEMA_VERSION,
            "state": state.model_dump(mode="json"),
        }
        if not save_state_in_session(
            db, tenant_id, user_id, conversation_id, tombstone, 0
        ):
            return False
    else:
        version = int(row.get("agent_state_version") or 0)
        payload = row.get("agent_state") or {}
        state: AgentState | None = None
        if (
            isinstance(payload, dict)
            and payload
            and int(payload.get("schema_version") or 0) == SCHEMA_VERSION
        ):
            raw_state = payload.get("state")
            if isinstance(raw_state, dict) and raw_state:
                try:
                    state = AgentState.model_validate(raw_state)
                except Exception:
                    logger.exception(
                        "agent state validate failed during invalidation for %s",
                        conversation_id,
                    )
        if state is not None and memory_status(state) != MEMORY_DIRTY:
            mark_memory_dirty(state, reason)
            new_payload = {
                "schema_version": SCHEMA_VERSION,
                "state": state.model_dump(mode="json"),
            }
            saved = save_state_in_session(
                db,
                tenant_id,
                user_id,
                conversation_id,
                new_payload,
                version,
            )
            if not saved:
                return False
    # Advance the fence even when the state was already DIRTY or unreadable:
    # an in-flight Worker holding the previous epoch must not write items back.
    db.execute(
        text(
            "update conversation_memories"
            "   set memory_epoch = memory_epoch + 1"
            " where conversation_id = :id"
        ),
        {"id": str(conversation_id)},
    )
    return True
class AgentStateStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.max_bytes = max(16, int(settings.agent_state_max_kb)) * 1024

    def load(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
    ) -> tuple[AgentState | None, int, int]:
        """Load AgentState, its optimistic-lock version, and the memory epoch.

        The epoch is returned even when the state is unusable so the caller can
        distinguish a missing row (epoch 0, first turn) from an unreadable or
        invalidated row (epoch -1, fail closed for structured-memory writes).
        """
        try:
            with tenant_scope(tenant_id, user_id) as db:
                row = db.execute(
                    text(
                        "select agent_state, agent_state_version, memory_epoch "
                        "from conversation_memories where conversation_id = :id"
                    ),
                    {"id": str(conversation_id)},
                ).mappings().first()
        except Exception:
            logger.exception("agent state load failed for conversation %s", conversation_id)
            return None, 0, -1
        if not row:
            return None, 0, 0
        version = int(row.get("agent_state_version") or 0)
        epoch = int(row.get("memory_epoch") or 0)
        payload = row.get("agent_state") or {}
        if not isinstance(payload, dict) or not payload:
            return None, version, -1
        if int(payload.get("schema_version") or 0) != SCHEMA_VERSION:
            logger.warning("agent state schema mismatch for conversation %s", conversation_id)
            return None, version, -1
        raw_state = payload.get("state")
        if not isinstance(raw_state, dict) or not raw_state:
            return None, version, -1
        try:
            state = AgentState.model_validate(raw_state)
        except Exception:
            logger.exception("agent state validate failed for conversation %s", conversation_id)
            return None, version, -1
        state.session_id = str(conversation_id)
        return state, version, epoch
    def serialize(self, state: AgentState) -> dict[str, Any]:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "state": state.model_dump(mode="json"),
        }
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if size > self.max_bytes:
            raise AgentStateTooLarge(size)
        return payload

    def save(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        payload: dict[str, Any],
        expected_version: int,
    ) -> bool:
        try:
            with tenant_scope(tenant_id, user_id) as db:
                return save_state_in_session(
                    db,
                    tenant_id,
                    user_id,
                    conversation_id,
                    payload,
                    expected_version,
                )
        except Exception:
            logger.exception("agent state save failed for conversation %s", conversation_id)
            return False

    def mark_dirty(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        reason: str,
    ) -> bool:
        """Compatibility wrapper that owns its own transaction."""
        try:
            with tenant_scope(tenant_id, user_id) as db:
                return mark_dirty_in_session(
                    db,
                    tenant_id,
                    user_id,
                    conversation_id,
                    reason,
                )
        except Exception:
            logger.exception(
                "agent state invalidation failed for conversation %s",
                conversation_id,
            )
            return False
TURNS_KEY = "agent_state_saved_turns"
BASE_TURN_KEY = "agent_state_base_turn"
TRACKING_KEY = "agent_state_turn_tracking"
GAP_KEY = "agent_state_gap_turns"
REBUILD_PENDING_KEY = "agent_state_rebuild_pending"
SUMMARY_THROUGH_KEY = "agent_state_summary_through_turn"
SUMMARY_FAILED_KEY = "agent_state_summary_failed_turns"
SUMMARY_ERROR_KEY = "agent_state_summary_last_error"
# Safety bound for out-of-order turns above the contiguous cursor. Sequential
# turns advance the cursor and leave this list empty; a large backlog means an
# unresolved gap already exists and a rebuild is the correct recovery.
TRACK_BACKLOG_LIMIT = 1000

MEMORY_STATUS_KEY = "agent_memory_status"
MEMORY_REASON_KEY = "agent_memory_status_reason"
MEMORY_ACTIVE = "ACTIVE"
MEMORY_DIRTY = "DIRTY"
MEMORY_REBUILDING = "REBUILDING"
MEMORY_DEGRADED = "DEGRADED"
MEMORY_FAILED = "FAILED"
MEMORY_STATUSES = {
    MEMORY_ACTIVE,
    MEMORY_DIRTY,
    MEMORY_REBUILDING,
    MEMORY_DEGRADED,
    MEMORY_FAILED,
}

def memory_status(state: AgentState) -> str:
    """Return the memory usability state; legacy states without it are ACTIVE."""
    value = str(state.middle_context.get(MEMORY_STATUS_KEY) or "").strip().upper()
    return value if value in MEMORY_STATUSES else MEMORY_ACTIVE

def memory_usable(state: AgentState) -> bool:
    return memory_status(state) == MEMORY_ACTIVE

def set_memory_status(
    state: AgentState,
    status: str,
    *,
    reason: str | None = None,
) -> str:
    value = str(status or "").strip().upper()
    if value not in MEMORY_STATUSES:
        raise ValueError(f"unknown memory status: {status!r}")
    state.middle_context[MEMORY_STATUS_KEY] = value
    if value == MEMORY_ACTIVE:
        state.middle_context.pop(MEMORY_REASON_KEY, None)
    elif reason:
        state.middle_context[MEMORY_REASON_KEY] = str(reason)[:200]
    return value

def mark_memory_dirty(state: AgentState, reason: str) -> str:
    return set_memory_status(state, MEMORY_DIRTY, reason=reason)

def _saved_turns(context: dict[str, Any]) -> set[int]:
    saved: set[int] = set()
    for value in context.get(TURNS_KEY) or []:
        try:
            saved.add(int(value))
        except (TypeError, ValueError):
            continue
    return saved

def _base_turn(context: dict[str, Any]) -> int:
    try:
        return max(0, int(context.get(BASE_TURN_KEY) or 0))
    except (TypeError, ValueError):
        return 0

def _compact_tracking(context: dict[str, Any]) -> None:
    """Advance the contiguous coverage cursor over saved turns.

    Older AgentStates kept a fixed-size list of turn ids and never advanced the
    base cursor, so pruning eventually made covered turns look missing. Here the
    base cursor always moves over the uninterrupted prefix and the list only
    holds out-of-order turns above an unresolved gap.

    If that backlog grows beyond ``TRACK_BACKLOG_LIMIT`` the oldest entries are
    dropped. They stay above the cursor, so gap detection still treats them as
    uncovered (conservative) instead of silently claiming coverage.
    """
    base = _base_turn(context)
    saved = {turn for turn in _saved_turns(context) if turn > base}
    while base + 1 in saved:
        base += 1
        saved.discard(base)
    if len(saved) > TRACK_BACKLOG_LIMIT:
        saved = set(sorted(saved)[-TRACK_BACKLOG_LIMIT:])
    context[BASE_TURN_KEY] = base
    context[TURNS_KEY] = sorted(saved)

def ensure_turn_marks(state: AgentState, turn: int) -> None:
    """Initialize turn tracking for states saved before this feature existed.

    Legacy states have no record of which turns were written, so we assume all
    prior turns are covered and only track gaps from this turn onward. States
    written by the previous tracking implementation are compacted here so their
    old fixed-size list does not turn into phantom gaps.
    """
    context = state.middle_context
    if not context.get(TRACKING_KEY):
        context[TRACKING_KEY] = True
        context[BASE_TURN_KEY] = max(0, int(turn) - 1)
        context[TURNS_KEY] = []
        context[GAP_KEY] = []
        return
    _compact_tracking(context)

def reset_turn_marks(state: AgentState, turn: int) -> None:
    """Mark every turn before ``turn`` as covered by a complete rebuild.

    Callers must only use this after the history export and every early-turn
    summary succeeded. Partial rebuilds must call ``mark_rebuild_pending``.
    """
    context = state.middle_context
    context[TRACKING_KEY] = True
    context[BASE_TURN_KEY] = max(0, int(turn) - 1)
    context[TURNS_KEY] = []
    context[GAP_KEY] = []
    context.pop(REBUILD_PENDING_KEY, None)

def mark_rebuild_pending(state: AgentState, turn: int) -> None:
    """Remember that a rebuild failed so the next turn retries it.

    The turn must not claim earlier turns are covered: reset the coverage base
    to 0 so a gap is still detected, and keep an explicit marker that forces a
    rebuild even before ``GAP_REBUILD_TURNS`` is reached.
    """
    context = state.middle_context
    context[TRACKING_KEY] = True
    context[BASE_TURN_KEY] = 0
    context[TURNS_KEY] = []
    context[GAP_KEY] = []
    context[REBUILD_PENDING_KEY] = True

def rebuild_pending(state: AgentState) -> bool:
    return bool(state.middle_context.get(REBUILD_PENDING_KEY))

def record_saved_turn(state: AgentState, turn: int) -> None:
    context = state.middle_context
    if not context.get(TRACKING_KEY):
        ensure_turn_marks(state, turn)
    else:
        _compact_tracking(context)
    saved = _saved_turns(context)
    saved.add(int(turn))
    context[TURNS_KEY] = sorted(saved)
    _compact_tracking(context)

def detect_gap(state: AgentState, turn: int) -> list[int]:
    """Return the turns between the coverage base and this turn that were never saved."""
    context = state.middle_context
    if not context.get(TRACKING_KEY):
        return []
    _compact_tracking(context)
    base = _base_turn(context)
    saved = _saved_turns(context)
    return [item for item in range(base + 1, max(base + 1, int(turn))) if item not in saved]

def covered_through(state: AgentState) -> int:
    """Last turn guaranteed to be covered by a contiguous memory cursor."""
    return _base_turn(state.middle_context)

def mark_gap(state: AgentState, gap_turns: list[int]) -> None:
    state.middle_context[GAP_KEY] = [int(item) for item in gap_turns]

def state_summary_text(state: AgentState) -> str:
    summary = state.summary
    if isinstance(summary, str):
        return summary
    return "\n".join(
        str(getattr(block, "text", "") or "")
        for block in summary or []
        if getattr(block, "type", "") == "text"
    ).strip()


def summary_through(state: AgentState) -> int:
    """Last turn covered by the rolling summary cursor."""
    try:
        return max(0, int(state.middle_context.get(SUMMARY_THROUGH_KEY) or 0))
    except (TypeError, ValueError):
        return 0


def set_summary_through(state: AgentState, turn: int) -> int:
    """Advance the rolling summary cursor; it never moves backwards."""
    value = max(0, int(turn))
    current = summary_through(state)
    if value > current:
        state.middle_context[SUMMARY_THROUGH_KEY] = value
        return value
    state.middle_context[SUMMARY_THROUGH_KEY] = current
    return current


def ensure_summary_cursor(
    state: AgentState,
    current_turn: int = 0,
    *,
    oldest_context_turn: int | None = None,
) -> int:
    """Initialize the rolling summary cursor for legacy AgentState values.

    Existing summaries produced before this feature carry a ``第X-Y轮`` header.
    If the summary has no header, the oldest retained context turn is treated as
    the first unsummarized turn, which matches AgentScope compression semantics.
    """
    context = state.middle_context
    if SUMMARY_THROUGH_KEY in context:
        return summary_through(state)
    text = state_summary_text(state)
    covered = summary_covered_turn(text)
    if covered <= 0 and text and oldest_context_turn is not None:
        covered = max(0, int(oldest_context_turn) - 1)
    if current_turn > 0:
        covered = min(covered, max(0, int(current_turn)))
    context[SUMMARY_THROUGH_KEY] = max(0, int(covered))
    return int(context[SUMMARY_THROUGH_KEY])


def mark_summary_failure(
    state: AgentState,
    turns: list[int] | set[int],
    error: str,
) -> None:
    """Record a failed rolling-summary attempt without advancing the cursor."""
    failed = sorted({max(1, int(item)) for item in turns})
    state.middle_context[SUMMARY_FAILED_KEY] = failed[:1000]
    state.middle_context[SUMMARY_ERROR_KEY] = str(error or "")[:500]


def clear_summary_failure(state: AgentState) -> None:
    state.middle_context.pop(SUMMARY_FAILED_KEY, None)
    state.middle_context.pop(SUMMARY_ERROR_KEY, None)


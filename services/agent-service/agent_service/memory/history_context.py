from __future__ import annotations

import re
from typing import Any

from agent_service.agents.verify import strip_citations

SUMMARY_SYSTEM_PROMPT = """把下面的多轮投研对话压缩成要点，供后续追问使用。
每轮输出一行，格式：第N轮：讨论标的/用户口径/关键数字与结论（不超过80字）。
只输出压缩结果本身，不要分析、不要解释、不要输出思考过程。
不得补充、推断或编造数据；不要保留引用编号、链接、媒体名。
最后用一行“跨轮要点：”汇总用户长期关注点。"""

SUMMARY_MAX_CHARS = 24000
SUMMARY_CHUNK_CHARS = 2600
SUMMARY_QUESTION_CHARS = 300
SUMMARY_ANSWER_CHARS = 800
SUMMARY_HEADER_RE = re.compile(r"【早期对话摘要（第(\d+)(?:-(\d+))?轮）】")

SUMMARY_MERGE_SYSTEM_PROMPT = """把下面的两段会话摘要合并压缩成一份更短的要点。
保留用户关注标的、研究口径、关键数字、结论变化和未解决问题。
不得补充、推断或编造数据；不要保留引用编号、链接、媒体名。
只输出合并后的要点正文，不要分析、不要解释、不要输出思考过程。
"""

def _clean(text: Any, limit: int) -> str:
    value = strip_citations(str(text or ""))
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > limit:
        value = value[:limit] + "…"
    return value

def group_history(
    rows: list[dict[str, Any]],
    max_turns: int | None = None,
) -> list[dict[str, Any]]:
    """Pair user questions with the following assistant answer.

    By default every completed turn is returned. Callers that need a bounded
    window must pass ``max_turns`` explicitly so history is never dropped by a
    hidden default.
    """
    by_turn: dict[int, dict[str, Any]] = {}
    pending = ""
    fallback = 0
    for row in rows:
        role = str(row.get("role") or "")
        content = str(row.get("content") or "")
        if role == "user":
            pending = content
            continue
        if role != "assistant":
            continue
        if str(row.get("status") or "") not in {"done", "degraded"} or not content.strip():
            pending = ""
            continue
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        try:
            turn = int(meta.get("turn"))
        except (TypeError, ValueError):
            fallback += 1
            turn = fallback
        fallback = max(fallback, turn)
        by_turn[turn] = {"turn": turn, "question": pending, "answer": content}
        pending = ""
    turns = [by_turn[key] for key in sorted(by_turn)]
    if max_turns is None:
        return turns
    return turns[-max(1, int(max_turns)):]

def turns_from_history(history: list[dict[str, str]] | None) -> list[dict[str, Any]]:
    """Fallback when the database history is unavailable."""
    turns: list[dict[str, Any]] = []
    pending = ""
    for item in history or []:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        if role == "user":
            pending = content
        elif role == "assistant" and content.strip():
            turns.append(
                {
                    "turn": len(turns) + 1,
                    "question": pending,
                    "answer": content,
                }
            )
            pending = ""
    return turns

def split_history(
    turns: list[dict[str, Any]],
    recent_turns: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    size = max(1, int(recent_turns))
    if len(turns) <= size:
        return [], list(turns)
    return list(turns[:-size]), list(turns[-size:])

def render_summary_input(
    turns: list[dict[str, Any]],
    max_chars: int = SUMMARY_MAX_CHARS,
) -> tuple[str, list[int]]:
    """Render the early turns, keeping the newest ones when the budget is tight.

    The returned turn list is the exact coverage of the rendered prompt. Any
    turn omitted here must be reported as failed by the caller instead of being
    silently treated as summarized.
    """
    blocks: list[str] = []
    included: list[int] = []
    used = 0
    for item in reversed(turns):
        block = (
            f"第{item['turn']}轮\n"
            f"用户：{_clean(item.get('question'), SUMMARY_QUESTION_CHARS)}\n"
            f"助手：{_clean(item.get('answer'), SUMMARY_ANSWER_CHARS)}"
        )
        if blocks and used + len(block) > max_chars:
            break
        blocks.append(block)
        included.append(int(item["turn"]))
        used += len(block) + 2
    blocks.reverse()
    included.reverse()
    return "\n\n".join(blocks), included

def _block_chars(item: dict[str, Any]) -> int:
    return (
        len(f"第{item['turn']}轮\n用户：")
        + len(_clean(item.get("question"), SUMMARY_QUESTION_CHARS))
        + len("\n助手：")
        + len(_clean(item.get("answer"), SUMMARY_ANSWER_CHARS))
    )

def chunk_turns(
    turns: list[dict[str, Any]],
    max_chars: int = SUMMARY_CHUNK_CHARS,
) -> list[list[dict[str, Any]]]:
    """Pack turns into model-sized chunks without dropping any turn.

    Chunking only bounds a single LLM call. If the total history exceeds the
    caller's time budget, the caller must record the uncovered turns as failed;
    it must not discard older chunks silently.
    """
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    used = 0
    for item in turns:
        size = _block_chars(item) + 2
        if current and used + size > max_chars:
            chunks.append(current)
            current = []
            used = 0
        current.append(item)
        used += size
    if current:
        chunks.append(current)
    return chunks

def turns_to_messages(turns: list[dict[str, Any]]) -> list[Any]:
    from agentscope.message import AssistantMsg, UserMsg

    messages: list[Any] = []
    for item in turns:
        question = str(item.get("question") or "").strip()
        answer = strip_citations(str(item.get("answer") or "")).strip()
        metadata = {"turn": int(item["turn"])}
        if question:
            messages.append(UserMsg(name="user", content=question, metadata=metadata))
        if answer:
            messages.append(
                AssistantMsg(name="assistant", content=answer, metadata=metadata)
            )
    return messages

def wrap_summary(text: str, turns: list[dict[str, Any]]) -> str:
    body = str(text or "").strip()
    if not body:
        return ""
    first = int(turns[0]["turn"])
    last = int(turns[-1]["turn"])
    label = f"第{first}轮" if first == last else f"第{first}-{last}轮"
    return f"【早期对话摘要（{label}）】\n{body}"

def summary_range(text: str) -> tuple[int, int] | None:
    """Return the inclusive turn range encoded in a wrapped summary header."""
    match = SUMMARY_HEADER_RE.search(str(text or ""))
    if match is None:
        return None
    first = int(match.group(1))
    last = int(match.group(2) or first)
    return min(first, last), max(first, last)


def summary_covered_turn(text: str) -> int:
    """Last turn covered by an existing summary, or 0 when unknown."""
    found = summary_range(text)
    return found[1] if found else 0


def summary_body(text: str) -> str:
    """Strip one or more rolling-summary headers from the body."""
    value = str(text or "")
    while SUMMARY_HEADER_RE.search(value):
        value = SUMMARY_HEADER_RE.sub("", value, count=1)
    return value.strip()


def merge_summary_texts(old: str, new: str) -> str:
    """Merge an existing rolling summary with a newly generated one."""
    old_text = str(old or "").strip()
    new_text = str(new or "").strip()
    if not old_text:
        return new_text
    if not new_text:
        return old_text
    old_range = summary_range(old_text)
    new_range = summary_range(new_text)
    first = old_range[0] if old_range else (new_range[0] if new_range else 1)
    last = new_range[1] if new_range else (old_range[1] if old_range else first)
    body = "\n".join(
        part for part in (summary_body(old_text), summary_body(new_text)) if part
    )
    return wrap_summary(body, [{"turn": first}, {"turn": last}])


def _message_text(msg: Any) -> str:
    getter = getattr(msg, "get_text_content", None)
    if callable(getter):
        try:
            return str(getter() or "").strip()
        except Exception:
            pass
    parts: list[str] = []
    for block in getattr(msg, "content", None) or []:
        if getattr(block, "type", None) == "text":
            value = str(getattr(block, "text", "") or "").strip()
            if value:
                parts.append(value)
    return "\n".join(parts).strip()


def _message_meta(msg: Any) -> dict[str, Any]:
    meta = getattr(msg, "metadata", None)
    return meta if isinstance(meta, dict) else {}


def turns_from_context(
    messages: list[Any],
    current_turn: int = 0,
) -> list[dict[str, Any]]:
    """Recover completed question/answer turns from AgentState context.

    Messages written by this agent carry ``metadata.turn``. Older states do not,
    so missing ids are inferred backwards from ``current_turn``. Revision prompts
    are marked with ``metadata.revision`` and replace the answer of the same turn
    instead of creating a new turn.
    """
    entries: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal pending
        if (
            pending is not None
            and str(pending.get("question") or "").strip()
            and str(pending.get("answer") or "").strip()
        ):
            entries.append(pending)
        pending = None

    for msg in messages or []:
        role = str(getattr(msg, "role", "") or "")
        text = _message_text(msg)
        meta = _message_meta(msg)
        if role == "user":
            revision = bool(meta.get("revision"))
            same_turn = (
                pending is not None
                and revision
                and (
                    meta.get("turn") is None
                    or str(meta.get("turn")) == str(pending.get("turn"))
                )
            )
            if same_turn:
                pending["answer"] = ""
                continue
            flush()
            raw_turn = meta.get("turn")
            try:
                turn = int(raw_turn) if raw_turn is not None else None
            except (TypeError, ValueError):
                turn = None
            pending = {"turn": turn, "question": text, "answer": ""}
        elif role == "assistant" and pending is not None and text:
            answer = str(pending.get("answer") or "")
            pending["answer"] = f"{answer}\n{text}" if answer else text

    flush()
    if not entries:
        return []

    cursor = int(current_turn or 0)
    if cursor <= 0:
        known = [int(item["turn"]) for item in entries if item.get("turn") is not None]
        cursor = max(known) if known else len(entries)

    inferred: list[dict[str, Any]] = []
    for item in reversed(entries):
        turn = item.get("turn")
        if turn is None:
            turn = max(1, cursor)
        turn = max(1, int(turn))
        inferred.append(
            {
                "turn": turn,
                "question": str(item.get("question") or "").strip(),
                "answer": str(item.get("answer") or "").strip(),
            }
        )
        cursor = turn - 1

    inferred.reverse()
    by_turn: dict[int, dict[str, Any]] = {}
    for item in inferred:
        by_turn[int(item["turn"])] = item
    return [by_turn[turn] for turn in sorted(by_turn)]


def trim_to_recent_turns(messages: list[Any], recent_turns: int) -> int:
    """Drop messages older than the last ``recent_turns`` user turns."""
    keep = max(1, int(recent_turns))
    starts: list[int] = []
    for index, msg in enumerate(messages or []):
        if str(getattr(msg, "role", "") or "") != "user":
            continue
        meta = _message_meta(msg)
        if meta.get("revision") or not _message_text(msg):
            continue
        starts.append(index)
    if len(starts) <= keep:
        return 0
    start = starts[-keep]
    if start <= 0:
        return 0
    removed = len(messages[:start])
    del messages[:start]
    return removed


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

SEGMENT_SYSTEM_PROMPT = """你是一名严谨的投研研究助理。请把给定的连续多轮投研对话整理成一个阶段研究摘要，供后续会话长期使用。
输出 Markdown，按以下结构；没有内容的条目直接省略，不要强行填充：
一、阶段主题
二、关键事实（只写对话中确认的数据、指标和客观信息，严格区分事实与预测）
三、研究假设（本阶段提出或调整的关键假设）
四、阶段性结论（本阶段形成的重要研究判断）
五、判断依据（形成上述判断的主要依据和推理逻辑）
六、结论变化（相较此前阶段，被修正、推翻或更新的观点）
七、未决事项（本阶段仍待验证或跟踪的问题）
硬性要求：
- 不得编造事实、数字或研究结论；不得把假设写成已确认事实；不得把预测写成实际发生的数据。
- 重要数字尽可能保留原始数值和统计口径。
- 历史结论与当前结论必须区分，重要结论保留形成原因。
- 不要为了缩短摘要而删除重要研究依据。
- 不要输出引用编号、链接、媒体名，不要输出分析或思考过程。"""

OVERVIEW_SYSTEM_PROMPT = """你是一名投研研究主管。请把“已有会话总览”和“新增阶段摘要”融合成一份会话总览，供后续对话快速理解整个研究过程。
输出 Markdown，严格按以下六节；没有内容的条目直接省略，不要强行填充：
一、研究对象与目标
二、用户研究口径（用户明确要求的范围、指标口径和分析约束）
三、关键事实（跨阶段的重要事实和数据，区分事实与预测）
四、当前研究结论（只写当前仍然有效的核心研究判断）
五、重要判断变化（早期判断是什么、后来如何变化、变化原因）
六、未解决问题
硬性要求：
- 总览不是阶段摘要的简单拼接，要突出当前有效结论、关键口径、假设变化、重要风险和未决问题，不要平均分配篇幅。
- 不得把历史结论写成当前结论；已被替代或修正的判断必须明确标注。
- 不得编造事实、数字或结论；保留重要数字的原始口径。
- 只输出总览正文，不要分析、不要解释、不要输出思考过程。"""

TOPIC_SYSTEM_PROMPT = """你是一名投研研究主管。请把给定的若干份连续阶段摘要归纳成一份“主题阶段摘要”，供后续对话定位较长研究阶段的核心脉络。
输出 Markdown，按以下结构；没有内容的条目直接省略，不要强行填充：
一、主题范围与研究对象
二、核心研究主题（这一较长阶段在解决什么问题）
三、重要事实（跨阶段确认的数据、指标和客观信息，严格区分事实与预测）
四、研究假设与结论演变（哪些假设被提出、修正或推翻，结论如何变化及原因）
五、当前仍然有效的结论
六、未决问题与后续跟踪
硬性要求：
- 只依据给定的阶段摘要归纳，不得编造事实、数字或结论。
- 保留重要数字和统计口径，保留结论变化的原因。
- 历史结论与当前结论必须区分；已被推翻的判断不能写成当前结论。
- 不要简单拼接阶段正文，要提炼跨阶段的主题、演变和当前状态。
- 不要输出引用编号、链接、媒体名，不要输出分析或思考过程。"""

SEGMENT_MAX_CHARS = 8000
OVERVIEW_MAX_CHARS = 2000
TOPIC_MAX_CHARS = 12000
SEGMENT_RANGE_RE = re.compile(r"^阶段范围：第(\d+)(?:-(\d+))?轮\s*$")
TOPIC_RANGE_RE = re.compile(r"^主题范围：阶段(\d+)-(\d+)，第(\d+)(?:-(\d+))?轮\s*$")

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
        by_turn[turn] = {
            "turn": turn,
            "question": pending,
            "answer": content,
            "message_id": str(row.get("message_id") or ""),
        }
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

def wrap_segment_summary(text: str, start_turn: int, end_turn: int) -> str:
    """给阶段摘要正文加上可读的轮次范围头。"""
    body = str(text or "").strip()
    if not body:
        return ""
    first = max(1, int(start_turn))
    last = max(first, int(end_turn))
    label = f"第{first}轮" if first == last else f"第{first}-{last}轮"
    return f"阶段范围：{label}\n\n{body}"


def segment_summary_body(text: str) -> str:
    """去掉阶段摘要的范围头，返回正文。"""
    lines = str(text or "").strip().splitlines()
    if lines and SEGMENT_RANGE_RE.match(lines[0].strip()):
        return "\n".join(lines[1:]).strip()
    return str(text or "").strip()


def segment_summary_range(text: str) -> tuple[int, int] | None:
    lines = str(text or "").strip().splitlines()
    if not lines:
        return None
    match = SEGMENT_RANGE_RE.match(lines[0].strip())
    if match is None:
        return None
    first = int(match.group(1))
    last = int(match.group(2) or first)
    return min(first, last), max(first, last)


def wrap_topic_summary(
    text: str,
    start_segment: int,
    end_segment: int,
    start_turn: int,
    end_turn: int,
) -> str:
    """给主题摘要正文加上可读的阶段/轮次范围头。"""
    body = str(text or "").strip()
    if not body:
        return ""
    first_seg = max(1, int(start_segment))
    last_seg = max(first_seg, int(end_segment))
    first_turn = max(1, int(start_turn))
    last_turn = max(first_turn, int(end_turn))
    label = f"第{first_turn}轮" if first_turn == last_turn else f"第{first_turn}-{last_turn}轮"
    return f"主题范围：阶段{first_seg}-{last_seg}，{label}\n\n{body}"

def topic_summary_body(text: str) -> str:
    """去掉主题摘要的范围头，返回正文。"""
    lines = str(text or "").strip().splitlines()
    if lines and TOPIC_RANGE_RE.match(lines[0].strip()):
        return "\n".join(lines[1:]).strip()
    return str(text or "").strip()

def topic_summary_range(
    text: str,
) -> tuple[int, int, int, int] | None:
    """返回主题摘要头中的 ``(start_segment, end_segment, start_turn, end_turn)``。"""
    lines = str(text or "").strip().splitlines()
    if not lines:
        return None
    match = TOPIC_RANGE_RE.match(lines[0].strip())
    if match is None:
        return None
    start_seg = int(match.group(1))
    end_seg = int(match.group(2) or start_seg)
    start_turn = int(match.group(3))
    end_turn = int(match.group(4) or start_turn)
    return (
        min(start_seg, end_seg),
        max(start_seg, end_seg),
        min(start_turn, end_turn),
        max(start_turn, end_turn),
    )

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


def trim_context_before_turn(
    messages: list[Any],
    keep_from_turn: int,
    current_turn: int,
) -> tuple[int, dict[str, Any]]:
    """Drop every whole turn older than ``keep_from_turn`` from the live context.

    Turns are recovered the same way as :func:`turns_from_context`: messages
    written by this agent carry ``metadata.turn``, anything older is inferred
    backwards from ``current_turn``, and revision prompts belong to the turn
    they repair instead of starting a new one.

    Deleting by turn (not by "last N user messages") is what keeps the live
    context disjoint from the summarized range: once a segment covers turns
    ``1..10``, only ``11..`` may survive verbatim.
    """
    keep = max(1, int(keep_from_turn))
    diag: dict[str, Any] = {
        "keep_from_turn": keep,
        "dropped_turns": [],
        "kept_from_turn": None,
    }
    if not messages:
        return 0, diag

    entries: list[tuple[int, int | None]] = []
    for index, msg in enumerate(messages):
        if str(getattr(msg, "role", "") or "") != "user":
            continue
        meta = _message_meta(msg)
        if meta.get("revision") or not _message_text(msg):
            continue
        raw_turn = meta.get("turn")
        try:
            turn = int(raw_turn) if raw_turn is not None else None
        except (TypeError, ValueError):
            turn = None
        entries.append((index, turn))
    if not entries:
        return 0, diag

    cursor = max(1, int(current_turn or 0) or len(entries))
    resolved: list[tuple[int, int]] = []
    for index, turn in reversed(entries):
        if turn is None:
            turn = cursor
        turn = max(1, int(turn))
        resolved.append((index, turn))
        cursor = turn - 1
    resolved.reverse()

    cut: int | None = None
    dropped: list[int] = []
    for index, turn in resolved:
        if turn >= keep:
            cut = index
            diag["kept_from_turn"] = turn
            break
        dropped.append(turn)
    if cut is None:
        # Nothing survives the boundary: keep the newest turn rather than
        # emptying the context the model is about to read.
        cut = resolved[-1][0]
        diag["kept_from_turn"] = resolved[-1][1]
        dropped = dropped[:-1]
    if cut <= 0:
        return 0, diag

    removed = len(messages[:cut])
    del messages[:cut]
    diag["dropped_turns"] = dropped
    return removed, diag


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


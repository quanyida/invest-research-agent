"""Canonical completed API turns, paired by source identity."""
import uuid
from typing import Any

def valid_id(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return ""


def complete_turns(rows: list[dict]) -> list[dict]:
    """Never pair by adjacency: a missing row, retry, or pagination can shift it."""
    users: dict[str, dict] = {}
    requests: dict[str, dict] = {}
    answers = []
    for row in rows:
        mid = valid_id(row.get("message_id"))
        role = row.get("role")
        req = valid_id(row.get("request_id"))
        turn = (row.get("meta") or {}).get("turn")
        if not mid or (role == "assistant" and (not isinstance(turn, int) or turn < 1)):
            continue
        if row.get("status") != "done" or not str(row.get("content") or "").strip():
            continue
        shaped = {**row, "message_id": mid, "request_id": req, "turn": turn}
        if role == "user":
            users[mid] = shaped
            if req:
                requests[req] = shaped
        elif role == "assistant":
            answers.append(shaped)
    by_turn: dict[int, dict] = {}
    for a in answers:
        turn = a["turn"]
        link = valid_id(a.get("user_message_id"))
        u = users.get(link) if link else requests.get(a["request_id"])
        if u is None or u["turn"] not in (None, turn):
            continue
        by_turn[turn] = {
            "turn": turn, "message_id": a["message_id"], "user_message_id": u["message_id"],
            "request_id": a["request_id"], "question": u["content"], "answer": a["content"],
            "created_at": str(a.get("created_at") or ""),
        }
    return [by_turn[t] for t in sorted(by_turn)]

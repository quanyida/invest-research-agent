# -*- coding: utf-8 -*-
"""会话历史窗口：group_history / split_history / turns_to_messages。"""
from __future__ import annotations

from agent_service.agents.history_window import (
    group_history,
    split_history,
    turns_from_history,
    turns_to_messages,
)


def _rows() -> list[dict]:
    return [
        {"role": "user", "content": "Q1", "status": "done", "meta": {}},
        {
            "role": "assistant",
            "content": "A1 [E1-1]",
            "status": "done",
            "meta": {"turn": 1},
        },
        {"role": "user", "content": "Q2", "status": "done", "meta": {}},
        {"role": "assistant", "content": "", "status": "error", "meta": {"turn": 2}},
        {"role": "user", "content": "Q3", "status": "done", "meta": {}},
        {
            "role": "assistant",
            "content": "A3",
            "status": "degraded",
            "meta": {"turn": 3},
        },
    ]


def test_group_history_pairs_questions_and_skips_failed_turns():
    turns = group_history(_rows())
    assert [item["turn"] for item in turns] == [1, 3]
    assert turns[0]["question"] == "Q1"
    assert turns[1]["question"] == "Q3"


def test_group_history_numbers_turns_without_meta():
    rows = [
        {"role": "user", "content": "Q1", "status": "done", "meta": {}},
        {"role": "assistant", "content": "A1", "status": "done", "meta": {}},
        {"role": "user", "content": "Q2", "status": "done", "meta": {}},
        {"role": "assistant", "content": "A2", "status": "done", "meta": {}},
    ]
    turns = group_history(rows)
    assert [item["turn"] for item in turns] == [1, 2]


def test_group_history_keeps_all_turns_by_default():
    rows = []
    for turn in range(1, 31):
        rows.append({"role": "user", "content": f"Q{turn}", "status": "done", "meta": {}})
        rows.append(
            {
                "role": "assistant",
                "content": f"A{turn}",
                "status": "done",
                "meta": {"turn": turn},
            }
        )
    assert len(group_history(rows)) == 30
    assert len(group_history(rows, max_turns=5)) == 5


def test_split_history_keeps_recent_turns_whole():
    turns = [
        {"turn": index, "question": f"Q{index}", "answer": "A"}
        for index in range(1, 11)
    ]
    early, recent = split_history(turns, 3)
    assert [item["turn"] for item in early] == list(range(1, 8))
    assert [item["turn"] for item in recent] == [8, 9, 10]


def test_split_history_with_fewer_turns_has_no_early_window():
    turns = [{"turn": 1, "question": "Q", "answer": "A"}]
    early, recent = split_history(turns, 3)
    assert early == []
    assert len(recent) == 1


def test_turns_from_history_pairs_and_numbers():
    turns = turns_from_history(
        [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},
        ]
    )
    assert [item["turn"] for item in turns] == [1, 2]
    assert turns[1]["question"] == "Q2"


def test_turns_to_messages_strips_stale_citations():
    messages = turns_to_messages(
        [{"turn": 2, "question": "Q2", "answer": "A2 [E9-9]"}]
    )
    assert len(messages) == 2
    assert messages[0].role == "user"
    assert messages[1].role == "assistant"
    assert "[E9-9]" not in messages[1].get_text_content()
    assert messages[1].metadata["turn"] == 2

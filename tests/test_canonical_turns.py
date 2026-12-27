import uuid

from agent_service.agents.canonical_turns import complete_turns


def export_turns(count):
    rows = []
    for n in range(1, count+1):
        u, a, r = (str(uuid.uuid4()) for _ in range(3))
        rows.extend([
            dict(role="user", status="done", message_id=u, request_id=r,
                 content=f"question {n}", meta={"turn": n}, created_at="2026-01-01"),
            dict(role="assistant", status="done", message_id=a, request_id=r, user_message_id=u,
                 content=f"answer {n}", meta={"turn": n}, created_at="2026-01-01"),
        ])
    return rows


def test_pairing_does_not_depend_on_adjacency_and_rejects_failed_answer():
    rows = export_turns(3)
    rows[3]["status"] = "failed"
    assert [t["turn"] for t in complete_turns(list(reversed(rows)))] == [1, 3]
    assert complete_turns(rows[1:2]) == []

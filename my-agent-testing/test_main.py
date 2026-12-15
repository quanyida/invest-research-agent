"""pytest 主入口：把 YAML 用例串成 Setup → Runner → DB → Payload → Judge。

跑一个用例：
    pytest test_main.py -k memory_conflict -v
只校验 schema（不需要服务）：
    pytest test_main.py -k schema
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.parse
from pathlib import Path

import pytest

from core import SETTINGS, summarize_trace
from core.db_assertion import MemoryDB, assert_db_rules
from core.llm_judge import assert_judged, judge
from core.payload_assertion import assert_payload_rules
from core.runner import AgentRunner, load_case

CASE_DIR = Path(__file__).parent / "cases"
RUN_DIR = Path(os.environ.get("AGENT_TEST_RUN_DIR") or Path(__file__).parent / "runs")
CASE_FILES = sorted(CASE_DIR.glob("*.yaml"))
CASE_IDS = [p.stem for p in CASE_FILES]


# ---------------------------------------------------------------- fixtures / 参数化


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "case_path" in metafunc.fixturenames:
        metafunc.parametrize("case_path", CASE_FILES, ids=CASE_IDS)


@pytest.fixture(scope="session", autouse=True)
def _require_services() -> None:
    """服务不可达就整体 skip，而不是每个用例各报一次错。"""
    parsed = urllib.parse.urlparse(SETTINGS.agent_base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError as exc:
        pytest.skip(f"Agent 服务不可达 {host}:{port}（{exc}）。先起 api-service / agent-service / worker。")


# ---------------------------------------------------------------- 用例 schema 自检


@pytest.mark.parametrize("path", CASE_FILES, ids=CASE_IDS)
def test_schema(path: Path) -> None:
    """只跑 YAML 校验，不碰网络。改用例后先跑这条。"""
    case = load_case(path)
    assert case.turns, f"{path.name}: turns 不能为空"
    assert case.case_id, f"{path.name}: 缺 case_id"
    if case.assert_payload.get("max_context_turns"):
        limit = int(case.assert_payload["max_context_turns"])
        # probe 轮的「前面的对话」必须真的落在窗口外，否则测的是窗口而不是记忆
        probe_index = next((i for i, t in enumerate(case.turns, 1) if t.expect_recall), None)
        if probe_index is not None:
            assert probe_index - 1 > limit, (
                f"{path.name}: probe 在第 {probe_index} 轮，但窗口是 {limit} 轮——"
                f"目标信息仍在窗口内，这个用例证明不了记忆召回"
            )


# ---------------------------------------------------------------- 主用例


def _wait_memory_settled(db: MemoryDB, user_id: str, max_seconds: float = 150.0) -> int:
    """等记忆条数连续两次不变。返回最终条数。

    不加这一步，最后一轮刚 done 就断言，会稳定地假失败：
    实测最后一条记忆常在 SSE done 之后 5 秒才落库。
    """
    deadline = time.monotonic() + max_seconds
    last = -1
    while time.monotonic() < deadline:
        count = len(db.fetch(user_id))
        if count == last and not db.pending_jobs(user_id):
            return count
        last = count
        time.sleep(1.5)
    if db.pending_jobs(user_id):
        raise AssertionError("记忆写入与索引在验证时限内未完成")
    return last


def _dump_run(case, run) -> Path:
    """每轮证据落盘。断言失败时也要有数据，所以放在断言之前。"""
    RUN_DIR.mkdir(exist_ok=True)
    path = RUN_DIR / f"{case.case_id}.traces.json"
    path.write_text(
        json.dumps(
            {
                "case_id": case.case_id,
                "user_id": run.user_id,
                "tenant_id": run.tenant_id,
                "conversation_id": run.conversation_id,
                "turns": [
                    {
                        "turn": t.turn,
                        "label": t.meta.get("_label"),
                        "question": t.question,
                        "answer": t.answer,
                        "seconds": t.seconds,
                        "tools": t.tools,
                        "history_turns": t.history_turns,
                        "history_complete": t.history_complete,
                        "memory_hits": t.memory_hits,
                        "memory_hits_reported": t.memory_hits_known,
                        "memory_recall_chars": t.memory_recall_chars,
                        "memory_injected_text": t.meta.get("memory_injected_text", ""),
                        "memory_recall_text": t.meta.get("memory_recall_text", ""),
                        "context": t.context,
                        "usage": t.usage,
                        "error": t.error,
                    }
                    for t in run.traces
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def _collect(problems: list[str], stage: str, fn):
    """执行一段断言并把失败收进 problems，而不是立刻抛出。

    真实链路一次跑 8 分钟、几十万 token，短路等于后面几个观测点全部白跑。
    """
    try:
        return fn()
    except AssertionError as exc:
        problems.append(f"[{stage}] {exc}")
        return None


def test_memory_case(case_path: Path) -> None:
    case = load_case(case_path)
    run = AgentRunner().run_case(case)
    final = run.final
    dump = _dump_run(case, run)
    print(f"[dump] {dump}")

    problems: list[str] = []

    # 1) 链路必须通
    if not final.ok:
        problems.append(f"最后一轮链路失败{summarize_trace(final)}")

    # 2) probe 轮必须真的用过记忆，而不是靠窗口内重复内容答对
    for trace in run.traces:
        label = trace.meta.get("_label")
        if not label:
            continue
        spec = next(t for t in case.turns if t.label == label)
        # 召回路径不限：调工具、memory_hits、L4 注入层自报体积，任一即算"记忆被用上"
        if spec.expect_recall and not trace.memory_injected:
            problems.append(
                f"[{label}] 要求召回，但本轮没调记忆工具、memory_hits 没上报、"
                f"注入层也没有内容（memory_recall_chars={trace.memory_recall_chars}）"
                f"{summarize_trace(trace)}"
            )

    # 3) DB 断言（写入是异步的，先等条数稳定）
    db = MemoryDB(tenant_id=run.tenant_id)
    _wait_memory_settled(db, run.user_id)
    db_result = _collect(problems, "DB", lambda: assert_db_rules(case.assert_db or {}, run.user_id, db=db))

    # 4) Payload / 窗口断言（meta 级间接证据，evidence 会标出来）
    payload_result = _collect(
        problems,
        "Payload",
        lambda: assert_payload_rules(final, case.assert_payload or {}, db=db, user_id=run.user_id),
    )

    # 5) LLM 裁判
    judge_result: dict = {"skipped": True, "reason": "用例未配置 judge_llm"}
    if case.judge_llm:
        judge_result = judge(final.answer, case.judge_llm.instruction, question=final.question)
        _collect(problems, "Judge", lambda: assert_judged(judge_result, final.answer))

    print(
        f"\n[{case.case_id}] user={run.user_id} conv={run.conversation_id} "
        f"turns={len(run.traces)}\n"
        f"  db={db_result}\n  payload={payload_result}\n  judge={judge_result}"
    )

    # 不短路：一次拿到全部六层结论，才知道该修哪一层
    if problems:
        raise AssertionError(
            f"{case.case_id} 共 {len(problems)} 处不通过：\n\n" + "\n\n".join(problems)
        )

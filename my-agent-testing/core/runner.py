"""多轮对话执行引擎：读 YAML → 注册/登录 → 逐轮提问 → 产出可断言的 trace。

设计取舍：
- 全程同步 httpx。pytest 不需要 asyncio 插件，失败信息也更线性。
- 每轮都记录完整 SSE（meta / usage / tool_start），断言模块只读 TurnTrace。
- 409 CONVERSATION_BUSY 是真实链路的常态（上一条 assistant 落库有 3~19 秒延迟），
  所以重试是内建行为，不是异常处理。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import SETTINGS, TurnTrace


# ---------------------------------------------------------------- YAML schema


class ExpectedWrite(BaseModel):
    """某轮应当写入的记忆。只做提示，不参与硬判定（写入有异步延迟）。"""

    model_config = ConfigDict(extra="forbid")

    kind: str | None = None
    contains: list[str] = Field(default_factory=list)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_input: str
    label: str | None = None
    expect_write: ExpectedWrite | None = None
    expect_recall: bool | None = None


class Setup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clear_db: bool = False
    fresh_conversation: bool = True


class JudgeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str


class Case(BaseModel):
    """用例文件的结构契约。新增场景只改 YAML，schema 不需要动。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    description: str = ""
    # 逻辑标识：派生成固定邮箱，保证同一用例多轮落在同一用户下
    logic_user_id: str = "pytest_user_001"
    setup: Setup = Field(default_factory=Setup)
    turns: list[Turn]
    assert_db: dict[str, Any] | None = None
    assert_payload: dict[str, Any] = Field(default_factory=dict)
    judge_llm: JudgeSpec | None = None

    @property
    def email(self) -> str:
        safe = "".join(ch if ch.isalnum() else "_" for ch in self.logic_user_id).strip("_")
        return f"{safe}@pytest.local"


def load_case(path: str | Path) -> Case:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: 顶层必须是映射")
    try:
        return Case.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"{path} 不符合用例 schema:\n{exc}") from exc


# ---------------------------------------------------------------- SSE 解析


def parse_sse(body: str) -> dict:
    """解析 SSE。

    delta_reset 必须处理：工具调用前服务端会发它作废已输出的草稿文本，
    不处理会把「我先查一下……」拼进最终答案。

    run_detached 也要处理：API 侧的 `chat_detach_seconds` 默认只有 30 秒，
    超过就断开并让调用方改走 `/messages/{id}/events` 回放。测试端如果把它
    当成普通事件忽略，凡超过 30 秒的回答都会拿到空字符串——这不是被测服务
    的失败，是客户端没实现续读。
    """
    answer: list[str] = []
    meta: dict = {}
    usage: dict = {}
    tools: list[str] = []
    error: str | None = None
    detached: dict | None = None
    injected: dict | None = None

    for block in body.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event = None
        data_line = None
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_line = line[5:].strip()
        if data_line is None:
            continue
        try:
            data = json.loads(data_line)
        except json.JSONDecodeError:
            continue
        if event == "delta":
            answer.append(str(data.get("text") or data.get("content") or ""))
        elif event == "delta_reset":
            answer.clear()
        elif event == "meta" and data.get("turn") is not None:
            meta = data
        elif event == "usage":
            usage = data
        elif event == "tool_start":
            name = str(data.get("tool") or "")
            if name:
                tools.append(name)
        elif event == "run_detached":
            detached = data
        elif event == "memory_context":
            # 注入层自报体积：与 meta 分开收集，最后并进 meta 供断言读取
            injected = data
        elif event in {"error", "failed"}:
            error = json.dumps(data, ensure_ascii=False)[:400]

    if injected:
        # 断言侧统一从 meta 读，不再关心它走的是哪个事件
        meta["memory_context_chars"] = injected.get("chars", 0)
        meta["memory_recall_chars"] = injected.get("recall_chars", 0)
        meta["memory_injected_text"] = injected.get("text", "")
        meta["memory_recall_text"] = injected.get("memory_text", "")

    return {
        "answer": "".join(answer),
        "meta": meta,
        "usage": usage,
        "tools": tools,
        "error": error,
        "detached": detached,
    }


# ---------------------------------------------------------------- 执行结果


@dataclass
class CaseRun:
    case: Case
    user_id: str
    tenant_id: str
    conversation_id: str
    traces: list[TurnTrace] = field(default_factory=list)

    @property
    def final(self) -> TurnTrace:
        if not self.traces:
            raise AssertionError(f"{self.case.case_id}: 没有任何一轮成功")
        return self.traces[-1]

    @property
    def by_label(self) -> dict[str, TurnTrace]:
        return {t.meta.get("_label"): t for t in self.traces if t.meta.get("_label")}


# ---------------------------------------------------------------- 引擎


class AgentRunner:
    def __init__(self, base_url: str | None = None) -> None:
        self.base = (base_url or SETTINGS.agent_base_url).rstrip("/")

    # ---- 身份

    def login_or_register(self, client: httpx.Client, email: str) -> tuple[str, str]:
        """先登录，失败再注册。返回 (user_id, tenant_id)。"""
        body = {"email": email, "password": SETTINGS.agent_password}
        resp = client.post("/api/v1/auth/login", json=body)
        if resp.status_code != 200:
            resp = client.post(
                "/api/v1/auth/register",
                json={**body, "tenant_name": SETTINGS.agent_tenant_name},
            )
            if resp.status_code not in (200, 201):
                raise AssertionError(
                    f"登录与注册均失败: login={resp.status_code} register={resp.status_code} {resp.text[:300]}"
                )
            resp = client.post("/api/v1/auth/login", json=body)
        if resp.status_code != 200:
            raise AssertionError(f"登录失败 {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        # 实测返回是 {"user": {"id": ...}, "tenant": {"id": ...}}
        user = data.get("user") or {}
        tenant = data.get("tenant") or {}
        user_id = str(user.get("id") or data.get("user_id") or "")
        tenant_id = str(tenant.get("id") or data.get("tenant_id") or "")
        if not user_id or not tenant_id:
            raise AssertionError(f"登录返回缺少 user/tenant id: {json.dumps(data, ensure_ascii=False)[:300]}")
        return user_id, tenant_id

    def create_conversation(self, client: httpx.Client, title: str) -> str:
        resp = client.post("/api/v1/conversations", json={"title": title[:120]})
        if resp.status_code not in (200, 201):
            raise AssertionError(f"创建会话失败 {resp.status_code}: {resp.text[:300]}")
        conv_id = str(resp.json().get("id") or "")
        if not conv_id:
            raise AssertionError("创建会话返回没有 id")
        return conv_id

    # ---- 单轮

    def ask(
        self,
        client: httpx.Client,
        conversation_id: str,
        question: str,
        turn: int,
    ) -> TurnTrace:
        payload = {
            "message": question,
            "conversation_id": conversation_id,
            "client_request_id": str(uuid.uuid4()),
        }
        for attempt in range(SETTINGS.busy_retries):
            started = time.monotonic()
            try:
                with client.stream(
                    "POST", "/api/v1/chat", json=payload, timeout=SETTINGS.http_timeout
                ) as resp:
                    if resp.status_code != 200:
                        body = resp.read().decode("utf-8", "ignore")[:500]
                        # 409/503：上一条回答还在落库，退避后重试
                        if resp.status_code in (409, 503) and attempt < SETTINGS.busy_retries - 1:
                            time.sleep(4.0 * (attempt + 1))
                            continue
                        return TurnTrace(
                            turn=turn,
                            question=question,
                            answer="",
                            seconds=round(time.monotonic() - started, 2),
                            conversation_id=conversation_id,
                            error=f"HTTP {resp.status_code}: {body}",
                        )
                    body = "".join(resp.iter_text())
            except httpx.HTTPError as exc:
                if attempt < SETTINGS.busy_retries - 1:
                    time.sleep(4.0 * (attempt + 1))
                    continue
                return TurnTrace(
                    turn=turn,
                    question=question,
                    answer="",
                    seconds=round(time.monotonic() - started, 2),
                    conversation_id=conversation_id,
                    error=f"HTTP 异常: {exc!r}",
                )

            parsed = parse_sse(body)

            # 超过 detach 阈值时 API 主动断流，必须按它给的位置续读，
            # 否则长回答一律变成空字符串（S01 每轮都 30 秒以上）。
            detached = parsed.pop("detached", None)
            if detached:
                follow = self.follow_detached(client, detached, parsed)
                parsed = follow

            return TurnTrace(
                turn=turn,
                question=question,
                answer=parsed["answer"],
                seconds=round(time.monotonic() - started, 2),
                conversation_id=conversation_id,
                message_id=str(parsed["meta"].get("message_id") or "") or None,
                request_id=str(parsed["meta"].get("request_id") or "") or None,
                meta=parsed["meta"],
                usage=parsed["usage"],
                tools=parsed["tools"],
                error=parsed["error"],
            )

        return TurnTrace(
            turn=turn,
            question=question,
            answer="",
            seconds=0.0,
            conversation_id=conversation_id,
            error="过载重试耗尽",
        )

    # ---- 断流续读

    def follow_detached(
        self,
        client: httpx.Client,
        detached: dict,
        partial: dict,
    ) -> dict:
        """run_detached 之后接着读 `/messages/{id}/events`。

        这一段是长轮询：连上后一直挂到任务 done 才结束，所以不能沿用 chat
        的短超时。已收到的正文要带上——回放只给 `after_seq` 之后的事件。
        """
        message_id = str(detached.get("message_id") or "")
        last_seq = int(detached.get("last_seq") or 0)
        if not message_id:
            return {**partial, "error": "run_detached 事件里没有 message_id"}

        url = f"/api/v1/messages/{message_id}/events?after_seq={last_seq}"
        try:
            with client.stream("GET", url, timeout=SETTINGS.http_timeout) as resp:
                if resp.status_code != 200:
                    body = resp.read().decode("utf-8", "ignore")[:300]
                    return {**partial, "error": f"回放流 HTTP {resp.status_code}: {body}"}
                tail = "".join(resp.iter_text())
        except httpx.HTTPError as exc:
            return {**partial, "error": f"回放流异常: {exc!r}"}

        # 回放段可能再出现 delta_reset（重试路径），所以两段要拼在同一个缓冲里，
        # 不能简单做字符串相加。
        merged_answer = partial["answer"]
        combined: list[str] = [merged_answer] if merged_answer else []
        tools = list(partial["tools"])
        usage = partial["usage"]
        meta = partial["meta"]
        error = None

        for block in tail.replace("\r\n", "\n").split("\n\n"):
            if not block.strip():
                continue
            event = None
            data_line = None
            for line in block.splitlines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data_line = line[5:].strip()
            if data_line is None:
                continue
            try:
                data = json.loads(data_line)
            except json.JSONDecodeError:
                continue
            if event == "delta":
                text = str(data.get("text") or data.get("content") or "")
                if text:
                    combined.append(text)
            elif event == "delta_reset":
                combined.clear()
            elif event == "meta" and data.get("turn") is not None:
                meta = data
            elif event == "usage":
                usage = data
            elif event == "tool_start":
                name = str(data.get("tool") or "")
                if name:
                    tools.append(name)
            elif event == "memory_context":
                meta["memory_context_chars"] = data.get("chars", 0)
                meta["memory_recall_chars"] = data.get("recall_chars", 0)
                meta["memory_injected_text"] = data.get("text", "")
                meta["memory_recall_text"] = data.get("memory_text", "")
            elif event in {"error", "failed"}:
                error = json.dumps(data, ensure_ascii=False)[:400]

        return {
            "answer": "".join(combined),
            "meta": meta,
            "usage": usage,
            "tools": tools,
            "error": error,
        }

    # ---- 整个用例

    def run_case(self, case: Case) -> CaseRun:
        with httpx.Client(base_url=self.base, follow_redirects=True, timeout=60.0) as client:
            user_id, tenant_id = self.login_or_register(client, case.email)

            # 注册完才知道真实 UUID，清理放在这里最准
            if case.setup.clear_db:
                from .db_assertion import MemoryDB

                deleted = MemoryDB(tenant_id=tenant_id).clear_user(user_id)
                print(f"[setup] 清空 {case.case_id} 用户记忆: {deleted} 条")

            conv_id = self.create_conversation(client, f"{case.case_id} {case.description}"[:120])

            run = CaseRun(case=case, user_id=user_id, tenant_id=tenant_id, conversation_id=conv_id)
            for index, turn in enumerate(case.turns, start=1):
                trace = self.ask(client, conv_id, turn.user_input, index)
                trace.meta["_label"] = turn.label
                run.traces.append(trace)
                print(
                    f"[turn {index}] {('✅' if trace.ok else '❌')} {trace.seconds}s "
                    f"history_turns={trace.history_turns} reply={len(trace.answer)}字 "
                    f"tools={trace.tools}"
                )
                if not trace.ok:
                    print(f"[turn {index}] 链路失败，后续轮次不再执行: {trace.error}")
                    break
            return run


def main() -> int:
    import sys

    if len(sys.argv) < 2:
        print("用法: python -m core.runner <case.yaml>")
        return 2
    case = load_case(sys.argv[1])
    run = AgentRunner().run_case(case)
    print(json.dumps({"case": case.case_id, "user_id": run.user_id, "turns": len(run.traces)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

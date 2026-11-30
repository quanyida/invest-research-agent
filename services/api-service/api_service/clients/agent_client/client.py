from __future__ import annotations

import json
import logging
import threading
import uuid
from typing import Any, AsyncIterator

import httpx

from api_service.core.config import get_settings
from packages.contracts import (
    EvidenceList,
    MemoryInvalidateResponse,
    RunCreateRequest,
    RunCreateResponse,
    RunInfo,
    RunResult,
    SseEvent,
)

logger = logging.getLogger(__name__)

class AgentServiceError(RuntimeError):
    """Agent Service 返回了非 2xx；``code`` 来自响应体的错误码。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(f"{status_code} {code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message

class AgentServiceUnavailable(AgentServiceError):
    """连不上 Agent Service，或请求超时。"""

    def __init__(self, message: str) -> None:
        super().__init__(503, "AGENT_UNAVAILABLE", message)

def _error_from_response(response: httpx.Response) -> AgentServiceError:
    code = "AGENT_ERROR"
    message = response.text[:500]
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        detail = payload.get("detail", payload)
        if isinstance(detail, dict):
            code = str(detail.get("code") or code)
            message = str(detail.get("message") or message)
        elif detail:
            message = str(detail)
    return AgentServiceError(response.status_code, code, message)

class AgentClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float = 10.0,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = max(0.1, float(timeout))
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
            headers={"X-Internal-Token": self.token},
        )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def _scope_headers(
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        headers = {
            "X-Tenant-Id": str(tenant_id),
            "X-User-Id": str(user_id),
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        try:
            response = self._client.request(
                method,
                path,
                headers=headers,
                json=json_body,
                params=params,
            )
        except httpx.TimeoutException as exc:
            raise AgentServiceUnavailable("Agent Service 请求超时") from exc
        except httpx.HTTPError as exc:
            raise AgentServiceUnavailable("Agent Service 不可用") from exc
        if response.status_code >= 400:
            raise _error_from_response(response)
        return response

    def create_run(
        self,
        run_type: str,
        payload: RunCreateRequest,
    ) -> RunCreateResponse:
        path = (
            "/internal/v1/chat-runs"
            if run_type == "chat"
            else "/internal/v1/research-runs"
        )
        response = self._request(
            "POST",
            path,
            headers=self._scope_headers(
                payload.tenant_id,
                payload.user_id,
                idempotency_key=str(payload.request_id),
            ),
            json_body=payload.model_dump(mode="json"),
        )
        return RunCreateResponse.model_validate(response.json())

    def invalidate_memory(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        reason: str,
    ) -> bool:
        """??????? Agent ?????????????????????"""
        response = self._request(
            "POST",
            f"/internal/v1/conversations/{conversation_id}/memory/invalidate",
            headers=self._scope_headers(tenant_id, user_id),
            json_body={"reason": reason},
        )
        payload = MemoryInvalidateResponse.model_validate(response.json())
        return payload.invalidated

    def get_result_by_message(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> RunResult | None:
        try:
            response = self._request(
                "GET",
                f"/internal/v1/runs/by-message/{message_id}/result",
                headers=self._scope_headers(tenant_id, user_id),
            )
        except AgentServiceError as exc:
            if exc.status_code == 404:
                return None
            raise
        return RunResult.model_validate(response.json())

    def run_for_message(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message_id: uuid.UUID,
    ) -> RunInfo | None:
        try:
            response = self._request(
                "GET",
                f"/internal/v1/runs/by-message/{message_id}",
                headers=self._scope_headers(tenant_id, user_id),
            )
        except AgentServiceError as exc:
            if exc.status_code == 404:
                return None
            raise
        return RunInfo.model_validate(response.json())

    def list_evidence(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message_ids: list[uuid.UUID],
    ) -> list[dict[str, Any]]:
        """批量读取某个租户下若干消息的证据记录。"""
        if not message_ids:
            return []
        response = self._request(
            "GET",
            "/internal/v1/evidence",
            headers=self._scope_headers(tenant_id, user_id),
            params={"message_ids": ",".join(str(item) for item in message_ids)},
        )
        payload = EvidenceList.model_validate(response.json())
        return [item.model_dump(mode="json") for item in payload.items]
    async def stream_events_by_message(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message_id: uuid.UUID,
        *,
        after_seq: int = 0,
        last_event_id: str | None = None,
    ) -> AsyncIterator[SseEvent]:
        """订阅 Agent 内部 SSE，按事件 id 顺序产出。"""
        headers = self._scope_headers(tenant_id, user_id)
        if last_event_id:
            headers["Last-Event-ID"] = last_event_id
        timeout = httpx.Timeout(
            connect=self.timeout,
            read=None,
            write=self.timeout,
            pool=self.timeout,
        )
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            headers={"X-Internal-Token": self.token},
        ) as client:
            try:
                async with client.stream(
                    "GET",
                    f"/internal/v1/runs/by-message/{message_id}/events",
                    headers=headers,
                    params={"after_seq": max(0, int(after_seq))},
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise _error_from_response(response)
                    async for event in _iter_sse(response):
                        yield event
            except httpx.TimeoutException as exc:
                raise AgentServiceUnavailable("Agent Service 事件流超时") from exc
            except httpx.HTTPError as exc:
                raise AgentServiceUnavailable("Agent Service 事件流不可用") from exc

async def _iter_sse(response: httpx.Response) -> AsyncIterator[SseEvent]:
    event_id: int | None = None
    event_name = "message"
    data_lines: list[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data_lines:
                raw = "\n".join(data_lines)
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    payload = {"raw": raw}
                yield SseEvent(
                    id=event_id,
                    event=event_name or "message",
                    data=payload if isinstance(payload, dict) else {"value": payload},
                )
            event_id = None
            event_name = "message"
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "id":
            try:
                event_id = int(value)
            except ValueError:
                event_id = None
        elif field == "event":
            event_name = value or "message"
        elif field == "data":
            data_lines.append(value)
    if data_lines:
        raw = "\n".join(data_lines)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw}
        yield SseEvent(
            id=event_id,
            event=event_name or "message",
            data=payload if isinstance(payload, dict) else {"value": payload},
        )

_client: AgentClient | None = None
_client_lock = threading.Lock()

def get_agent_client() -> AgentClient:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                settings = get_settings()
                _client = AgentClient(
                    settings.agent_service_url,
                    settings.agent_internal_token,
                    settings.agent_internal_timeout_seconds,
                )
    return _client

def reset_agent_client() -> None:
    """测试/配置热更新用；关闭底层连接池。"""
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
        _client = None
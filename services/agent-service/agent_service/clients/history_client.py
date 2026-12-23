"""API Service 历史消息导出客户端（Agent 侧）。

上下文是无状态的：每轮都要从 API Service 拉最近若干轮历史装回上下文，
避免 Agent 直连 API DB。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

from agent_service.agents.history_window import group_history
from agent_service.core.config import Settings, get_settings
from packages.contracts import HistoryPage

logger = logging.getLogger(__name__)

PAGE_SIZE = 200
MAX_PAGES = 20
DEFAULT_API_SERVICE_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT_SECONDS = 10.0

class HistoryFetchError(RuntimeError):
    """历史导出接口返回非 2xx 或无法解析。"""

    def __init__(self,message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status

@dataclass(frozen=True)
class HistoryFetchResult:
    """Paginated history plus an explicit completeness flag.

    ``complete=False`` means the export stopped before the API reported the end
    (for example it hit ``max_pages``). Callers must not treat such rows as the
    full conversation history.
    """

    rows: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    pages: int = 0

    @property
    def truncated(self) -> bool:
        return not self.complete

@dataclass(frozen=True)
class HistoryTurnsResult:
    """Paired turns plus the completeness of the underlying export."""

    turns: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    pages: int = 0
    source_rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def truncated(self) -> bool:
        return not self.complete

def _row(item: Any) -> dict[str, Any]:
    """把契约 DTO 转成 ``group_history`` 认识的扁平行。"""
    turn = getattr(item, "turn", None)
    return {
        "message_id": str(getattr(item, "message_id", "") or ""),
        **({"user_message_id": str(item.user_message_id)} if getattr(item, "user_message_id", None) else {}),
        "role": item.role,
        "content": item.content,
        "status": item.status,
        "created_at": getattr(item, "created_at", None),
        "request_id": str(getattr(item, "request_id", "") or ""),
        "meta": {"turn": int(turn)} if turn else {},
    }

class HistoryClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._client = client

    def _page(
        self,
        http: httpx.Client,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        cursor: uuid.UUID | None,
        page_size: int,
        exclude_request_id: uuid.UUID | None,
        after_turn: int | None = None,
    ) -> HistoryPage:
        params: dict[str, Any] = {"limit": int(page_size)}
        if cursor is not None:
            params["after_message_id"] = str(cursor)
        if after_turn is not None:
            params["after_turn"] = max(0, int(after_turn))
        if exclude_request_id is not None:
            params["exclude_request_id"] = str(exclude_request_id)
        response = http.get(
            f"/internal/v1/conversations/{conversation_id}/history",
            params=params,
            headers={
                "X-Internal-Token": self.token,
                "X-Tenant-Id": str(tenant_id),
                "X-User-Id": str(user_id),
            },
        )
        if response.status_code != 200:
            raise HistoryFetchError(
                f"history export failed: {response.status_code} {response.text[:200]}", status=response.status_code
            )
        return HistoryPage.model_validate(response.json())

    def fetch_rows(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        exclude_request_id: uuid.UUID | None = None,
        after_turn: int | None = None,
        page_size: int = PAGE_SIZE,
        max_pages: int = MAX_PAGES,
    ) -> HistoryFetchResult:
        """分页导出历史；``after_turn`` 非空时只取轮次更大的消息。

        轮次作为增量边界保证一轮的两条消息同时进入或同时不进入结果集；
        ``after_message_id`` 只承担页内翻页。
        """
        rows: list[dict[str, Any]] = []
        cursor: uuid.UUID | None = None
        pages = 0
        http = self._client or httpx.Client(
            base_url=self.base_url, timeout=self.timeout
        )
        try:
            for _ in range(max(1, int(max_pages))):
                page = self._page(
                    http,
                    tenant_id,
                    user_id,
                    conversation_id,
                    cursor,
                    page_size,
                    exclude_request_id,
                    after_turn,
                )
                pages += 1
                rows.extend(_row(item) for item in page.items)
                cursor = page.next_after_message_id
                if not page.has_more:
                    return HistoryFetchResult(rows=rows, complete=True, pages=pages)
                if cursor is None:
                    logger.warning(
                        "history export has_more without cursor for conversation %s",
                        conversation_id,
                    )
                    return HistoryFetchResult(
                        rows=rows, complete=False, pages=pages
                    )
            logger.warning(
                "history export truncated at %s pages for conversation %s",
                max_pages,
                conversation_id,
            )
            return HistoryFetchResult(rows=rows, complete=False, pages=pages)
        finally:
            if self._client is None:
                http.close()

    def fetch_messages_by_ids(
        self, tenant_id: uuid.UUID, user_id: uuid.UUID, conversation_id: uuid.UUID,
        ids: list[str],
    ) -> list[dict[str, Any]]:
        if not ids:
            return []
        http = self._client or httpx.Client(base_url=self.base_url, timeout=min(self.timeout, 3.0))
        try:
            response = http.post(
                "/internal/v1/messages/by-ids",
                headers={
                    "X-Internal-Token": self.token,
                    "X-Tenant-Id": str(tenant_id),
                    "X-User-Id": str(user_id),
                },
                json={"conversation_id": str(conversation_id), "message_ids": ids, "limit": len(ids)},
            )
            response.raise_for_status()
            requested = set(ids)
            return [row for row in response.json()["items"] if row.get("id") in requested]
        finally:
            if self._client is None:
                http.close()

    def search_messages(
        self, tenant_id: uuid.UUID, user_id: uuid.UUID, conversation_id: uuid.UUID,
        *, message_ids: list[str] | None = None, query: str | None = None,
        limit: int = 10, exclude_request_id: uuid.UUID | None = None,
        after_message_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Return structured outcomes without exposing upstream exceptions to the LLM."""
        def empty(status):
            return {"status": status, "count": 0, "items": [], "truncated": False,
                    "truncation_reasons": [], "has_more": False, "next_after_message_id": None}

        http = self._client or httpx.Client(base_url=self.base_url, timeout=min(self.timeout, 3.0))
        try:
            response = http.post(
                f"/internal/v1/conversations/{conversation_id}/messages/search",
                headers={
                    "X-Internal-Token": self.token,
                    "X-Tenant-Id": str(tenant_id),
                    "X-User-Id": str(user_id),
                },
                json={
                    "message_ids": [str(i) for i in (message_ids or [])],
                    "query": query,
                    "limit": limit,
                    **({"exclude_request_id": str(exclude_request_id)} if exclude_request_id else {}),
                    **({"after_message_id": str(after_message_id)} if after_message_id else {}),
                },
            )
            if response.status_code in (400, 422):
                return empty("invalid_argument")
            if response.status_code in (401, 403, 404):
                return empty("forbidden")
            if response.status_code != 200:
                return empty("service_unavailable")
            data = response.json()
            if (not isinstance(data, dict) or data.get("status") not in {"ok", "truncated", "not_found"}
                    or not isinstance(data.get("items"), list) or len(data["items"]) > limit
                    or not all(isinstance(row, dict) and isinstance(row.get("id"), str)
                               and isinstance(row.get("content"), str)
                               and row.get("role") in ("user", "assistant") for row in data["items"])):
                return empty("service_unavailable")
            if message_ids:
                requested = {str(uuid.UUID(str(i))) for i in message_ids}
                # Fail closed if the response does not correspond to this exact lookup.
                if any(row["id"] not in requested for row in data["items"]):
                    return empty("service_unavailable")
            return data
        except (httpx.HTTPError, ValueError, TypeError):
            return empty("service_unavailable")
        finally:
            if self._client is None:
                http.close()



def _client_for(settings: Settings | None) -> HistoryClient:
    resolved = settings or get_settings()
    return HistoryClient(
        str(getattr(resolved, "api_service_url", "") or DEFAULT_API_SERVICE_URL),
        str(getattr(resolved, "agent_internal_token", "")),
        timeout=float(
            getattr(resolved, "agent_internal_timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
            or DEFAULT_TIMEOUT_SECONDS
        ),
    )

def fetch_history_rows(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    exclude_request_id: uuid.UUID | None = None,
    after_turn: int | None = None,
    max_pages: int = MAX_PAGES,
    settings: Settings | None = None,
) -> HistoryFetchResult:
    return _client_for(settings).fetch_rows(
        tenant_id,
        user_id,
        conversation_id,
        exclude_request_id=exclude_request_id,
        after_turn=after_turn,
        max_pages=max_pages,
    )

def load_history_turns(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    exclude_request_id: uuid.UUID,
    max_turns: int | None = None,
    *,
    settings: Settings | None = None,
) -> HistoryTurnsResult:
    """按需拉取历史并配对成轮次，供每轮的上下文窗口使用。

    默认不截断轮次；``complete`` 透传分页是否读完，调用方据此判断本轮窗口
    是否覆盖了完整历史。
    """
    fetched = fetch_history_rows(
        tenant_id,
        user_id,
        conversation_id,
        exclude_request_id=exclude_request_id,
        settings=settings,
    )
    return HistoryTurnsResult(
        turns=group_history(fetched.rows, max_turns=max_turns),
        complete=fetched.complete,
        pages=fetched.pages,
        source_rows=fetched.rows,
    )
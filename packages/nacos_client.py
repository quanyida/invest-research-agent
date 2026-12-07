"""Nacos 3.3 AI Registry 的最小客户端。

只封装登录、统一资源搜索、Skill 下载和 MCP 详情四类调用；Agent 与 API 服务
共用，避免 Nacos API 变更扩散到业务代码。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

class NacosError(RuntimeError):
    pass

def _normalize_base(server_addr: str, context_path: str = "") -> str:
    addr = str(server_addr or "").strip()
    if not addr:
        raise NacosError("NACOS_SERVER_ADDR is empty")
    if "://" not in addr:
        addr = "http://" + addr
    parsed = urlparse(addr)
    scheme = parsed.scheme or "http"
    netloc = parsed.netloc or parsed.path
    path = parsed.path if parsed.netloc else ""
    ctx = str(context_path or "").strip()
    if ctx and not ctx.startswith("/"):
        ctx = "/" + ctx
    if ctx and path.startswith(ctx):
        path = path[len(ctx):]
    base = f"{scheme}://{netloc}{path}".rstrip("/")
    if ctx and not base.endswith(ctx):
        base += ctx
    return base.rstrip("/")

def _csv_values(raw: str) -> list[str]:
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]
def _unwrap(payload: Any) -> Any:
    """Nacos 返回 Result<T>；兼容直接返回 data 的服务端版本。"""
    if isinstance(payload, dict) and "data" in payload and (
        "code" in payload or "message" in payload
    ):
        return payload.get("data")
    return payload

def _page_items(payload: Any) -> list[dict[str, Any]]:
    data = _unwrap(payload)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("pageItems", "items", "resources", "records", "list"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []

class NacosClient:
    def __init__(
        self,
        server_addr: str,
        *,
        context_path: str = "/nacos",
        namespace: str = "",
        username: str = "",
        password: str = "",
        access_token: str = "",
        timeout: float = 3.0,
    ) -> None:
        self.base_url = _normalize_base(server_addr, context_path)
        self.namespace = str(namespace or "").strip()
        self.username = str(username or "").strip()
        self.password = str(password or "")
        self.access_token = str(access_token or "").strip()
        self.timeout = max(0.5, float(timeout or 3.0))
        self._token_expires_at = 0.0
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _params(
        self, params: dict[str, Any] | list[tuple[str, Any]] | None = None
    ) -> list[tuple[str, Any]]:
        if isinstance(params, dict):
            values = [(key, value) for key, value in params.items() if value is not None]
        else:
            values = [(key, value) for key, value in (params or []) if value is not None]
        keys = {key for key, _ in values}
        if self.namespace and "namespaceId" not in keys:
            values.append(("namespaceId", self.namespace))
        return values

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def login(self, *, force: bool = False) -> str:
        if not force and self.access_token and time.time() < self._token_expires_at:
            return self.access_token
        if not self.username or not self.password:
            if self.access_token:
                return self.access_token
            return ""
        with self._lock:
            if not force and self.access_token and time.time() < self._token_expires_at:
                return self.access_token
            url = f"{self.base_url}/v3/auth/user/login"
            try:
                response = httpx.post(
                    url,
                    data={"username": self.username, "password": self.password},
                    timeout=self.timeout,
                )
                response.raise_for_status()
                data = _unwrap(response.json())
            except Exception as exc:  # noqa: BLE001
                raise NacosError(f"nacos login failed: {type(exc).__name__}") from exc
            if not isinstance(data, dict):
                raise NacosError("nacos login returned invalid payload")
            token = str(data.get("accessToken") or "").strip()
            if not token:
                raise NacosError("nacos login returned no accessToken")
            ttl = float(data.get("tokenTtl") or 0)
            self.access_token = token
            self._token_expires_at = time.time() + max(30.0, ttl - 30.0) if ttl else time.time() + 1800.0
            return token

    def get(
        self,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
        timeout: float | None = None,
        raw: bool = False,
        retry_auth: bool = True,
    ) -> Any:
        if not path.startswith("/"):
            path = "/" + path
        url = f"{self.base_url}{path}"
        response = httpx.get(
            url,
            params=self._params(params),
            headers=self._headers(),
            timeout=timeout or self.timeout,
            follow_redirects=True,
        )
        if response.status_code in {401, 403} and retry_auth and self.username:
            self.login(force=True)
            return self.get(
                path,
                params=params,
                timeout=timeout,
                raw=raw,
                retry_auth=False,
            )
        if response.status_code == 304:
            return response
        response.raise_for_status()
        return response if raw else response.json()

    def search_resources(
        self,
        *,
        resource_types: str = "skill,mcp",
        query: str = "",
        limit: int = 200,
        cursor: str = "",
        tags_all: str = "",
        capabilities_any: str = "",
    ) -> list[dict[str, Any]]:
        wanted = max(1, int(limit))
        collected: list[dict[str, Any]] = []
        next_cursor = cursor
        seen_cursors: set[str] = set()
        while len(collected) < wanted:
            values: list[tuple[str, Any]] = [
                ("resourceTypes", value) for value in _csv_values(resource_types)
            ]
            if query:
                values.append(("query", query))
            values.extend(("tagsAll", value) for value in _csv_values(tags_all))
            values.extend(
                ("capabilitiesAny", value) for value in _csv_values(capabilities_any)
            )
            if next_cursor:
                values.append(("cursor", next_cursor))
            values.append(("limit", min(100, wanted - len(collected))))
            payload = self.get("/v3/client/ai/resources/search", params=values)
            items = _page_items(payload)
            collected.extend(items)
            data = _unwrap(payload)
            next_cursor = (
                str(data.get("nextCursor") or "").strip()
                if isinstance(data, dict)
                else ""
            )
            if not next_cursor or not items or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
        return collected[:wanted]

    def download_skill(
        self,
        name: str,
        *,
        version: str = "",
        label: str = "",
        md5: str = "",
        etag: str = "",
        timeout: float | None = None,
        retry_auth: bool = True,
    ) -> httpx.Response:
        headers = self._headers()
        if etag:
            headers["If-None-Match"] = etag
        response = httpx.get(
            f"{self.base_url}/v3/client/ai/skills",
            params=self._params(
                {
                    "name": name,
                    "version": version or None,
                    "label": label or None,
                    "md5": md5 or None,
                }
            ),
            headers=headers,
            timeout=timeout or max(self.timeout, 10.0),
            follow_redirects=True,
        )
        if response.status_code in {401, 403} and retry_auth and self.username:
            self.login(force=True)
            return self.download_skill(
                name,
                version=version,
                label=label,
                md5=md5,
                etag=etag,
                timeout=timeout,
                retry_auth=False,
            )
        if response.status_code == 304:
            return response
        response.raise_for_status()
        return response

    def mcp_detail(self, name: str, *, version: str = "") -> dict[str, Any]:
        payload = self.get(
            "/v3/client/ai/mcp",
            params={"mcpName": name, "version": version or None},
            timeout=max(self.timeout, 5.0),
        )
        data = _unwrap(payload)
        if not isinstance(data, dict):
            raise NacosError(f"invalid mcp detail for {name}")
        return data
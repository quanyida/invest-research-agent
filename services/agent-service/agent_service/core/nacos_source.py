"""Nacos 3.3 AI Registry 能力源。

职责只有三件事：
1. 从统一资源搜索拉取 Skill / MCP 目录；
2. 把 Skill ZIP 安全物化到本地缓存；
3. 把 MCP 详情转换为 ``MCPServerConfig``，交给 MCPManager 热应用。

Nacos 不可用时使用上一次成功快照，不阻塞 Agent 启动。这里不包含任何
iFinD / Tushare / Web 的地址、token 或工具白名单。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from packages.env import ROOT
from packages.nacos_client import NacosClient, NacosError
from agent_service.mcp.manager import MCPServerConfig

logger = logging.getLogger(__name__)

_STATE_VERSION = 1

@dataclass
class SkillRef:
    name: str
    version: str = ""
    md5: str = ""
    etag: str = ""
    revision: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)

@dataclass
class CapabilitySnapshot:
    skills: dict[str, SkillRef] = field(default_factory=dict)
    mcp_configs: list[MCPServerConfig] = field(default_factory=list)
    updated_at: float = 0.0

class NacosCapabilitySource:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.enabled = bool(getattr(settings, "nacos_enabled", False))
        cache_dir = str(getattr(settings, "nacos_cache_dir", "") or "").strip()
        self.cache_dir = Path(cache_dir) if cache_dir else ROOT / ".cache" / "nacos"
        self.skill_root = self.cache_dir / "skills"
        self._state_path = self.cache_dir / "state.json"
        self._client = NacosClient(
            str(getattr(settings, "nacos_server_addr", "") or ""),
            context_path=str(getattr(settings, "nacos_context_path", "/nacos") or "/nacos"),
            namespace=str(getattr(settings, "nacos_namespace", "") or ""),
            username=str(getattr(settings, "nacos_username", "") or ""),
            password=str(getattr(settings, "nacos_password", "") or ""),
            access_token=str(getattr(settings, "nacos_access_token", "") or ""),
            timeout=float(getattr(settings, "nacos_timeout_seconds", 3.0) or 3.0),
        )
        self._lock = threading.Lock()
        self._last_refresh = 0.0
        self._detail_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._snapshot = CapabilitySnapshot()
        self._degraded = False
        self._last_error = ""
        self.skill_root.mkdir(parents=True, exist_ok=True)
        self._load_state()

    # ------------------------------------------------------------------ state
    def _load_state(self) -> None:
        try:
            raw = self._state_path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        skills: dict[str, SkillRef] = {}
        for name, item in (data.get("skills") or {}).items():
            if not isinstance(item, dict):
                continue
            skills[str(name)] = SkillRef(
                name=str(name),
                version=str(item.get("version") or ""),
                md5=str(item.get("md5") or ""),
                etag=str(item.get("etag") or ""),
                revision=str(item.get("revision") or ""),
                description=str(item.get("description") or ""),
                tags=[str(value) for value in item.get("tags") or []],
                capabilities=[str(value) for value in item.get("capabilities") or []],
            )
        configs: list[MCPServerConfig] = []
        for item in data.get("mcp_configs") or []:
            try:
                configs.append(_config_from_payload(item))
            except Exception:  # noqa: BLE001 - 单条坏配置不能影响启动
                logger.warning("nacos_state_mcp_invalid", exc_info=True)
        self._snapshot = CapabilitySnapshot(
            skills=skills,
            mcp_configs=configs,
            updated_at=float(data.get("updated_at") or 0.0),
        )
        self.skill_root.mkdir(parents=True, exist_ok=True)

    def _save_state(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        data = {
            "version": _STATE_VERSION,
            "updated_at": self._snapshot.updated_at,
            "skills": {
                name: {
                    "version": ref.version,
                    "md5": ref.md5,
                    "etag": ref.etag,
                    "revision": ref.revision,
                    "description": ref.description,
                    "tags": ref.tags,
                    "capabilities": ref.capabilities,
                }
                for name, ref in self._snapshot.skills.items()
            },
            "mcp_configs": [_config_to_payload(item) for item in self._snapshot.mcp_configs],
        }
        temp = self._state_path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self._state_path)

    # ---------------------------------------------------------------- public
    @property
    def degraded(self) -> bool:
        return self._degraded

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def updated_at(self) -> float:
        return self._snapshot.updated_at

    def mcp_configs(self) -> list[MCPServerConfig]:
        return list(self._snapshot.mcp_configs)

    def skill_refs(self) -> list[SkillRef]:
        return list(self._snapshot.skills.values())

    def catalog(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for ref in self._snapshot.skills.values():
            rows.append(
                {
                    "name": ref.name,
                    "kind": "skill",
                    "version": ref.version,
                    "description": ref.description,
                    "tags": list(ref.tags),
                    "capabilities": list(ref.capabilities),
                }
            )
        for config in self._snapshot.mcp_configs:
            rows.append(
                {
                    "name": config.name,
                    "kind": "mcp",
                    "version": "",
                    "description": "",
                    "tags": [],
                    "capabilities": [],
                }
            )
        return rows

    def refresh(self, *, force: bool = False) -> bool:
        """拉取一次目录；返回是否发生了需要重扫 Skill 的变化。"""
        if not self.enabled:
            return False
        ttl = float(getattr(self.settings, "nacos_catalog_ttl_seconds", 5.0) or 5.0)
        now = time.monotonic()
        if not force and self._last_refresh and now - self._last_refresh < ttl:
            return False
        with self._lock:
            now = time.monotonic()
            if not force and self._last_refresh and now - self._last_refresh < ttl:
                return False
            self._last_refresh = now
            try:
                items = self._client.search_resources(limit=200)
            except Exception as exc:  # noqa: BLE001 - 控制面故障必须降级
                self._degraded = True
                self._last_error = type(exc).__name__
                logger.warning("nacos_catalog_failed type=%s", type(exc).__name__)
                return False
            self._degraded = False
            self._last_error = ""
            previous_mcp = list(self._snapshot.mcp_configs)
            skills_changed = self._sync_skills(items)
            mcp_configs = self._sync_mcp(items)
            mcp_changed = _configs_signature(previous_mcp) != _configs_signature(
                mcp_configs
            )
            self._snapshot.mcp_configs = mcp_configs
            self._snapshot.updated_at = time.time()
            try:
                self._save_state()
            except OSError:
                logger.warning("nacos_state_save_failed", exc_info=True)
            return skills_changed or mcp_changed

    # ---------------------------------------------------------------- skills
    def _apply_metadata(self, ref: SkillRef, item: dict[str, Any]) -> bool:
        changed = False
        description = str(item.get("description") or "").strip()
        if description and ref.description != description:
            ref.description = description
            changed = True
        tags = [str(value) for value in item.get("tags") or []]
        if tags and ref.tags != tags:
            ref.tags = tags
            changed = True
        capabilities = [str(value) for value in item.get("capabilities") or []]
        if capabilities and ref.capabilities != capabilities:
            ref.capabilities = capabilities
            changed = True
        return changed
    def _sync_skills(self, items: list[dict[str, Any]]) -> bool:
        changed = False
        seen: set[str] = set()
        for item in items:
            if str(item.get("resourceType") or "").lower() != "skill":
                continue
            name = str(item.get("resourceName") or item.get("name") or "").strip()
            if not name:
                continue
            seen.add(name)
            version = str(item.get("resourceVersion") or item.get("version") or "").strip()
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            md5 = str(metadata.get("md5") or item.get("md5") or "").strip()
            revision = str(
                item.get("resourceVersion")
                or metadata.get("revision")
                or item.get("updateTime")
                or metadata.get("updateTime")
                or md5
                or ""
            ).strip()
            ref = self._snapshot.skills.get(name)
            if (
                ref is not None
                and ref.version == version
                and (not md5 or ref.md5 == md5)
                and (not revision or ref.revision == revision)
            ):
                if not (self.skill_root / _safe_dir(name)).exists():
                    ref = None
                else:
                    if self._apply_metadata(ref, item):
                        changed = True
                    continue
            if ref is None:
                ref = SkillRef(name=name)
            try:
                downloaded = self._download_skill(name, version=version, md5=md5, ref=ref)
            except Exception as exc:  # noqa: BLE001 - 单个 Skill 失败不影响其他
                logger.warning(
                    "nacos_skill_failed name=%s type=%s", name, type(exc).__name__
                )
                continue
            ref.version = version
            self._apply_metadata(ref, item)
            if downloaded is not None:
                ref.md5 = downloaded.get("md5") or ref.md5
                ref.etag = downloaded.get("etag") or ref.etag
                if downloaded.get("version"):
                    ref.version = str(downloaded["version"])
                changed = True
            ref.revision = revision or ref.revision
            self._snapshot.skills[name] = ref

        # 只在目录返回了内容时清理已下线 Skill；避免索引暂时为空误删本地缓存。
        if seen:
            for name in list(self._snapshot.skills):
                if name in seen:
                    continue
                self._snapshot.skills.pop(name, None)
                shutil.rmtree(self.skill_root / _safe_dir(name), ignore_errors=True)
                changed = True
        return changed

    def _download_skill(
        self,
        name: str,
        *,
        version: str,
        md5: str,
        ref: SkillRef,
    ) -> dict[str, str] | None:
        timeout = float(getattr(self.settings, "nacos_detail_timeout_seconds", 10.0) or 10.0)
        response = self._client.download_skill(
            name,
            version=version,
            md5=md5,
            etag=ref.etag,
            timeout=timeout,
        )
        if response.status_code == 304:
            return None
        body = response.content or b""
        max_bytes = int(getattr(self.settings, "nacos_skill_max_bytes", 2 * 1024 * 1024))
        if len(body) > max_bytes:
            raise NacosError(f"skill zip too large: {len(body)} bytes")
        self._materialize(name, body)
        return {
            "md5": str(response.headers.get("X-Nacos-Skill-Md5") or md5 or ""),
            "etag": str(response.headers.get("ETag") or ""),
            "version": str(response.headers.get("X-Nacos-Skill-Resolved-Version") or version or ""),
        }

    def _materialize(self, name: str, body: bytes) -> None:
        if not body:
            raise NacosError("empty skill zip")
        target = self.skill_root / _safe_dir(name)
        staging = self.skill_root / f".staging-{uuid.uuid4().hex}"
        staging.mkdir(parents=True, exist_ok=True)
        try:
            total = 0
            with zipfile.ZipFile(BytesIO(body)) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    relative = _safe_zip_path(info.filename)
                    if _is_symlink(info):
                        raise NacosError(f"symlink not allowed: {info.filename}")
                    total += int(info.file_size or 0)
                    if total > int(getattr(self.settings, "nacos_skill_max_bytes", 2 * 1024 * 1024)) * 4:
                        raise NacosError("skill zip expands too large")
                    destination = staging / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, destination.open("wb") as sink:
                        shutil.copyfileobj(source, sink)
            skill_files = sorted(
                staging.rglob("SKILL.md"), key=lambda path: len(path.relative_to(staging).parts)
            )
            if not skill_files:
                raise NacosError("skill zip has no SKILL.md")
            source_dir = skill_files[0].parent
            final_tmp = self.skill_root / f".final-{uuid.uuid4().hex}"
            shutil.copytree(source_dir, final_tmp)
            if target.exists():
                shutil.rmtree(target)
            os.replace(final_tmp, target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    # ------------------------------------------------------------------- mcp
    def _sync_mcp(self, items: list[dict[str, Any]]) -> list[MCPServerConfig]:
        configs: list[MCPServerConfig] = []
        previous = {config.name: config for config in self._snapshot.mcp_configs}
        for item in items:
            if str(item.get("resourceType") or "").lower() != "mcp":
                continue
            name = str(item.get("resourceName") or item.get("name") or "").strip()
            if not name:
                continue
            version = str(item.get("resourceVersion") or item.get("version") or "").strip()
            detail = self._mcp_detail(name, version=version)
            if not detail:
                if name in previous:
                    configs.append(previous[name])
                continue
            try:
                config = _config_from_detail(name, detail, self.settings)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "nacos_mcp_invalid name=%s type=%s", name, type(exc).__name__
                )
                if name in previous:
                    configs.append(previous[name])
                continue
            if config is not None:
                configs.append(config)
        return configs

    def _mcp_detail(self, name: str, *, version: str) -> dict[str, Any] | None:
        now = time.monotonic()
        ttl = float(getattr(self.settings, "nacos_detail_ttl_seconds", 300.0) or 300.0)
        cache_key = f"{name}@{version}"
        cached = self._detail_cache.get(cache_key)
        if cached is not None and now - cached[0] < ttl:
            return cached[1]
        try:
            detail = self._client.mcp_detail(name, version=version)
        except Exception as exc:  # noqa: BLE001
            if cached is not None:
                logger.warning(
                    "nacos_mcp_detail_failed name=%s type=%s; using cache",
                    name,
                    type(exc).__name__,
                )
                return cached[1]
            logger.warning(
                "nacos_mcp_detail_failed name=%s type=%s", name, type(exc).__name__
            )
            return None
        self._detail_cache[cache_key] = (now, detail)
        return detail

def _safe_dir(name: str) -> str:
    value = "".join(
        char if char.isalnum() or char in {"-", "_", "."} else "_" for char in str(name)
    ).strip("._")
    return value or "skill"

def _safe_zip_path(filename: str) -> Path:
    raw = str(filename or "").replace("\\", "/")
    path = PurePosixPath(raw)
    if path.is_absolute() or ":" in raw:
        raise NacosError(f"absolute zip path not allowed: {filename}")
    parts = [part for part in path.parts if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise NacosError(f"zip path traversal not allowed: {filename}")
    if not parts:
        raise NacosError("empty zip entry")
    return Path(*parts)

def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o777777
    return stat.S_ISLNK(mode)

def _config_from_payload(payload: dict[str, Any]) -> MCPServerConfig:
    return MCPServerConfig(
        name=str(payload["name"]),
        transport=str(payload.get("transport") or "http"),
        url=str(payload.get("url") or ""),
        headers={str(k): str(v) for k, v in (payload.get("headers") or {}).items()},
        command=str(payload.get("command") or ""),
        args=tuple(str(item) for item in payload.get("args") or []),
        env={str(k): str(v) for k, v in (payload.get("env") or {}).items()},
        cwd=str(payload.get("cwd") or ""),
        enabled=bool(payload.get("enabled", True)),
        enable_tools=tuple(str(item) for item in payload.get("enable_tools") or []),
        disable_tools=tuple(str(item) for item in payload.get("disable_tools") or []),
        read_only_tools=tuple(str(item) for item in payload.get("read_only_tools") or []),
        write_tools=tuple(str(item) for item in payload.get("write_tools") or []),
        timeout_seconds=float(payload.get("timeout_seconds") or 30.0),
        connect_timeout_seconds=float(payload.get("connect_timeout_seconds") or 10.0),
        is_stateful=bool(payload.get("is_stateful", True)),
    )

def _configs_signature(configs: list[MCPServerConfig]) -> tuple[str, ...]:
    return tuple(
        sorted(
            json.dumps(_config_to_payload(item), ensure_ascii=False, sort_keys=True)
            for item in configs
        )
    )

def _config_to_payload(config: MCPServerConfig) -> dict[str, Any]:
    return {
        "name": config.name,
        "transport": config.transport,
        "url": config.url,
        "headers": dict(config.headers),
        "command": config.command,
        "args": list(config.args),
        "env": dict(config.env),
        "cwd": config.cwd,
        "enabled": config.enabled,
        "enable_tools": list(config.enable_tools),
        "disable_tools": list(config.disable_tools),
        "read_only_tools": list(config.read_only_tools),
        "write_tools": list(config.write_tools),
        "timeout_seconds": config.timeout_seconds,
        "connect_timeout_seconds": config.connect_timeout_seconds,
        "is_stateful": config.is_stateful,
    }

def _first_text(mapping: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = mapping.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""

def _header_pairs(source: Any) -> list[tuple[str, str]]:
    """兼容 Nacos 的 key-value 数组和早期对象两种 header 表示。"""

    if isinstance(source, dict):
        return [(str(key), str(value)) for key, value in source.items() if value is not None]
    if isinstance(source, list):
        pairs: list[tuple[str, str]] = []
        for item in source:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("key")
            value = item.get("value")
            if name and value is not None:
                pairs.append((str(name), str(value)))
        return pairs
    return []

def _endpoint_url(config: dict[str, Any]) -> str:
    endpoint = _first_text(
        config,
        "frontEndpoint",
        "frontendEndpoint",
        "endpoint",
        "url",
        "address",
        "serverUrl",
    )
    if not endpoint:
        data = config.get("endpointData")
        if isinstance(data, str):
            endpoint = data.strip()
    if not endpoint:
        return ""
    protocol = _first_text(config, "protocol", "transport").lower()
    if "://" not in endpoint:
        scheme = "https" if protocol in {"https", "https-sse", "https-streamable"} else "http"
        endpoint = f"{scheme}://{endpoint}"
    path = _first_text(config, "path")
    if path:
        suffix = path if path.startswith("/") else f"/{path}"
        if not endpoint.rstrip("/").endswith(suffix):
            endpoint = endpoint.rstrip("/") + suffix
    return endpoint

def _tool_permissions(detail: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """从 Nacos toolSpec 读取工具级只读/写声明。"""

    spec = detail.get("toolSpec")
    if not isinstance(spec, dict):
        spec = detail.get("toolSpecification")
    tools = spec.get("tools") if isinstance(spec, dict) else None
    read_only: list[str] = []
    writable: list[str] = []
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("toolName") or "").strip()
        if not name:
            continue
        annotations = item.get("annotations")
        annotations = annotations if isinstance(annotations, dict) else {}
        hint = annotations.get("readOnlyHint")
        if hint is None:
            hint = annotations.get("read_only_hint")
        if hint is True and name not in read_only:
            read_only.append(name)
        elif hint is False and name not in writable:
            writable.append(name)
    return tuple(read_only), tuple(writable)

def _config_from_detail(
    name: str,
    detail: dict[str, Any],
    settings: Any,
) -> MCPServerConfig | None:
    remote = detail.get("remoteServerConfig")
    remote = remote if isinstance(remote, dict) else {}
    local = detail.get("localServerConfig")
    local = local if isinstance(local, dict) else {}

    headers: dict[str, str] = {}
    for source in (detail.get("headers"), remote.get("headers")):
        for key, value in _header_pairs(source):
            headers[key] = value

    fronts = remote.get("frontEndpointConfigList") or remote.get("frontendEndpointConfigList")
    if not isinstance(fronts, list):
        fronts = []
    url = ""
    for item in fronts:
        if not isinstance(item, dict):
            continue
        url = _endpoint_url(item)
        if url:
            for key, value in _header_pairs(item.get("headers")):
                headers.setdefault(key, value)
            break
    if not url:
        url = _endpoint_url(remote) or _endpoint_url(detail)

    command = _first_text(local, "command", "cmd")
    args = local.get("args") if isinstance(local.get("args"), list) else []
    env = local.get("env") if isinstance(local.get("env"), dict) else {}

    if not url and not command:
        logger.warning("nacos_mcp_no_endpoint name=%s", name)
        return None

    disable_tools: list[str] = []
    tools_meta = detail.get("toolsMeta")
    if isinstance(tools_meta, dict):
        for tool_name, meta in tools_meta.items():
            if isinstance(meta, dict) and meta.get("enabled") is False:
                disable_tools.append(str(tool_name))
    elif isinstance(tools_meta, list):
        for meta in tools_meta:
            if isinstance(meta, dict) and meta.get("enabled") is False:
                tool_name = meta.get("name") or meta.get("toolName")
                if tool_name:
                    disable_tools.append(str(tool_name))

    timeout = float(getattr(settings, "tool_timeout_seconds", 30.0) or 30.0)
    read_only_tools, write_tools = _tool_permissions(detail)
    return MCPServerConfig(
        name=name,
        transport="stdio" if command and not url else "http",
        url=url,
        headers=headers,
        command=command,
        args=tuple(str(item) for item in args),
        env={str(k): str(v) for k, v in env.items()},
        enabled=bool(detail.get("enabled", True)),
        disable_tools=tuple(disable_tools),
        read_only_tools=read_only_tools,
        write_tools=write_tools,
        timeout_seconds=timeout,
        connect_timeout_seconds=float(
            getattr(settings, "mcp_connect_timeout_seconds", 10.0) or 10.0
        ),
        is_stateful=bool(detail.get("isStateful", detail.get("stateful", True))),
    )

_SOURCE: NacosCapabilitySource | None = None

def get_capability_source(settings: Any = None) -> NacosCapabilitySource:
    global _SOURCE
    if _SOURCE is None:
        if settings is None:
            from agent_service.core.config import get_settings

            settings = get_settings()
        _SOURCE = NacosCapabilitySource(settings)
    return _SOURCE

def reset_capability_source(source: NacosCapabilitySource | None = None) -> None:
    global _SOURCE
    _SOURCE = source
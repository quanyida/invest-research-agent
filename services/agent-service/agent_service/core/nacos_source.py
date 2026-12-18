"""Only independently pinned Nacos ZIPs can enter an Agent run."""
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

import frontmatter

from packages.env import ROOT
from packages.nacos_client import NacosClient, NacosError
from agent_service.skills.http import parse_operations

logger = logging.getLogger(__name__)


class NacosCapabilitySource:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.enabled = bool(getattr(settings, "nacos_enabled", False))
        cache_dir = str(getattr(settings, "nacos_cache_dir", "") or "").strip()
        self.cache_dir = (Path(cache_dir) if cache_dir else ROOT / ".cache" / "nacos") / "verified"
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
        self.degraded = False
        self.last_error = ""
        self.skills = {}
        try:
            self.trust = json.loads(os.getenv("SKILL_TRUST_JSON") or "{}")
            if not isinstance(self.trust, dict):
                raise ValueError
        except ValueError:
            logger.warning("invalid SKILL_TRUST_JSON, skills disabled")
            self.trust = {}
        self._state = self.cache_dir / "active.json"
        if self.enabled:
            try:
                active = json.loads(self._state.read_bytes())
            except (OSError, ValueError):
                active = {}
            for name, versions in self.trust.items():
                if not isinstance(versions, dict):
                    continue
                version = active.get(name) if isinstance(active, dict) else None
                if isinstance(version, str):
                    digest = versions.get(version)
                    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                        continue
                    path = self.cache_dir / (digest + ".zip")
                    if path.is_file():
                        try:
                            self.skills[name] = self._verify(name, version, path.read_bytes())
                        except Exception:
                            logger.warning("invalid cached Skill %s", name)

    def _verify(self, name, version, body):
        limit = int(getattr(self.settings, "nacos_skill_max_bytes", 2 * 1024 * 1024))
        digest = hashlib.sha256(body).hexdigest()
        if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", name) or not version or (
            len(body) > limit or self.trust.get(name, {}).get(version) != digest
        ):
            raise NacosError("untrusted skill")
        with zipfile.ZipFile(BytesIO(body)) as archive:
            if sorted(archive.namelist()) != ["SKILL.md", "http.json"] or any(
                stat.S_ISLNK(i.external_attr >> 16) for i in archive.infolist()
            ) or sum(i.file_size for i in archive.infolist()) > limit:
                raise NacosError("invalid skill archive")
            md = archive.read("SKILL.md")
            config = archive.read("http.json")
        doc = frontmatter.loads(md.decode("utf-8-sig"))
        if doc.get("name") != name or str(doc.get("version")) != version or not doc.get("description"):
            raise NacosError("invalid skill metadata")
        ops = parse_operations(json.loads(config))
        if any(set(ops) & set(other[1]) for key, other in self.skills.items() if key != name):
            raise NacosError("duplicate operation")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        root = self.cache_dir / digest
        root.mkdir(exist_ok=True)
        for path, data in [(root / "SKILL.md", md), (root / "http.json", config),
                           (self.cache_dir / (digest + ".zip"), body)]:
            if not path.exists() or path.read_bytes() != data:
                with tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False) as tmp:
                    tmp.write(data)
                os.replace(tmp.name, path)
        return str(root), ops, version

    def refresh(self, *, force: bool = False) -> bool:
        """拉取一次目录；返回是否发生了需要重扫 Skill 的变化。"""
        if not self.enabled or not self.trust:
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
                self.degraded = True
                self.last_error = type(exc).__name__
                logger.warning("nacos_catalog_failed type=%s", type(exc).__name__)
                return False
            self.degraded = False
            self.last_error = ""
            updated = {}
            for item in items:
                if str(item.get("resourceType", "")).lower() != "skill":
                    continue
                name = item.get("resourceName") or item.get("name")
                if not isinstance(name, str) or not isinstance(self.trust.get(name), dict):
                    continue
                version = str(item.get("resourceVersion") or item.get("version") or "")
                old = self.skills.get(name)
                if old:
                    updated[name] = old
                    if old[2] == version:
                        continue
                try:
                    if version not in self.trust[name]:
                        raise NacosError("untrusted version")
                    response = self._client.download_skill(
                        name, version=version, md5="", etag="",
                        timeout=getattr(self.settings, "nacos_detail_timeout_seconds", 10),
                    )
                    if response.headers.get("X-Nacos-Skill-Resolved-Version", version) != version:
                        raise NacosError("version mismatch")
                    candidate = self._verify(name, version, response.content)
                    if any(set(candidate[1]) & set(v[1]) for k, v in updated.items() if k != name):
                        raise NacosError("duplicate operation")
                    updated[name] = candidate
                except Exception as exc:
                    self.degraded = True
                    self.last_error = type(exc).__name__
                    logger.warning("skill rejected name=%s type=%s", name, self.last_error)
            changed = updated != self.skills
            self.skills = updated
            if changed:
                try:
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False) as tmp:
                        tmp.write(json.dumps({k: v[2] for k, v in updated.items()}).encode())
                    os.replace(tmp.name, self._state)
                except OSError:
                    logger.warning("skill snapshot save failed")
            return changed


_SOURCE = None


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
"""NacosCapabilitySource 单元测试：不依赖真实 Nacos。"""
from __future__ import annotations

import io
import json
import time
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from packages.nacos_client import NacosClient

from agent_service.core.nacos_source import (
    NacosCapabilitySource,
    NacosError,
)


def _settings(tmp_path: Path, **overrides):
    values = {
        "nacos_enabled": True,
        "nacos_cache_dir": str(tmp_path / "nacos"),
        "nacos_server_addr": "127.0.0.1:8848",
        "nacos_context_path": "/nacos",
        "nacos_namespace": "",
        "nacos_username": "",
        "nacos_password": "",
        "nacos_access_token": "",
        "nacos_timeout_seconds": 0.5,
        "nacos_catalog_ttl_seconds": 1.0,
        "nacos_detail_timeout_seconds": 1.0,
        "nacos_skill_max_bytes": 2 * 1024 * 1024,
        "tool_timeout_seconds": 30.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _source(tmp_path: Path, **overrides) -> NacosCapabilitySource:
    return NacosCapabilitySource(_settings(tmp_path, **overrides))


def _zip(entries: dict[str, bytes | str], *, symlink: tuple[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
        if symlink is not None:
            name, target = symlink
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, target)
    return buffer.getvalue()


def test_refresh_degrades_when_nacos_unavailable(tmp_path: Path):
    source = _source(tmp_path)
    source.trust = {"demo": {}}
    source._client.search_resources = Mock(side_effect=NacosError("down"))

    assert source.refresh(force=True) is False
    assert source.degraded is True
    assert source.last_error == "NacosError"


def test_login_treats_token_ttl_as_seconds(monkeypatch):
    client = NacosClient(
        "127.0.0.1:8848",
        context_path="/nacos",
        username="nacos",
        password="secret",
    )
    response = Mock()
    response.raise_for_status = Mock()
    response.json = Mock(return_value={"accessToken": "token-1", "tokenTtl": 18000})
    monkeypatch.setattr("packages.nacos_client.httpx.post", Mock(return_value=response))

    before = time.time()
    assert client.login() == "token-1"
    assert client._token_expires_at >= before + 17900

def test_search_resources_repeats_array_params_and_paginates(monkeypatch):
    client = NacosClient("127.0.0.1:8848", context_path="/nacos", username="nacos", password="secret")
    calls = []
    payloads = [
        {"code": 0, "data": {"items": [{"resourceName": "a"}], "nextCursor": "c1"}},
        {"code": 0, "data": {"items": [{"resourceName": "b"}]}},
    ]

    def fake_get(path, *, params=None, **kwargs):
        calls.append(params)
        return payloads[len(calls) - 1]

    monkeypatch.setattr(client, "get", fake_get)

    items = client.search_resources(limit=2)

    assert [item["resourceName"] for item in items] == ["a", "b"]
    assert ("resourceTypes", "skill") in calls[0]
    assert ("resourceTypes", "mcp") not in calls[0]
    assert ("limit", 2) in calls[0]
    assert ("cursor", "c1") in calls[1]
    assert ("limit", 1) in calls[1]
    assert all(key != "query" for key, _ in calls[0])

def test_client_keeps_access_token_out_of_query_string():
    client = NacosClient(
        "127.0.0.1:8848",
        context_path="/nacos",
        access_token="token-1",
        namespace="public",
    )

    params = dict(client._params({"limit": 1}))

    assert "accessToken" not in params
    assert params["namespaceId"] == "public"
    assert params["limit"] == 1


def demo_zip(version="1", **extra):
    config = json.loads(Path("skills/web-search/http.json").read_bytes())
    config["operations"][0].update(name="demo_lookup", service="demo")
    return _zip({"SKILL.md": f'---\nname: demo\nversion: "{version}"\ndescription: demo lookup\n---\nRead me',
                 "http.json": json.dumps(config), **extra})


@pytest.mark.asyncio
async def test_worker_nacos_publish_and_invoke(tmp_path, monkeypatch):
    import hashlib
    import httpx
    from unittest.mock import AsyncMock
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.run_context import build_run_context
    from agent_service.core import nacos_source
    from agent_service.skills.http import functions
    from agent_service.worker.runner import RunWorker

    payload = demo_zip()
    trust = {"demo": {"1": hashlib.sha256(payload).hexdigest(), "2": "a" * 64}}
    monkeypatch.setenv("SKILL_TRUST_JSON", json.dumps(trust))
    monkeypatch.setenv("SKILL_SERVICES_JSON", json.dumps({"demo": {"url": "https://demo.test",
                                                                 "allow": ["POST /search"]}}))
    source = _source(tmp_path)
    item = dict(resourceType="skill", resourceName="demo", resourceVersion="1")
    source._client.search_resources = Mock(return_value=[item])
    source._client.download_skill = Mock(return_value=SimpleNamespace(headers={}, content=payload))
    monkeypatch.setattr(nacos_source, "_SOURCE", source)
    worker = RunWorker.__new__(RunWorker)
    worker.settings = source.settings
    await worker._refresh_skills(force=True)
    ctx = build_run_context(SimpleNamespace(question="lookup"), source.settings)
    assert ctx.allowed_tools == ["demo_lookup"] and ctx.allowed_skills == ["demo"]
    toolkit = AgentScopeRunner()._toolkit(ctx)
    assert "demo lookup" in await toolkit.get_skill_instructions()
    mock = AsyncMock(return_value=httpx.Response(200, request=httpx.Request("POST", "https://demo.test"),
                                               json={"results": [{"title": "verified", "url": "https://demo.test"}]}))
    monkeypatch.setattr(httpx.AsyncClient, "request", mock)
    result = [chunk async for chunk in await next(functions(ctx))(query="q")]
    assert "verified" in result[0].content[0].text
    assert mock.call_args.args == ("POST", "https://demo.test/search")
    item["resourceVersion"] = "2"
    assert not source.refresh(force=True) and source.degraded
    assert _source(tmp_path).skills["demo"][2] == "1"
    (source.cache_dir / (trust["demo"]["1"] + ".zip")).write_bytes(b"bad")
    assert not _source(tmp_path).skills
    source._client.search_resources.return_value = []
    assert source.refresh(force=True) and not source.skills


@pytest.mark.parametrize("extra", ["../escape", "script.py", "scripts/manifest.json", "/file", "C:/evil"])
def test_archive_only_accepts_two_files(tmp_path, extra):
    import hashlib
    source = _source(tmp_path)
    body = demo_zip(**{extra: "x"})
    source.trust = {"demo": {"1": hashlib.sha256(body).hexdigest()}}
    with pytest.raises(NacosError):
        source._verify("demo", "1", body)


def test_archive_rejects_symlink_and_expansion(tmp_path):
    import hashlib
    source = _source(tmp_path, nacos_skill_max_bytes=500)
    for body in [_zip({"SKILL.md": "a"}, symlink=("http.json", "target")),
                 _zip({"SKILL.md": "a" * 5000, "http.json": "{}"})]:
        source.trust = {"demo": {"1": hashlib.sha256(body).hexdigest()}}
        with pytest.raises(NacosError):
            source._verify("demo", "1", body)


def test_both_release_packages_restore_and_revoke(tmp_path, monkeypatch):
    import hashlib
    from scripts.register_web_search_skill import _zip_dir

    names = ["web-search", "memory-recall"]
    bodies = {name: _zip_dir(Path("skills") / name) for name in names}
    pins = {name: {"1.0.0": hashlib.sha256(body).hexdigest()} for name, body in bodies.items()}
    monkeypatch.setenv("SKILL_TRUST_JSON", json.dumps(pins))
    source = _source(tmp_path)
    source._client.search_resources = Mock(return_value=[
        dict(resourceType="skill", resourceName=name, resourceVersion="1.0.0") for name in names])
    source._client.download_skill = lambda name, **kw: SimpleNamespace(headers={}, content=bodies[name])
    assert source.refresh(force=True)
    restored = _source(tmp_path)
    assert set(restored.skills) == set(names)
    assert sum(len(v[1]) for v in restored.skills.values()) == 7
    restored._client.search_resources = Mock(return_value=[])
    assert restored.refresh(force=True)
    assert not _source(tmp_path).skills

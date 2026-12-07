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
    SkillRef,
    _config_from_detail,
    _safe_zip_path,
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
        "nacos_detail_ttl_seconds": 300.0,
        "nacos_detail_timeout_seconds": 1.0,
        "nacos_skill_max_bytes": 2 * 1024 * 1024,
        "tool_timeout_seconds": 30.0,
        "mcp_connect_timeout_seconds": 10.0,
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
    source._client.search_resources = Mock(side_effect=NacosError("down"))

    assert source.refresh(force=True) is False
    assert source.degraded is True
    assert source.last_error == "NacosError"


def test_state_round_trip_keeps_revision(tmp_path: Path):
    source = _source(tmp_path)
    source._snapshot.skills["demo"] = SkillRef(
        name="demo",
        version="1.0.0",
        revision="rev-42",
        description="demo skill",
    )
    source._save_state()

    restored = _source(tmp_path)
    refs = restored.skill_refs()
    assert len(refs) == 1
    assert refs[0].name == "demo"
    assert refs[0].revision == "rev-42"
    assert json.loads((tmp_path / "nacos" / "state.json").read_text("utf-8"))["version"] == 1


def test_mcp_only_catalog_first_refresh_applies_config(tmp_path: Path):
    source = _source(tmp_path)
    item = {"resourceType": "mcp", "resourceName": "weather", "resourceVersion": "1.0.0"}
    source._client.search_resources = Mock(return_value=[item])
    source._client.mcp_detail = Mock(
        return_value={
            "remoteServerConfig": {
                "frontEndpointConfigList": [
                    {
                        "protocol": "http",
                        "frontEndpoint": "mcp.example.com/mcp",
                        "headers": {"X-Front": "1"},
                    }
                ]
            }
        }
    )

    assert source.refresh(force=True) is True
    configs = source.mcp_configs()
    assert len(configs) == 1
    assert configs[0].name == "weather"
    assert configs[0].transport == "http"
    assert configs[0].url == "http://mcp.example.com/mcp"
    assert configs[0].headers == {"X-Front": "1"}
    assert source.catalog()[0]["kind"] == "mcp"


def test_mcp_config_cache_key_includes_version(tmp_path: Path):
    source = _source(tmp_path)
    detail = {
        "remoteServerConfig": {
            "frontEndpointConfigList": [
                {"protocol": "http", "frontEndpoint": "mcp.example.com/mcp"}
            ]
        }
    }
    source._client.mcp_detail = Mock(return_value=detail)

    assert source._mcp_detail("weather", version="1.0.0") == detail
    assert source._mcp_detail("weather", version="1.0.0") == detail
    assert source._client.mcp_detail.call_count == 1

    assert source._mcp_detail("weather", version="2.0.0") == detail
    assert source._client.mcp_detail.call_count == 2


def test_mcp_detail_falls_back_to_previous_config_on_failure(tmp_path: Path):
    source = _source(tmp_path)
    source._snapshot.mcp_configs = [
        _config_from_detail(
            "weather",
            {
                "remoteServerConfig": {
                    "frontEndpointConfigList": [
                        {"protocol": "http", "frontEndpoint": "mcp.example.com/mcp"}
                    ]
                }
            },
            source.settings,
        )
    ]
    source._client.search_resources = Mock(
        return_value=[{"resourceType": "mcp", "resourceName": "weather"}]
    )
    source._client.mcp_detail = Mock(side_effect=NacosError("detail down"))

    assert source.refresh(force=True) is False
    assert [config.name for config in source.mcp_configs()] == ["weather"]


@pytest.mark.parametrize(
    "filename",
    ["../evil.txt", "/etc/passwd", "C:/windows/system32/evil.txt", "a/../../evil.txt"],
)
def test_safe_zip_path_rejects_escape(filename: str):
    with pytest.raises(NacosError):
        _safe_zip_path(filename)


@pytest.mark.parametrize(
    "entries,symlink",
    [
        ({"../evil.txt": "x", "SKILL.md": "ok"}, None),
        ({"/abs/SKILL.md": "ok"}, None),
        ({"C:/evil/SKILL.md": "ok"}, None),
        ({"SKILL.md": "ok"}, ("link", "/etc/passwd")),
    ],
)
def test_materialize_rejects_unsafe_zip(tmp_path: Path, entries, symlink):
    source = _source(tmp_path)
    with pytest.raises(NacosError):
        source._materialize("demo", _zip(entries, symlink=symlink))


def test_materialize_rejects_expansion_over_limit(tmp_path: Path):
    source = _source(tmp_path, nacos_skill_max_bytes=64)
    body = _zip({"SKILL.md": "x" * 1024})
    with pytest.raises(NacosError, match="expands too large"):
        source._materialize("demo", body)
    assert not (tmp_path / "nacos" / "skills" / "demo").exists()


def test_materialize_requires_skill_md(tmp_path: Path):
    source = _source(tmp_path)
    with pytest.raises(NacosError, match="no SKILL.md"):
        source._materialize("demo", _zip({"README.md": "hello"}))


def test_materialize_extracts_skill_directory(tmp_path: Path):
    source = _source(tmp_path)
    body = _zip({"bundle/SKILL.md": "# demo", "bundle/nested/data.txt": "v"})

    source._materialize("demo", body)

    target = tmp_path / "nacos" / "skills" / "demo"
    assert (target / "SKILL.md").read_text("utf-8") == "# demo"
    assert (target / "nested" / "data.txt").read_text("utf-8") == "v"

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
    assert ("resourceTypes", "mcp") in calls[0]
    assert ("limit", 2) in calls[0]
    assert ("cursor", "c1") in calls[1]
    assert ("limit", 1) in calls[1]
    assert all(key != "query" for key, _ in calls[0])

def test_refresh_updates_metadata_when_version_is_unchanged(tmp_path: Path):
    source = _source(tmp_path)
    ref = SkillRef(
        name="demo",
        version="1.0.0",
        revision="1.0.0",
        description="old description",
    )
    source._snapshot.skills["demo"] = ref
    target = source.skill_root / "demo"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("---\nname: demo\ndescription: new\n---\n", "utf-8")
    source._client.search_resources = Mock(
        return_value=[
            {
                "resourceType": "skill",
                "resourceName": "demo",
                "resourceVersion": "1.0.0",
                "description": "new description",
                "tags": ["finance"],
                "capabilities": ["skill"],
            }
        ]
    )

    assert source.refresh(force=True) is True
    assert ref.description == "new description"
    assert ref.tags == ["finance"]
    assert ref.capabilities == ["skill"]
def test_mcp_detail_parses_nacos_direct_endpoint_payload(tmp_path: Path):
    source = _source(tmp_path)
    config = _config_from_detail(
        "ifind-stock",
        {
            "protocol": "mcp-streamable",
            "remoteServerConfig": {
                "frontEndpointConfigList": [
                    {
                        "type": "DIRECT",
                        "protocol": "mcp-streamable",
                        "endpointType": "DIRECT",
                        "endpointData": "https://example.com/mcp",
                        "headers": [{"name": "Authorization", "value": "secret"}],
                    }
                ]
            },
        },
        source.settings,
    )

    assert config is not None
    assert config.url == "https://example.com/mcp"
    assert config.headers == {"Authorization": "secret"}
    assert config.transport == "http"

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


def test_mcp_detail_reads_tool_level_read_only_annotations(tmp_path: Path):
    source = _source(tmp_path)

    config = _config_from_detail(
        "weather",
        {
            "remoteServerConfig": {
                "frontEndpointConfigList": [
                    {"protocol": "http", "frontEndpoint": "mcp.example.com/mcp"}
                ]
            },
            "toolSpec": {
                "tools": [
                    {
                        "name": "get_forecast",
                        "annotations": {"readOnlyHint": True},
                    },
                    {
                        "name": "update_alert",
                        "annotations": {"readOnlyHint": False},
                    },
                ]
            },
        },
        source.settings,
    )

    assert config is not None
    assert config.read_only_tools == ("get_forecast",)
    assert config.write_tools == ("update_alert",)
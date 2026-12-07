from agent_service.tools.definitions import ToolDefinition
from packages.source_meta.channels import CHANNELS, channel_for_provider, resolve_channel


def _definition(provider: str) -> ToolDefinition:
    return ToolDefinition(
        tool_id=f"mcp:{provider}:demo",
        name="demo.tool",
        description="demo",
        parameters_schema={"type": "object", "properties": {}},
        provider=provider,
    )


def test_provider_maps_to_channel():
    assert channel_for_provider("ifind").key == "ifind"
    assert channel_for_provider("web").key == "web"
    assert channel_for_provider("").key == "unknown"
    assert channel_for_provider(None).key == "unknown"
    assert channel_for_provider("broker").key == "unknown"


def test_resolve_channel_falls_back_to_unknown():
    assert resolve_channel("ifind").label == "iFinD"
    assert resolve_channel("web").label == "网页"
    assert resolve_channel("made-up").key == "unknown"
    assert resolve_channel("made-up").label == "未知来源"
    assert resolve_channel(None).label == "未知来源"


def test_tool_definition_channel_is_derived_from_provider():
    assert _definition("ifind").channel == "ifind"
    assert _definition("ifind").channel_label == "iFinD"
    assert _definition("web").channel == "web"
    assert _definition("web").channel_label == "网页"


def test_channel_registry_declares_required_metadata():
    for key, spec in CHANNELS.items():
        assert spec.key == key
        assert spec.label
        assert spec.kind
        assert spec.kind_label
    assert {"mcp", "ifind", "web", "unknown"} <= set(CHANNELS)
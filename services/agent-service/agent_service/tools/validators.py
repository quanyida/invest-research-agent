"""Validate the complete registry before the worker starts."""
import re

from jsonschema import Draft202012Validator

from packages.local_tools import IDENTITY, parse_operations
from packages.tool_manifest import operation

NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}")
ENV = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
RESERVED = {"skill", "reset_tools"}
TIMEOUT = "settings.tool_timeout_seconds"


def fields(spec, required, optional=()):
    if not isinstance(spec, dict) or not set(required) <= spec.keys() or spec.keys() - set(required) - set(optional):
        raise ValueError(f"expected fields: {', '.join(required)}; optional: {', '.join(optional)}")


def flags(spec):
    if type(spec["enabled"]) is not bool or ("enabled_env" in spec and not ENV.fullmatch(spec["enabled_env"])):
        raise ValueError("invalid enabled/enabled_env")
    exp = spec["exposure"]
    fields(exp, ("llm", "internal"))
    if any(type(value) is not bool for value in exp.values()) or exp["llm"] == exp["internal"]:
        raise ValueError("exposure must select exactly one of llm/internal")


def execution(spec):
    fields(spec, ("timeout_seconds", "retry"))
    timeout = spec["timeout_seconds"]
    if timeout != TIMEOUT and (type(timeout) not in {int, float} or not 0 < timeout <= 3600):
        raise ValueError("invalid execution.timeout_seconds")
    if type(spec["retry"]) is not int or spec["retry"] != 0:
        raise ValueError("only retry: 0 is supported for existing tools")


def native(spec):
    fields(spec, ("name", "type", "category", "enabled", "description", "input_schema",
                  "implementation", "exposure", "execution"),
           ("enabled_env", "operation", "binding", "availability", "read_only",
            "use_cases", "avoid_cases", "workflow", "constraints", "source"))
    flags(spec)
    execution(spec["execution"])
    if spec["type"] != "tool" or not NAME.fullmatch(spec["name"]) or spec["name"] in RESERVED:
        raise ValueError("invalid native Tool name/type")
    if not SLUG.fullmatch(spec["category"]) or not isinstance(spec["description"], str) or not spec["description"].strip():
        raise ValueError("invalid category/description")
    for key in ("use_cases", "avoid_cases", "constraints"):
        if key in spec and (not isinstance(spec[key], list) or any(
                not isinstance(value, str) or not value.strip() for value in spec[key])):
            raise ValueError(f"{key} must be a list of nonempty strings")
    if "workflow" in spec and not isinstance(spec["workflow"], str):
        raise ValueError("workflow must be a string")
    if type(spec.get("read_only", True)) is not bool:
        raise ValueError("read_only must be boolean")
    schema = spec["input_schema"]
    Draft202012Validator.check_schema(schema)
    if (not isinstance(schema, dict) or schema.get("type") != "object"
            or not isinstance(schema.get("properties"), dict)
            or schema.get("additionalProperties") is not False
            or IDENTITY.intersection(schema["properties"])
            or set(schema.get("required", ())) - schema["properties"].keys()):
        raise ValueError("input_schema must be a closed object without identity parameters")
    def reject_refs(obj):
        if isinstance(obj, dict):
            if {"$ref", "$dynamicRef", "$recursiveRef"} & obj.keys():
                raise ValueError("schema references are not supported")
            for v in obj.values():
                reject_refs(v)
        elif isinstance(obj, list):
            for v in obj:
                reject_refs(v)
    reject_refs(schema)
    binding = spec.get("binding", "operation" if "operation" in spec else "handler")
    if binding not in {"native", "operation", "handler"} or (binding == "operation") != ("operation" in spec):
        raise ValueError("binding must be handler, native adapter or operation")
    if binding == "handler" and spec["exposure"]["llm"] and not spec.get("read_only", True):
        raise ValueError("public handlers must be read-only")
    if binding == "operation":
        op = operation(spec)
        op.pop("execution")
        parse_operations({"version": 1, "operations": [op]})
        if op["service"] == "conversation_history" and (
            {"search_conversation_messages": "/native/messages"}.get(op["name"]) != op["path"]
        ):
            raise ValueError("invalid native history binding")


def skill(spec, root):
    fields(spec, ("name", "enabled", "path"), ("enabled_env",))
    flags(dict(spec, exposure={"llm": True, "internal": False}))
    if not SLUG.fullmatch(spec["name"]) or spec["path"] != spec["name"]:
        raise ValueError("skill path must be its directory name")
    folder = root / "skill" / spec["path"]
    file = folder / "SKILL.md"
    if (not file.is_file() or folder.is_symlink() or file.is_symlink()
            or folder.resolve().parent != (root / "skill").resolve()
            or file.stat().st_size > 2 * 1024 * 1024):
        raise ValueError("invalid SKILL.md path or size")
    # Match the metadata AgentScope reads; never inject the body here.
    import frontmatter
    doc = frontmatter.loads(file.read_text("utf-8-sig"))
    if doc.get("name") != spec["name"] or not isinstance(doc.get("description"), str) or not doc["description"].strip():
        raise ValueError("SKILL.md needs matching name and a description")
    return folder


def mcp(spec):
    fields(spec, ("name", "enabled", "url_env", "token_env", "transport", "is_stateful",
                  "discovery_timeout_seconds", "exposure", "execution", "tools"),
           ("enabled_env", "enabled_env_default", "public_research", "result_policy"))
    flags(spec)
    execution(spec["execution"])
    if (spec["transport"] != "http_mcp" or spec["is_stateful"] is not False
            or type(spec.get("public_research", False)) is not bool
            or type(spec.get("enabled_env_default", True)) is not bool
            or spec.get("result_policy") not in (None, "aktools", "investment_data")):
        raise ValueError("invalid MCP transport/statefulness/result policy")
    if (not NAME.fullmatch(spec["name"]) or not ENV.fullmatch(spec["url_env"])
            or (spec["token_env"] is not None and not ENV.fullmatch(spec["token_env"]))
            or type(spec["discovery_timeout_seconds"]) not in (int, float)
            or not 0 < spec["discovery_timeout_seconds"] <= 60):
        raise ValueError("invalid MCP server name, env reference or discovery timeout")
    if not isinstance(spec["tools"], list) or not spec["tools"]:
        raise ValueError("MCP requires an explicit allowlist")
    names = set()
    for tool in spec["tools"]:
        fields(tool, ("name",), ("description_suffix", "description", "enabled"))
        if (not NAME.fullmatch(tool["name"]) or tool["name"] in names
                or type(tool.get("enabled", True)) is not bool
                or any(not isinstance(tool[k], str) or not tool[k].strip()
                       for k in ("description", "description_suffix") if k in tool)):
            raise ValueError("invalid or duplicate MCP tool")
        names.add(tool["name"])


def timeout_seconds(ctx, policy):
    value = policy["timeout_seconds"]
    return getattr(ctx.settings, "tool_timeout_seconds", 30) if value == TIMEOUT else value

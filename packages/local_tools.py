"""Discover deployment-owned tool declarations independently of skills."""
import json
import os
import re

from jsonschema import Draft202012Validator

from packages import tool_manifest

IDENTITY = {"user_id", "tenant_id", "conversation_id"}
FIELDS = {"name", "description", "service", "path", "method", "parameters", "body", "response"}


def parse_operations(config):
    if config.get("version") != 1 or set(config) != {"version", "operations"}:
        raise ValueError("unsupported config")
    ops = {}
    services = connections(None)
    for op in config["operations"]:
        name = op["name"]
        connection = services.get(op["service"], {})
        if f"{op['method']} {op['path']}" not in connection.get("allow", []):
            raise ValueError("service or path not authorized")
        if (not isinstance(op["body"], dict) or set(op) != FIELDS or not re.fullmatch("[a-z][a-z0-9_]{0,63}", name)
                or name in ops or name in {"skill", "reset_tools"} or not op["description"]
                or not re.fullmatch("/[a-zA-Z0-9/_-]+", op["path"]) or "//" in op["path"]
                or op["method"] not in {"GET", "POST"}):
            raise ValueError("invalid operation")
        schema = op["parameters"]
        Draft202012Validator.check_schema(schema)
        props = schema["properties"]
        if any(not isinstance(spec, dict) for spec in props.values()):
            raise ValueError("invalid parameter")
        if (schema["type"] != "object" or schema.get("additionalProperties") is not False
                or IDENTITY.intersection(props) or any(k in json.dumps(schema) for k in ("$ref", "$dynamicRef", "$recursiveRef"))
                or IDENTITY.intersection(op["body"])):
            raise ValueError("invalid schema")
        for value in op["body"].values():
            if isinstance(value, str) and value.startswith("$") and (
                not value.startswith("$args.") or value[6:] not in props
            ):
                raise ValueError("unknown argument")
        if not isinstance(op["response"], dict) or not op["response"] or not all(
            re.fullmatch(r"\$response\.[a-zA-Z0-9_]+", v) for v in op["response"].values()
        ):
            raise ValueError("invalid response mapping")
        ops[name] = op
    if not ops:
        raise ValueError("empty skill")
    return ops


def connections(settings):
    try:
        extra = json.loads(os.getenv("SKILL_SERVICES_JSON") or "{}")
    except ValueError:
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    return {
        **{key: spec for key, spec in extra.items() if isinstance(spec, dict)
           and isinstance(spec.get("url"), str) and isinstance(spec.get("allow"), list)},
        "tavily": {"url": "https://api.tavily.com", "token_env": "TAVILY_API_KEY",
                   "allow": ["POST /search"]},
        "memory": {"url": getattr(settings, "memory_service_url", ""),
                   "allow": ["POST /v3/search", "POST /v3/knowledge/search",
                             "POST /v3/knowledge/page", "POST /v3/session/overview"]},
        # These selectors are resolved locally, never sent over HTTP.
        "conversation_history": {"allow": ["POST /native/segments", "POST /native/messages"]},
        "api": {"url": getattr(settings, "api_service_url", ""),
                "allow": ["POST /internal/v1/messages/search", "POST /internal/v1/messages/by-ids"]},
    }


def tool_catalog():
    """Keep the catalog contract and groups without importing the Agent runtime."""
    groups = {}
    for spec in tool_manifest.read_manifest(tool_manifest.REGISTRY)["tools"]:
        if "operation" in spec and tool_manifest.enabled(spec) and spec["exposure"]["llm"]:
            groups.setdefault(spec["category"], []).append(spec)
    for category, specs in sorted(groups.items()):
        yield {"name": category, "kind": "tool", "version": "1",
               "description": tool_manifest.description(specs[0]), "tags": [],
               "capabilities": [spec["name"] for spec in specs]}

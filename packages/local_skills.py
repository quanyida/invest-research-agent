"""Discover local HTTP skills for the public catalog and the worker."""
import json
import logging
import os
import re

import frontmatter
from jsonschema import Draft202012Validator

from packages.env import ROOT

SKILLS = ROOT / "skills"
logger = logging.getLogger(__name__)

IDENTITY = {"user_id", "tenant_id", "conversation_id"}
FIELDS = {"name", "description", "service", "path", "method", "parameters", "body", "response"}


NATIVE_SKILLS = {
    "conversation_history": ("conversation-history", {
        ("search_conversation_history", "/native/segments"),
        ("search_conversation_messages", "/native/messages"),
    }),
    "sec_edgar": ("sec-filings", {("read_sec_filing", "/native/read-filing")}),
    "finance_calculator": ("finance-calculator", {("calculate_financial_metrics", "/native/calculate")}),
}


def sec_user_agent():
    value = os.getenv("SEC_EDGAR_USER_AGENT", "").strip()
    if re.fullmatch(r"[\x20-\x7e]{10,180}", value) and re.search(
        r"\b[^\s@]+@[^\s@]+\.[a-zA-Z]{2,}\b", value
    ):
        return value
    return ""


def native_enabled(service):
    if service == "sec_edgar":
        return bool(sec_user_agent())
    if service == "finance_calculator":
        return os.getenv("FINANCE_CALCULATOR_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
    return True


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
        "sec_edgar": {"allow": ["GET /native/read-filing"]},
        "finance_calculator": {"allow": ["POST /native/calculate"]},
        "api": {"url": getattr(settings, "api_service_url", ""),
                "allow": ["POST /internal/v1/messages/search", "POST /internal/v1/messages/by-ids"]},
    }


def local_skills():
    seen = set()
    for path in sorted(SKILLS.glob("*")):
        if not path.is_dir() or path.is_symlink() or path.resolve().parent != SKILLS.resolve():
            continue
        md, config = path / "SKILL.md", path / "http.json"
        if not md.exists() and not config.exists():
            continue
        try:
            if any(f.is_symlink() or f.stat().st_size > 2 * 1024 * 1024 for f in (md, config)):
                raise ValueError("invalid skill file")
            doc = frontmatter.loads(md.read_text("utf-8-sig"))
            if (not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", path.name)
                    or doc.get("name") != path.name or not doc.get("version") or not doc.get("description")):
                raise ValueError("invalid metadata")
            ops = parse_operations(json.loads(config.read_text("utf-8-sig")))
            for service, (directory, expected) in NATIVE_SKILLS.items():
                builtin = {(op["name"], op["path"]) for op in ops.values() if op["service"] == service}
                if builtin and (path.name != directory or builtin != expected):
                    raise ValueError("invalid native skill binding")
            if any(not native_enabled(op["service"]) for op in ops.values()):
                continue
            if seen.intersection(ops):
                raise ValueError("duplicate operation")
        except Exception as exc:
            logger.warning("Skipping local skill %s (%s)", path.name, type(exc).__name__)
            continue
        seen.update(ops)
        yield path, doc, ops
    if not seen:
        logger.error("No valid local skills in %s", SKILLS)
